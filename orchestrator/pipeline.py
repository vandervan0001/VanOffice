from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import re

import yaml

from orchestrator.config import Config, data_files


@dataclass
class Stage:
    id: str
    agent: str
    task: str
    expected_output: str = "Un livrable markdown structuré et complet."
    title: str = ""
    context: list[str] = field(default_factory=list)  # ids d'étapes amont
    workspace: bool = False  # exécuter dans output/<projet>/ (CLI agentique)
    group: str | None = None  # étapes consécutives de même groupe → parallèles
    # panel : N exemplaires de l'agent en parallèle, chacun avec un angle
    # d'analyse, verdict majoritaire. {size_key: str, lenses: [str, …]}
    panel: dict | None = None
    # squad : découpage en N lots indépendants (split_agent), exécution
    # parallèle, puis intégration. {size_key: str, split_agent: str}
    squad: dict | None = None


@dataclass
class Loop:
    """Boucle de révision : tant que `review` ne rend pas un verdict positif,
    rejouer `fix` puis `review`, au plus `max_rounds` fois."""

    review: str
    fix: str
    pass_if: str = "GO"
    fail_if: str = "NO-GO"
    max_rounds: int = 2


@dataclass
class Pipeline:
    name: str
    description: str
    stages: list[Stage] = field(default_factory=list)
    loops: list[Loop] = field(default_factory=list)

    @property
    def uses_workspace(self) -> bool:
        return any(s.workspace for s in self.stages)


def evaluate_gate(output: str, loop: Loop) -> bool:
    """Verdict d'une étape de revue. `fail_if` prime sur `pass_if` (permet
    de distinguer NO-GO de GO). Ni l'un ni l'autre → échec (boucle bornée
    par max_rounds, donc sans risque)."""
    up = output.upper()
    if loop.pass_if.upper() == "GO" and re.search(r"\bGO\W+AVEC\W+R[EÉ]SERVES?\b", up):
        return False
    if loop.fail_if.upper() == "NO-GO" and re.search(r"\bNO[\s\u2010-\u2015-]+GO\b", up):
        return False
    if loop.fail_if and re.search(r"(?<!\w)" + re.escape(loop.fail_if.upper()) + r"(?!\w)", up):
        return False
    if loop.pass_if:
        return bool(re.search(r"(?<!\w)" + re.escape(loop.pass_if.upper()) + r"(?!\w)", up))
    return True


def render_task(template: str, context: dict) -> str:
    # Les exemples JSON/CSS contiennent aussi des accolades. On ne remplace
    # que les paramètres connus, sans interpréter le reste comme du format.
    return re.sub(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", lambda m: str(context.get(m[1], m[0])), template)


def _validate(name: str, stages: list[Stage], loops: list[Loop]) -> None:
    if not stages:
        raise ValueError(f"Pipeline '{name}' : aucune étape.")
    ids = [s.id for s in stages]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Pipeline '{name}' : ids d'étapes en double")
    known: set[str] = set()
    members: dict[str, list[str]] = defaultdict(list)
    for s in stages:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", s.id):
            raise ValueError(f"Pipeline '{name}' : id d'étape invalide.")
        if s.group:
            members[s.group].append(s.id)
    for s in stages:
        unknown = [c for c in s.context if c not in known]
        if unknown:
            raise ValueError(
                f"Pipeline '{name}', étape '{s.id}' : context inconnu {unknown} "
                "(une étape ne peut référencer que des étapes précédentes)"
            )
        if s.group:
            same_group = [c for c in s.context if c in members[s.group]]
            if same_group:
                raise ValueError(
                    f"Pipeline '{name}', étape '{s.id}' : context {same_group} "
                    f"interdit — même groupe parallèle '{s.group}'"
                )
        # `is not None` : un `panel: {}` (défauts) est un panel, pas une absence
        if s.panel is not None and s.squad is not None:
            raise ValueError(
                f"Pipeline '{name}', étape '{s.id}' : panel et squad sont exclusifs"
            )
        if s.group and (s.panel is not None or s.squad is not None):
            raise ValueError(
                f"Pipeline '{name}', étape '{s.id}' : panel/squad interdits dans "
                "un groupe parallèle (la combinaison ferait exploser max_parallel)"
            )
        known.add(s.id)
    id_set = set(ids)
    for loop in loops:
        if not 0 <= loop.max_rounds <= 5:
            raise ValueError(f"Pipeline '{name}' : max_rounds doit être entre 0 et 5.")
        if any(s.group and s.id in (loop.review, loop.fix) for s in stages):
            raise ValueError(f"Pipeline '{name}' : une boucle ne peut pas être dans un groupe parallèle.")
        if loop.review not in id_set or loop.fix not in id_set:
            raise ValueError(
                f"Pipeline '{name}' : loop review/fix doivent être des étapes "
                f"existantes ({loop.review} → {loop.fix})"
            )
        if loop.review == loop.fix:
            raise ValueError(f"Pipeline '{name}' : loop review == fix")


def load_pipeline(config: Config, name: str) -> Pipeline:
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError("Nom de pipeline invalide.")
    path = config.pipelines_dir / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Pipeline '{name}' introuvable ({path})")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not isinstance(data.get("stages"), list):
        raise ValueError(f"Pipeline '{name}' : stages doit être une liste.")
    if data.get("name", name) != name:
        raise ValueError(f"Pipeline '{name}' : name doit correspondre au nom de fichier.")
    for stage in data["stages"]:
        if not isinstance(stage, dict) or any(not isinstance(stage.get(k), str) or not stage[k].strip() for k in ("id", "agent", "task")):
            raise ValueError(f"Pipeline '{name}' : chaque étape exige id, agent et task.")
        if not isinstance(stage.get("workspace", False), bool):
            raise ValueError(f"Pipeline '{name}' : workspace doit être un booléen.")
        if not isinstance(stage.get("context", []), list):
            raise ValueError(f"Pipeline '{name}' : context doit être une liste.")
        for option in ("panel", "squad"):
            if stage.get(option) is not None and not isinstance(stage[option], dict):
                raise ValueError(f"Pipeline '{name}' : {option} doit être un objet.")
    if not isinstance(data.get("loops", []), list):
        raise ValueError(f"Pipeline '{name}' : loops doit être une liste.")
    stages = [
        Stage(
            id=s["id"],
            agent=s["agent"],
            task=s["task"],
            expected_output=s.get("expected_output",
                                  "Un livrable markdown structuré et complet."),
            title=s.get("title", s["id"]),
            context=s.get("context", []),
            workspace=bool(s.get("workspace", False)),
            group=s.get("group"),
            panel=s.get("panel"),
            squad=s.get("squad"),
        )
        for s in data.get("stages", [])
    ]
    loops = [
        Loop(
            review=l["review"],
            fix=l["fix"],
            pass_if=l.get("pass_if", "GO"),
            fail_if=l.get("fail_if", "NO-GO"),
            max_rounds=int(l.get("max_rounds", 2)),
        )
        for l in data.get("loops", [])
    ]
    _validate(name, stages, loops)
    return Pipeline(
        name=name,
        description=data.get("description", ""),
        stages=stages,
        loops=loops,
    )


def list_pipelines(config: Config) -> list[Pipeline]:
    return [
        load_pipeline(config, p.stem)
        for p in data_files(config.pipelines_dir, "*.yaml")
    ]
