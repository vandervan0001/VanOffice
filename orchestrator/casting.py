from __future__ import annotations

import json
import re
import yaml
from dataclasses import dataclass, field
from pathlib import Path

from orchestrator.agent import list_agents, load_agent, definition_path
from orchestrator.config import Config
from orchestrator.llm import build_llm, direct_call
from orchestrator.operator import operator_env_allowlist
from orchestrator.pipeline import Pipeline
from orchestrator.vault import slugify


@dataclass
class MissionPlan:
    """Décisions de l'orchestrateur pour une mission : qui recruter,
    qui affecter à quelle étape, avec quelle puissance de modèle."""

    recruits: list[dict] = field(default_factory=list)      # agents créés
    assignments: dict = field(default_factory=dict)         # stage_id -> ref
    tiers: dict = field(default_factory=dict)               # stage_id -> tier

    @property
    def is_empty(self) -> bool:
        return not (self.recruits or self.assignments or self.tiers)


def _parse_json_object(raw: str) -> dict | None:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def create_agent_file(config: Config, recruit: dict) -> str | None:
    """Écrit agents/<dept>/<nom>.md pour un recrutement. Retourne la ref,
    ou None si le recrutement est inexploitable. N'écrase jamais un
    agent existant (la ref existante est simplement réutilisée)."""
    department = slugify(str(recruit.get("department", "")), 30)
    name = slugify(str(recruit.get("name", "")), 40)
    role = str(recruit.get("role", "")).strip()
    prompt = str(recruit.get("prompt", "")).strip()
    if not (department and name and role and prompt):
        return None
    ref = f"{department}/{name}"
    path = definition_path(config.agents_dir, ref)
    if path.exists():
        return ref
    goal = str(recruit.get("goal", role)).strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    front = "---\n" + yaml.safe_dump({"name": name, "department": department,
        "role": role, "goal": goal}, allow_unicode=True, sort_keys=False) + "---\n"
    # Création exclusive : deux missions ne doivent pas écraser une recrue.
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(front + prompt + "\n")
    except FileExistsError:
        pass
    return ref


def plan_mission(config: Config, mission: str, pipeline: Pipeline,
                 repo_mode: bool = False) -> MissionPlan:
    """Demande à l'orchestrateur son plan de mission : recrutements
    éventuels, affectations d'étapes, palier de modèle par étape.
    Toute réponse inexploitable dégrade proprement vers un plan vide.

    `repo_mode` (spec §7, scrub GLOBAL) : ce sous-appel moteur utilise le
    provider PAR DÉFAUT (hors verrou `_stage_llm`) ; en mode repo on lui passe
    l'allowlist d'env de l'opérateur pour qu'il n'hérite pas des secrets
    d'environnement. `False` (défaut) → aucun scrub, moteur nu inchangé."""
    orch = load_agent(config, "orchestrator")
    roster = "\n".join(
        f"- `{a.ref}` ({a.department}) : {a.role}"
        for a in list_agents(config)
    )
    stages = "\n".join(
        f"- `{s.id}` « {s.title} » — actuellement affectée à `{s.agent}`"
        f"{' [workspace]' if s.workspace else ''}"
        for s in pipeline.stages
    )
    tiers_catalog = "\n".join(
        f"- `{name}` : {spec.get('description', spec.get('model', ''))}"
        for name, spec in config.tiers.items()
    ) or "(aucun palier configuré)"

    raw = direct_call(
        build_llm(config, orch.provider, orch.model,
                  force_env_allowlist=(operator_env_allowlist(config)
                                       if repo_mode else None)),
        orch.backstory,
        f"""## Casting de mission

Mission : {mission}
Pipeline retenu : {pipeline.name}

### Étapes du pipeline
{stages}

### Effectif actuel
{roster}

### Paliers de puissance disponibles (coût croissant)
{tiers_catalog}

### Tes décisions (JSON STRICT, rien d'autre)
{{"recruits": [{{"department": "…", "name": "…", "role": "…", "goal": "…",
   "prompt": "prompt système complet du nouvel agent"}}],
 "assignments": {{"<stage_id>": "<ref d'agent existant ou recruté>"}},
 "tiers": {{"<stage_id>": "<nom de palier>"}}}}

Règles :
- Ne recrute QUE si aucun agent existant ne couvre correctement une étape de
  CETTE mission (domaine absent de l'effectif). Sinon "recruits": [].
- "assignments" : uniquement les étapes que tu réaffectes. Vide si rien à changer.
- "tiers" : pour CHAQUE étape, choisis le palier le moins cher qui suffit —
  palier bas pour le mécanique/routinier, palier haut pour la conception,
  l'architecture et les verdicts critiques.""",
    )

    data = _parse_json_object(raw)
    if not data:
        return MissionPlan()

    plan = MissionPlan()
    recruits = data.get("recruits")
    for recruit in (recruits[:8] if isinstance(recruits, list) else []):
        if not isinstance(recruit, dict):
            continue
        ref = create_agent_file(config, recruit)
        if ref:
            plan.recruits.append({**recruit, "ref": ref})

    known = {a.ref for a in list_agents(config)}
    assignments = data.get("assignments")
    if isinstance(assignments, dict):
        stage_ids = {s.id for s in pipeline.stages}
        for stage_id, ref in assignments.items():
            if stage_id in stage_ids and isinstance(ref, str) and ref in known:
                plan.assignments[stage_id] = ref

    tiers = data.get("tiers")
    if isinstance(tiers, dict):
        stage_ids = {s.id for s in pipeline.stages}
        for stage_id, tier in tiers.items():
            if stage_id in stage_ids and isinstance(tier, str) and tier in config.tiers:
                plan.tiers[stage_id] = tier

    return plan


def casting_note(plan: MissionPlan, default_tier: str) -> str:
    """Note Obsidian documentant les décisions de casting."""
    lines = ["# Casting de la mission", ""]
    if plan.recruits:
        lines.append("## Recrutements")
        for r in plan.recruits:
            lines.append(f"- **{r['ref']}** — {r.get('role', '')}")
        lines.append("")
    if plan.assignments:
        lines.append("## Réaffectations d'étapes")
        for stage_id, ref in plan.assignments.items():
            lines.append(f"- `{stage_id}` → **{ref}**")
        lines.append("")
    lines.append("## Puissance par étape")
    if plan.tiers:
        for stage_id, tier in plan.tiers.items():
            lines.append(f"- `{stage_id}` : palier **{tier}**")
        lines.append(f"- (autres étapes : palier par défaut `{default_tier}`)")
    else:
        lines.append(f"- toutes les étapes au palier par défaut `{default_tier}`")
    return "\n".join(lines) + "\n"
