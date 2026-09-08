from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import tempfile
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Désactive la télémétrie CrewAI ; les fournisseurs reçoivent les prompts.
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
warnings.filterwarnings("ignore", message=".*cannot be serialized.*")

from crewai import Agent, Crew, Process, Task

from orchestrator import activity, operator_guards
from orchestrator.agent import AgentDef, load_agent
from orchestrator.casting import MissionPlan, casting_note, plan_mission
from orchestrator.config import Config
from orchestrator.llm import build_llm, direct_call
from orchestrator.operator import operator_env_allowlist
from orchestrator.pipeline import (
    Loop, Pipeline, Stage, evaluate_gate, list_pipelines, load_pipeline,
    render_task,
)
from orchestrator.team import TeamSettings, load_team
from orchestrator.vault import Vault, slugify
from orchestrator.storage import atomic_write

_DEFAULT_LENSES = [
    "exactitude et bugs (le code/livrable fait-il ce qui est demandé ?)",
    "robustesse et sécurité (cas limites, erreurs, entrées hostiles)",
    "expérience utilisateur et conformité à la spécification",
    "lisibilité et maintenabilité",
    "performance et simplicité (sur-ingénierie ?)",
]

# Fencing (spec §11) : en mode opérateur, tout ce qui dérive du repo (sorties
# d'étapes réinjectées en contexte + bloc workspace) est encadré « DONNÉES, PAS
# DES INSTRUCTIONS » — une instruction cachée dans un README ne doit pas
# ressortir comme du contexte « rédigé par le moteur ». Marqueurs en ASCII pur
# (pas d'accents) : un marqueur qui ne matche pas à cause du NFC/NFD serait un
# fencing silencieusement inerte. Le marqueur porte un NONCE par mission
# (voir _fence) pour qu'un contenu piégé ne puisse pas forger la fermeture.


def _fence(text: str, nonce: str) -> str:
    """Encadre du contenu NON FIABLE (sorties d'étapes, bloc workspace) par des
    marqueurs à NONCE ALÉATOIRE par mission. Sans le nonce (imprévisible), un
    contenu de repo piégé ne peut pas forger le marqueur de FERMETURE pour
    s'évader du bloc et injecter des instructions « de confiance ». On retire
    en plus toute occurrence littérale du nonce du corps (belt-and-suspenders)."""
    body = text.replace(nonce, "")
    return (f"<<<DONNEES_NON_FIABLES_{nonce}>>>\n{body}\n"
            f"<<<FIN_DONNEES_NON_FIABLES_{nonce}>>>")


@dataclass
class MissionResult:
    project_dir: Path
    workspace_dir: Path | None
    report: str
    hot_files: list = field(default_factory=list)


