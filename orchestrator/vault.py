from __future__ import annotations
import fcntl
import os

import re
import unicodedata
from datetime import datetime
from pathlib import Path

import yaml
from orchestrator.storage import atomic_write

DEPARTMENTS_DOC = """# Départements

Chaque département a son logbook dans `Logbooks/<departement>.md`.
Les agents y consignent chaque intervention (horodatée, liée au projet).
"""


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:max_len].rstrip("-") or "projet"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def read_front_matter(path: Path) -> dict:
    """Le frontmatter YAML d'une note, ou {} si elle n'en a pas."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        # ValueError couvre UnicodeDecodeError : un fichier binaire tombé dans
        # le vault (AppleDouble `._x.md`, cf. config.data_files) ne doit pas
        # faire lever un simple lecteur de frontmatter
        return {}
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        data = yaml.safe_load(parts[1])
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def read_stage_meta(path: Path) -> dict:
    """Le frontmatter d'une note d'ÉTAPE : {} si ce n'en est pas une.

    Le critère est la présence de `stage:`, posé par le seul `write_stage`.
    C'est ce qui exclut d'eux-mêmes 00-Mission.md, 00-Casting.md et
    99-Rapport-Final.md (écrits en write_text direct) — et tout futur fichier
    du même genre, sans liste d'exclusions à maintenir.
    """
    meta = read_front_matter(path)
    return meta if meta.get("stage") else {}


class Vault:
    """Le vault Obsidian : mémoire partagée et vue globale de l'entreprise."""

    def __init__(self, root: Path):
        self.root = root
        self.projects = root / "Projects"
        self.logbooks = root / "Logbooks"

    # -- structure -----------------------------------------------------------

    def ensure_structure(self) -> None:
        self.projects.mkdir(parents=True, exist_ok=True)
        self.logbooks.mkdir(parents=True, exist_ok=True)
        readme = self.root / "README.md"
        if not readme.exists():
            readme.write_text(DEPARTMENTS_DOC, encoding="utf-8")
        if not (self.root / "Dashboard.md").exists():
            self.update_dashboard()

    # -- projets ---------------------------------------------------------------

    def create_project(self, mission: str, pipeline: str) -> Path:
        slug = slugify(mission)
        base = self.projects / f"{datetime.now():%Y-%m-%d}-{slug}"
        suffix, project_dir = 1, base
        while True:
            try:
                project_dir.mkdir(parents=True)
                break
            except FileExistsError:
                suffix += 1
                project_dir = Path(f"{base}-{suffix}")
        self._write_meta(project_dir, {
            "mission": mission,
            "pipeline": pipeline,
            "status": "en cours",
            "pid": os.getpid(),
            "created": _now(),
        })
        (project_dir / "00-Mission.md").write_text(
            f"# Mission\n\n> {mission}\n\n- Pipeline : `{pipeline}`\n- Créé : {_now()}\n",
            encoding="utf-8",
        )
        self.update_dashboard()
        return project_dir

    def _meta_path(self, project_dir: Path) -> Path:
        return project_dir / "project.md"

    def _write_meta(self, project_dir: Path, meta: dict) -> None:
        front = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
        body = (
            f"# {meta.get('mission', project_dir.name)}\n\n"
            f"Statut : **{meta.get('status')}** — voir les notes d'étapes dans ce dossier.\n"
        )
        atomic_write(self._meta_path(project_dir), f"---\n{front}\n---\n\n{body}")

    def read_meta(self, project_dir: Path) -> dict:
        return read_front_matter(self._meta_path(project_dir))

    def set_status(self, project_dir: Path, status: str) -> None:
        meta = self.read_meta(project_dir)
        meta["status"] = status
        meta["updated"] = _now()
        self._write_meta(project_dir, meta)
        self.update_dashboard()

    def write_stage(
        self, project_dir: Path, order: int, stage_id: str,
        agent_ref: str, content: str, tier: str | None = None,
    ) -> Path:
        """Consigne une exécution (ou un saut) dans le vault.

        `tier` est la SEULE trace durable du palier : activity.jsonl n'est
        qu'un tail borné dans `runs/` (non versionné), donc un projet terminé
        n'y a plus rien. Absent quand il n'y a pas de palier à noter (agent
        épinglé qui échappe au casting, étape sautée) : la clé disparaît
        plutôt que de porter une valeur inventée.

        ATTENTION — `stage:` est écrit BRUT ici alors que le nom de fichier
        est slugifié. L'appariement note→étape se fait sur le frontmatter.
        """
        path = project_dir / f"{order:02d}-{slugify(stage_id)}.md"
        front = {"stage": stage_id, "agent": agent_ref, "date": _now()}
        if tier:
            front["tier"] = tier
        header = yaml.safe_dump(front, allow_unicode=True, sort_keys=False).strip()
        atomic_write(path, f"---\n{header}\n---\n\n{content}\n")
        return path

    # -- logbooks ---------------------------------------------------------------

    def log(self, department: str, agent_name: str, project_dir: Path, message: str) -> None:
        path = self.logbooks / f"{slugify(department)}.md"
        entry = (
            f"\n## {_now()} — {agent_name}\n\n"
            f"- Projet : [[{project_dir.name}/project|{project_dir.name}]]\n"
            f"- {message}\n"
        )
        with path.open("a", encoding="utf-8") as fh:
            # Plusieurs missions partagent ce journal. L'ouverture en ajout
            # ne tronque jamais ; l'en-tête et l'entrée partagent le verrou.
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                if os.fstat(fh.fileno()).st_size == 0:
                    fh.write(f"# Logbook — {department}\n")
                fh.write(entry)
                # Les autres processus doivent voir l'en-tête avant de
                # tester la taille du fichier sous leur propre verrou.
                fh.flush()
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    # -- dashboard ---------------------------------------------------------------

    def update_dashboard(self) -> None:
        rows = []
        for project_dir in sorted(self.projects.iterdir() if self.projects.exists() else []):
            if not project_dir.is_dir():
                continue
            meta = self.read_meta(project_dir)
            rows.append(
                f"| [[{project_dir.name}/project\\|{project_dir.name}]] "
                f"| {meta.get('status', '?')} | `{meta.get('pipeline', '?')}` "
                f"| {meta.get('updated') or meta.get('created', '')} |"
            )
        table = (
            "| Projet | Statut | Pipeline | Dernière activité |\n"
            "|---|---|---|---|\n" + "\n".join(rows)
            if rows else "*Aucun projet pour l'instant.*"
        )
        atomic_write(self.root / "Dashboard.md",
            f"# 🎯 Dashboard\n\nVue globale de l'orchestrateur — mise à jour {_now()}.\n\n"
            f"{table}\n\n## Logbooks\n\n"
            "Voir le dossier [[Logbooks]] : un logbook par département.\n",
        )