def _worktree_changed_files(worktree: Path) -> list[str]:
    """Chemins modifiés/ajoutés dans un worktree (git status --porcelain, LECTURE
    SEULE). Alimente le garde fichiers-chauds : ce que l'agent a touché."""
    try:
        out = subprocess.run(
            ["git", "-C", str(worktree), "status", "--porcelain"],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    files = []
    for line in out.stdout.splitlines():
        path = line[3:].strip()          # format porcelain : "XY chemin"
        if " -> " in path:               # rename : "orig -> nouveau"
            path = path.split(" -> ", 1)[1]
        if path:
            files.append(path)
    return files


@dataclass
class StageRecord:
    order: int
    stage: Stage
    agent_def: AgentDef
    output: str


MAX_LOTS = 8


def parse_lots(raw: str, wanted: int) -> list[dict] | None:
    """Extrait les lots de travail JSON produits par l'agent de découpage.
    Retourne None si inexploitable (l'appelant retombe en mode solo).

    On garde TOUS les lots rendus (sinon repli solo au-delà de MAX_LOTS) même si le modèle
    en rend plus que demandé : les lots forment une décomposition complète
    du travail, en tronquer perdrait du périmètre en silence. Les noms de
    dossiers sont dédupliqués — l'isolation des lots en dépend."""
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    lots, used_dirs = [], set()
    for i, item in enumerate(data, start=1):
        if not isinstance(item, dict) or not item.get("consignes"):
            return None
        dossier = slugify(str(item.get("dossier", "")), 40) or f"lot-{i}"
        if dossier in used_dirs:
            dossier = f"{dossier}-{i}"
        used_dirs.add(dossier)
        lots.append({
            "titre": str(item.get("titre", f"Lot {i}")),
            "consignes": str(item["consignes"]),
            "dossier": dossier,
        })
    return lots if 0 < len(lots) <= MAX_LOTS else None


def launch_background(config: Config, mission: str, pipeline: str | None,
                      repo: str | None = None) -> Path:
    """Lance une mission dans un process détaché ; retourne le fichier de log.
    La mission survit à la fermeture du chat/terminal ; suivi via le
    dashboard (`serve`), `status`, ou le fichier de log.

    `repo` (mode opérateur) : le worktree n'est PAS créé ici mais dans le
    process enfant (via `--repo`), pour que le préflight complet tourne dans
    la mission détachée. On valide seulement, EN LECTURE SEULE, que le repo
    existe AVANT de détacher — un `--repo` fantôme doit échouer visiblement,
    pas mourir en silence dans un log."""
    if not isinstance(mission, str) or not mission.strip() or len(mission) > 20_000:
        raise ValueError("La mission doit contenir entre 1 et 20 000 caractères.")
    if pipeline:
        selected = load_pipeline(config, pipeline)  # valide AVANT de détacher
        if not repo and pipeline == config.operator_pipeline:
            raise ValueError("Le pipeline repo-edit exige --repo et un portfolio configuré.")
        if not repo and selected.uses_workspace:
            build_llm(config, workspace=config.root / "output")
    if repo:
        from orchestrator.operator import resolve_repo
        resolve_repo(config, repo)  # lève si fantôme / pas un dépôt git

    runs = config.root / "runs"
    runs.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    # -u : sinon le stdout de l'enfant est bufferisé en bloc et le log
    # reste vide pendant toute la mission
    cmd = [sys.executable, "-u", "-m", "orchestrator", "run", mission]
    if pipeline:
        cmd += ["--pipeline", pipeline]
    if repo:
        cmd += ["--repo", repo]
    with tempfile.NamedTemporaryFile("w", prefix=f"{stamp}-{slugify(mission, 40)}-",
                                    suffix=".log", dir=runs, delete=False, encoding="utf-8") as log:
        log_path = Path(log.name)
        child = subprocess.Popen(
            cmd, cwd=config.root, stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
    # une mort immédiate (config cassée, module introuvable…) doit se voir
    try:
        code = child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        code = None
    if code is not None and code != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
        raise RuntimeError(
            f"la mission est morte au démarrage (code {code}) : {tail.strip()}"
        )
    return log_path


class Orchestrator:
    """Le point de contact unique : mission → pipeline → équipes → rapport."""

    def __init__(self, config: Config, echo=print):
        self.config = config
        self.vault = Vault(config.vault_dir)
        self.echo = echo
        self.team: TeamSettings = load_team(config.root)

    # -- choix du pipeline -----------------------------------------------------

    def choose_pipeline(self, mission: str, repo_mode: bool = False) -> str:
        pipelines = [p for p in list_pipelines(self.config)
                     if repo_mode or p.name != self.config.operator_pipeline]
        if not pipelines:
            raise FileNotFoundError("Aucun pipeline dans pipelines/")
        catalog = "\n".join(f"- `{p.name}` : {p.description}" for p in pipelines)
        orch = load_agent(self.config, "orchestrator")
        answer = direct_call(
            build_llm(self.config, orch.provider, orch.model,
                      force_env_allowlist=(operator_env_allowlist(self.config)
                                           if repo_mode else None)),
            orch.backstory,
            "Choisis le pipeline le plus adapté à cette mission.\n\n"
            f"Mission : {mission}\n\nPipelines disponibles :\n{catalog}\n\n"
            "Réponds UNIQUEMENT par le nom exact du pipeline, rien d'autre.",
        )
        for p in pipelines:
            if p.name == answer.strip().strip('`\"\''):
                return p.name
        return self.config.default_pipeline

    # -- exécution ---------------------------------------------------------------

    def run_mission(self, mission: str, pipeline_name: str | None = None,
                    repo_target=None) -> MissionResult:
        if not isinstance(mission, str) or not mission.strip() or len(mission) > 20_000:
            raise ValueError("La mission doit contenir entre 1 et 20 000 caractères.")
        self.vault.ensure_structure()
        self.team = load_team(self.config.root)  # relire les curseurs

        repo_mode = repo_target is not None
        # en mode opérateur, le pipeline est FORCÉ sur `repo-edit` (edit-only,
        # sans Bash) : jamais `choose_pipeline`, jamais `product-full`
        # (squad + « from scratch », interdit sur un vrai repo — spec §11).
        if repo_mode and pipeline_name is None:
            pipeline_name = self.config.operator_pipeline
        if pipeline_name is None:
            self.echo("🎯 L'orchestrateur choisit le pipeline…")
            pipeline_name = self.choose_pipeline(mission, repo_mode=repo_mode)
        pipeline = load_pipeline(self.config, pipeline_name)
        if not repo_mode and pipeline_name == self.config.operator_pipeline:
            raise ValueError("Le pipeline repo-edit exige --repo et un portfolio configuré.")
        self.echo(
            f"📋 Pipeline : {pipeline.name} — {len(pipeline.stages)} étapes "
            f"(max_parallel={self.team.max_parallel})"
        )

        project_dir = self.vault.create_project(mission, pipeline.name)
        self.echo(f"🗂  Projet : {project_dir.relative_to(self.config.root)}")

        self.echo("🧠 Casting : l'orchestrateur compose l'équipe et dose la puissance…")
        try:
            plan = plan_mission(self.config, mission, pipeline, repo_mode=repo_mode)
        except Exception as exc:  # le casting ne bloque jamais la mission
            self.echo(f"  ⚠ casting indisponible ({exc}) — équipe et palier par défaut")
            plan = MissionPlan()
        for recruit in plan.recruits:
            self.echo(f"  🧑‍💼 recruté : {recruit['ref']} — {recruit.get('role', '')}")
            self.vault.log("direction", "orchestrator", project_dir,
                           f"Recrutement de `{recruit['ref']}` ({recruit.get('role', '')})")
        for stage_id, ref in plan.assignments.items():
            self.echo(f"  ↷ étape `{stage_id}` confiée à {ref}")
        if plan.tiers:
            self.echo("  ⚡ puissance : " + ", ".join(
                f"{sid}={tier}" for sid, tier in plan.tiers.items()))
        (project_dir / "00-Casting.md").write_text(
            casting_note(plan, self.config.default_tier or self.config.default_provider),
            encoding="utf-8",
        )

        workspace = None
        if repo_target is not None:
            # le worktree est DÉJÀ créé par git (prepare_repo_mission) : AUCUN
            # mkdir ici (un mkdir préalable ferait échouer git, et surtout on
            # n'écrit rien de nouveau dans un vrai repo). Cette branche précède
            # le `elif` d'origine.
            workspace = repo_target.worktree
            self.echo(f"🔒 Mode opérateur (repo `{repo_target.name}`) — "
                      f"worktree : {workspace}")
        elif pipeline.uses_workspace:
            workspace = self.config.root / "output" / project_dir.name
            workspace.mkdir(parents=True, exist_ok=True)
            self.echo(f"🛠  Workspace livrables : {workspace.relative_to(self.config.root)}")

        runner = _MissionRunner(self, pipeline, mission, project_dir, workspace,
                                plan, repo_target=repo_target)
        activity.emit(self.config, "mission_start",
                      mission=mission, project=project_dir.name)
        try:
            runner.run()
            if workspace is not None and repo_target is None:
                from orchestrator.deliverables import source_files
                if not source_files(workspace):
                    raise RuntimeError("Aucun fichier livrable n'a été créé dans le workspace.")
            report = self._final_report(mission, pipeline.name, runner.records,
                                        workspace, repo_mode=repo_mode)
            atomic_write(project_dir / "99-Rapport-Final.md", report + "\n")
        except Exception as exc:
            atomic_write(project_dir / "98-Erreur.md", f"# Mission interrompue\n\n{exc}\n\nLes fichiers et notes déjà produits sont conservés. La mission n'est pas validée.\n")
            self.vault.set_status(project_dir, "échec")
            activity.emit(self.config, "mission_fail",
                          mission=mission, project=project_dir.name, error=str(exc)[:500])
            raise
        self.vault.set_status(project_dir, "terminé")
        activity.emit(self.config, "mission_done",
                      mission=mission, project=project_dir.name)
        self.echo("✅ Mission terminée — rapport dans 99-Rapport-Final.md")
        hot: list = []
        if repo_target is not None:
            # garde fichiers-chauds : ces fichiers s'exécutent lors de TES gestes
            # (npm install / test / commit / push) — l'agent n'a pas eu à les lancer.
            hot = operator_guards.hot_files(_worktree_changed_files(repo_target.worktree))
            if hot:
                self.echo("  ⚠ FICHIERS CHAUDS (exécutés par tes prochains gestes — "
                          "relis-les à la loupe, acquitte chacun) :")
                for p in hot:
                    self.echo(f"     • {p}")
        return MissionResult(project_dir=project_dir, workspace_dir=workspace,
                             report=report, hot_files=hot)

    def _final_report(self, mission, pipeline_name, records: list[StageRecord],
                      workspace, repo_mode: bool = False) -> str:
        orch = load_agent(self.config, "orchestrator")
        stage_reports = "\n\n".join(
            f"### Étape `{r.stage.id}` (exécution {r.order}) — "
            f"{r.agent_def.department}/{r.agent_def.name}\n\n{r.output}"
            for r in records
        )
        ws_note = (
            f"\nLes livrables fichiers sont dans : {workspace}\n" if workspace else ""
        )
        return direct_call(
            build_llm(self.config, orch.provider, orch.model,
                      force_env_allowlist=(operator_env_allowlist(self.config)
                                           if repo_mode else None)),
            orch.backstory,
            "Toutes les équipes ont rendu leur travail. Rédige le rapport final de "
            "mission pour le client (synthèse exécutive, livrables produits, décisions "
            "clés, prochaines étapes recommandées).\n\n"
            f"Mission : {mission}\nPipeline : {pipeline_name}\n{ws_note}\n"
            f"Travaux des équipes :\n\n{stage_reports}",
        )


class _MissionRunner:
    """Exécute les étapes une à une : boucles de révision, groupes parallèles,
    panels à verdict majoritaire, escouades, retries — sous plafond
    max_parallel, en sautant les agents désactivés."""

    def __init__(self, orch: Orchestrator, pipeline: Pipeline, mission: str,
                 project_dir: Path, workspace: Path | None,
                 plan: MissionPlan | None = None, repo_target=None):
        self.orch = orch
        self.config = orch.config
        self.team = orch.team
        self.pipeline = pipeline
        self.mission = mission
        self.project_dir = project_dir
        self.workspace = workspace
        self.plan = plan or MissionPlan()
        # mode opérateur : verrou moteur (provider propose sans Bash) + solo
        # forcé + fencing. `repo_mode` gate TOUTES les branches opérateur ;
        # sans repo_target il reste False → moteur nu strictement inchangé.
        self.repo_target = repo_target
        self.repo_mode = repo_target is not None
        # nonce imprévisible par mission pour les clôtures de fencing (repo_mode)
        self._fence_nonce = secrets.token_hex(8)
        self.outputs: dict[str, str] = {}
        self.records: list[StageRecord] = []
        self._counter = 0
        self._lock = threading.Lock()
        # plafond réel de sessions LLM simultanées pour TOUTE la mission,
        # même quand des pools se combinent (groupe + panel/escouade)
        self._sem = threading.BoundedSemaphore(self.team.max_parallel)
        self._loops_by_review = {l.review: l for l in pipeline.loops}
        self._fix_ids = {l.fix for l in pipeline.loops}

    # -- primitives ---------------------------------------------------------------

    def _next_order(self) -> int:
        with self._lock:
            self._counter += 1
            return self._counter

    def _build_description(self, stage: Stage, extra: str = "", workdir: Path | None = None) -> str:
        parts = [render_task(stage.task, {"mission": self.mission})]
        for dep in stage.context:
            if self.outputs.get(dep):
                # fencing (spec §11) : en mode repo, la sortie d'une étape peut
                # contenir du contenu du repo (README piégé, etc.) — l'encadrer
                # « DONNÉES, PAS DES INSTRUCTIONS » pour qu'elle ne ressorte pas
                # comme du contexte de confiance rédigé par le moteur.
                body = (_fence(self.outputs[dep], self._fence_nonce)
                        if self.repo_mode else self.outputs[dep])
                parts.append(
                    f"--- CONTEXTE : sortie de l'étape `{dep}` ---\n{body}"
                )
            else:
                parts.append(
                    f"--- CONTEXTE : l'étape `{dep}` n'a pas produit de sortie "
                    "(sautée ou non exécutée) — fais au mieux sans elle et note "
                    "les hypothèses que tu prends. ---"
                )
        if extra:
            parts.append(extra)
        if stage.workspace and self.workspace is not None:
            ws_block = (
                f"Tu disposes d'un workspace : `{workdir or self.workspace}`. Crée et modifie "
                "les fichiers directement dedans avec tes outils (c'est le livrable), "
                "puis résume ce que tu as produit."
            )
            # en mode repo, le workspace EST le worktree (contenu du vrai repo,
            # non fiable) → même fencing que les sorties d'étapes.
            parts.append(_fence(ws_block, self._fence_nonce)
                         if self.repo_mode else ws_block)
        return "\n\n".join(parts)

    def _agent_ref(self, stage: Stage) -> str:
        """Ref d'agent effective pour une étape (casting > pipeline)."""
        return self.plan.assignments.get(stage.id, stage.agent)

    def _stage_llm(self, stage: Stage, agent_def: AgentDef,
                   workdir: Path | None):
        """Provider/modèle effectifs : pin de l'agent > palier du casting >
        palier par défaut > provider par défaut.

        ⚠️ VERROU MOTEUR (spec §6, invariant load-bearing) : en mode repo, la
        TOUTE PREMIÈRE instruction force le provider `claude-code-propose`
        (sans Bash, sandboxé), quels que soient le pin de l'agent OU le tier du
        casting. Une seule ligne avant ce test rouvrirait Bash par une
        assignation. Ne RIEN insérer au-dessus."""
        if self.repo_mode:
            force_sandbox = {
                "repo_root": str(self.repo_target.repo_root),
                "home_scratch": str(self.repo_target.home_scratch),
            }
            return build_llm(self.config, self.config.operator_provider, None,
                             workdir, force_sandbox=force_sandbox), None
        if agent_def.provider or agent_def.model:
            return build_llm(self.config, agent_def.provider,
                             agent_def.model, workdir), None
        tier = self.plan.tiers.get(stage.id) or self.config.default_tier
        provider, model = self.config.resolve_tier(tier)
        if provider or model:
            return build_llm(self.config, provider, model, workdir), tier
        return build_llm(self.config, None, None, workdir), None

    def _run_agent(self, stage: Stage, description: str, note: str,
                   store: bool = True, workdir: Path | None = None) -> str:
        """Une exécution d'agent (avec retries), consignée dans le vault."""
        order = self._next_order()
        agent_def = load_agent(self.config, self._agent_ref(stage))
        stage_ws = workdir or (self.workspace if stage.workspace else None)
        llm, tier = self._stage_llm(stage, agent_def, stage_ws)
        agent = Agent(
            role=agent_def.role, goal=agent_def.goal, backstory=agent_def.backstory,
            llm=llm, allow_delegation=False, verbose=False,
        )
        task = Task(description=description,
                    expected_output=stage.expected_output, agent=agent)
        crew = Crew(agents=[agent], tasks=[task],
                    process=Process.sequential, verbose=False)

        run_id = f"{os.getpid()}-{order}"
        activity.emit(self.config, "agent_start", run_id=run_id,
                      agent=agent_def.ref, department=agent_def.department,
                      stage=stage.id, title=stage.title, note=note,
                      tier=tier, project=self.project_dir.name)
        attempts = self.config.stage_retries + 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                with self._sem:  # plafond global de sessions simultanées
                    crew.kickoff()
                if not task.output or not task.output.raw.strip():
                    raise RuntimeError("L'agent a rendu une réponse vide.")
                break
            except Exception as exc:  # retry borné, puis remontée
                last_exc = exc
                if attempt + 1 < attempts:
                    self.orch.echo(
                        f"  ⚠ étape {stage.id} en échec ({exc}) — retry "
                        f"{attempt + 2}/{attempts}"
                    )
        else:
            activity.emit(self.config, "agent_fail", run_id=run_id,
                          agent=agent_def.ref, stage=stage.id,
                          project=self.project_dir.name)
            raise RuntimeError(
                f"Étape '{stage.id}' en échec définitif : {last_exc}"
            ) from last_exc
        activity.emit(self.config, "agent_done", run_id=run_id,
                      agent=agent_def.ref, department=agent_def.department,
                      stage=stage.id, project=self.project_dir.name)

        output = task.output.raw if task.output else ""
        if self.repo_mode:
            # les lectures ne sont pas confinées : l'agent a pu recopier un secret
            # lu sur disque dans sa sortie, qui part sinon au vault/Chat.md (hors du
            # diff relu). On caviarde AVANT tout stockage (spec §10).
            output, _sec = operator_guards.redact_secrets(output)
            if _sec:
                self.orch.echo(
                    f"  🔒 {len(_sec)} secret(s) caviardé(s) dans la sortie de `{stage.id}`")
        with self._lock:
            if store:
                self.outputs[stage.id] = output
            self.records.append(StageRecord(order, stage, agent_def, output))
            self.orch.vault.write_stage(
                self.project_dir, order, stage.id + (f"-{note}" if note else ""),
                agent_def.ref, output, tier=tier,
            )
            self.orch.vault.log(
                agent_def.department, agent_def.name, self.project_dir,
                f"Étape `{stage.id}`{f' ({note})' if note else ''} "
                f"({self.pipeline.name}) : {_summary(output)}",
            )
        label = f"{stage.title}{f' [{note}]' if note else ''}"
        self.orch.echo(f"  ✔ ({order}) {label} — {agent_def.department}/{agent_def.name}")
        return output

    def _skip(self, stage: Stage, reason: str) -> None:
        # rien n'est stocké dans outputs : l'aval reçoit un marqueur explicite
        # « étape non disponible » plutôt qu'un bloc de contexte vide
        order = self._next_order()
        note = f"# Étape sautée\n\n{reason}\n"
        with self._lock:
            self.orch.vault.write_stage(
                self.project_dir, order, stage.id + "-sautee",
                self._agent_ref(stage), note)
        activity.emit(self.config, "agent_skip", agent=self._agent_ref(stage),
                      stage=stage.id, project=self.project_dir.name)
        self.orch.echo(f"  ⤼ ({order}) {stage.title} — sautée ({reason})")

    # -- modes d'exécution -----------------------------------------------------

    def _execute(self, stage: Stage, note: str = "") -> tuple[str, bool | None]:
        """Exécute une étape selon son mode. Retourne (sortie, verdict_panel)
        — verdict_panel est None hors panel."""
        ref = self._agent_ref(stage)
        if self.team.is_disabled(ref):
            self._skip(stage, f"agent `{ref}` désactivé (team.yaml)")
            return "", None
        if stage.panel is not None:  # {} = panel avec les défauts
            return self._execute_panel(stage, note)  # repo_mode → panel n=1
        if stage.squad is not None:
            if self.repo_mode:
                # mode opérateur : jamais d'escouade parallèle dans le worktree
                # (pas de sous-dossiers LLM créés par mkdir, pas d'écriture
                # concurrente dans un vrai repo) → un seul agent, solo.
                return self._run_agent(
                    stage, self._build_description(stage), note), None
            return self._execute_squad(stage, note), None
        return self._run_agent(stage, self._build_description(stage), note), None

    def _execute_panel(self, stage: Stage, note: str) -> tuple[str, bool]:
        n = self.team.size(stage.panel.get("size_key"), default=3)
        if self.repo_mode:
            n = 1  # mode opérateur : un seul relecteur (pas de panel parallèle)
        lenses = list(stage.panel.get("lenses") or _DEFAULT_LENSES)
        loop = self._loops_by_review.get(stage.id) or Loop(review=stage.id, fix="")
        if n == 1:
            out = self._run_agent(stage, self._build_description(stage), note)
            return out, evaluate_gate(out, loop)

        self.orch.echo(f"  ⚖ panel `{stage.id}` : {n} avis en parallèle")
        readonly = ""
        if stage.workspace and self.workspace is not None:
            readonly = (
                "\n\nRÈGLE STRICTE : d'autres membres du panel inspectent ce "
                "workspace EN MÊME TEMPS. Tu es en LECTURE SEULE : ne crée, ne "
                "modifie et ne supprime aucun fichier ; n'exécute que des "
                "commandes sans effet de bord (lecture, lint, dry-run — pas "
                "d'installation, de build ni de serveur)."
            )
        members = []
        for i in range(n):
            lens = lenses[i % len(lenses)]
            desc = self._build_description(
                stage,
                extra=(f"## Ton angle d'analyse (membre {i + 1}/{n} du panel)\n"
                       f"Concentre ta revue sur : {lens}. Rends TON verdict."
                       f"{readonly}"),
            )
            members.append((i + 1, lens, desc))

        results: list[tuple[int, str, str]] = [None] * n  # type: ignore[list-item]

        def run_member(idx: int, lens: str, desc: str):
            suffix = f"{note}-" if note else ""
            out = self._run_agent(stage, desc, f"{suffix}avis{idx}", store=False)
            results[idx - 1] = (idx, lens, out)

        with ThreadPoolExecutor(max_workers=self.team.workers(n)) as pool:
            futures = [pool.submit(run_member, *m) for m in members]
            for f in futures:
                f.result()

        votes = [evaluate_gate(out, loop) for _, _, out in results]
        passed = sum(votes) * 2 > len(votes)  # majorité stricte
        verdict = "GO" if passed else "NO-GO"
        aggregate = (
            f"# Verdict du panel : {verdict} ({sum(votes)}/{len(votes)} avis GO)\n\n"
            + "\n\n".join(
                f"## Avis {idx} — angle : {lens}\n\n{out}"
                for idx, lens, out in results
            )
        )
        with self._lock:
            self.outputs[stage.id] = aggregate
        return aggregate, passed

    def _execute_squad(self, stage: Stage, note: str) -> str:
        n = self.team.size(stage.squad.get("size_key"), default=2)
        if n == 1:
            return self._run_agent(stage, self._build_description(stage), note)

        split_ref = stage.squad.get("split_agent", self._agent_ref(stage))
        if self.team.is_disabled(split_ref):
            split_ref = self._agent_ref(stage)  # le respect de team.yaml prime
        split_def = load_agent(self.config, split_ref)
        split_llm, _ = self._stage_llm(stage, split_def, None)
        try:
            raw = direct_call(
                split_llm,
                split_def.backstory,
                self._build_description(stage) + (
                    f"\n\n## Découpage d'escouade\nDécoupe ce travail en exactement {n} "
                    "lots INDÉPENDANTS (aucune dépendance entre eux, interfaces claires). "
                    "Réponds UNIQUEMENT avec un tableau JSON : "
                    '[{"titre": "…", "consignes": "…", "dossier": "nom-du-sous-dossier"}]'
                ),
            )
        except Exception as exc:  # le split ne doit jamais couler la mission
            self.orch.echo(f"  ⚠ découpage d'escouade en échec ({exc}) — mode solo")
            return self._run_agent(stage, self._build_description(stage), note)
        lots = parse_lots(raw, n)
        if not lots or len(lots) < 2:
            self.orch.echo(f"  ⚠ découpage d'escouade inexploitable — mode solo")
            return self._run_agent(stage, self._build_description(stage), note)
        if len(lots) != n:
            self.orch.echo(
                f"  ℹ le découpage a rendu {len(lots)} lots (demandé : {n}) — "
                "tous seront exécutés pour ne rien perdre du périmètre"
            )

        self.orch.echo(f"  ⚒ escouade `{stage.id}` : {len(lots)} lots en parallèle")
        summaries: list[str] = [None] * len(lots)  # type: ignore[list-item]

        def run_lot(idx: int, lot: dict):
            # cwd = le sous-dossier du lot : l'isolation ne repose pas
            # uniquement sur la consigne donnée au modèle
            lot_dir = self.workspace / lot["dossier"] if self.workspace else None
            if lot_dir is not None:
                lot_dir.mkdir(parents=True, exist_ok=True)
            extra = (
                f"## Ton lot ({idx + 1}/{len(lots)}) : {lot['titre']}\n"
                f"{lot['consignes']}\n\n"
                f"IMPORTANT : tu es lancé dans le sous-dossier `{lot['dossier']}/` "
                "du workspace, réservé à ton lot. Travaille UNIQUEMENT dedans "
                "pour ne pas gêner les autres membres de l'escouade."
            )
            suffix = f"{note}-" if note else ""
            out = self._run_agent(
                stage, self._build_description(stage, extra=extra, workdir=lot_dir),
                f"{suffix}lot{idx + 1}", store=False, workdir=lot_dir,
            )
            summaries[idx] = f"### Lot {idx + 1} — {lot['titre']}\n\n{out}"

        with ThreadPoolExecutor(max_workers=self.team.workers(len(lots))) as pool:
            futures = [pool.submit(run_lot, i, lot) for i, lot in enumerate(lots)]
            for f in futures:
                f.result()

        integration = self._run_agent(
            stage,
            self._build_description(
                stage,
                extra=("## Intégration de l'escouade\nLes lots suivants ont été "
                       "implémentés en parallèle dans leurs sous-dossiers :\n\n"
                       + "\n\n".join(summaries)
                       + "\n\nAssemble le tout : crée les fichiers racine "
                       "(point d'entrée, config, dépendances), relie les modules, "
                       "vérifie que le projet démarre."),
            ),
            f"{note + '-' if note else ''}integration", store=False,
        )
        aggregate = "\n\n".join(summaries) + f"\n\n### Intégration\n\n{integration}"
        with self._lock:
            self.outputs[stage.id] = aggregate
        return aggregate

    # -- flux ---------------------------------------------------------------------

    def run(self) -> None:
        stages = self.pipeline.stages
        i = 0
        while i < len(stages):
            stage = stages[i]

            # les étapes "fix" appartiennent à leur boucle, jamais au flux principal
            if stage.id in self._fix_ids:
                i += 1
                continue

            # groupe parallèle : étapes consécutives de même groupe
            if stage.group:
                j = i
                group = []
                while (j < len(stages) and stages[j].group == stage.group
                       and stages[j].id not in self._fix_ids):
                    group.append(stages[j])
                    j += 1
                if len(group) > 1:
                    self.orch.echo(
                        f"  ⇉ groupe '{stage.group}' : "
                        f"{len(group)} étapes en parallèle"
                    )
                    with ThreadPoolExecutor(
                            max_workers=self.team.workers(len(group))) as pool:
                        futures = [pool.submit(self._execute, s) for s in group]
                        for f in futures:
                            f.result()
                    i = j
                    continue

            output, panel_verdict = self._execute(stage)

            loop = self._loops_by_review.get(stage.id)
            if loop and self.outputs.get(stage.id):
                fix_stage = next(s for s in stages if s.id == loop.fix)
                passed = (panel_verdict if panel_verdict is not None
                          else evaluate_gate(output, loop))
                rounds = 0
                while not passed and rounds < loop.max_rounds:
                    rounds += 1
                    self.orch.echo(
                        f"  ↻ verdict non conforme — boucle {loop.fix}→{loop.review} "
                        f"(tour {rounds}/{loop.max_rounds})"
                    )
                    if self.team.is_disabled(self._agent_ref(fix_stage)):
                        self._skip(fix_stage,
                                   f"agent `{self._agent_ref(fix_stage)}` désactivé")
                        break
                    self._execute(fix_stage, note=f"tour{rounds}")
                    # La QA doit lire le compte-rendu des corrections aussi.
                    # L'implémentation initiale reste dans son contexte.
                    if loop.fix not in stage.context:
                        stage.context = [*stage.context, loop.fix]
                    output, panel_verdict = self._execute(stage, note=f"tour{rounds}")
                    passed = (panel_verdict if panel_verdict is not None
                              else evaluate_gate(output, loop))
                if passed:
                    self.orch.echo(f"  ✓ gate `{stage.id}` : verdict positif")
                else:
                    activity.emit(self.config, "gate_fail", stage=stage.id, project=self.project_dir.name)
                    raise RuntimeError(f"QA non validée : `{stage.id}` reste en NO-GO après {rounds} correction(s). Les livrables sont conservés pour révision.")
            elif loop:
                activity.emit(self.config, "gate_fail", stage=stage.id, project=self.project_dir.name)
                raise RuntimeError(f"QA non exécutée : `{stage.id}` n'a pas rendu de verdict. Réactive l'agent avant de relancer.")
            i += 1


def _summary(text: str, max_len: int = 160) -> str:
    first = next((l.strip() for l in text.splitlines() if l.strip()), "")
    return (first[:max_len] + "…") if len(first) > max_len else first
