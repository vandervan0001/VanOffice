from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

import yaml

from orchestrator.config import Config, data_files


@dataclass
class AgentDef:
    """Un employé de l'entreprise, défini en markdown (frontmatter + prompt)."""

    ref: str                 # ex. "dev/developer" ou "orchestrator"
    name: str
    department: str
    role: str
    goal: str
    backstory: str
    provider: str | None = None
    model: str | None = None
    skills: list[str] = field(default_factory=list)


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            meta = yaml.safe_load(parts[1]) or {}
            return meta, parts[2].strip()
    return {}, text.strip()


def definition_path(root: Path, ref: str) -> Path:
    if not isinstance(ref, str) or not re.fullmatch(r"[\w-]+(?:/[\w-]+)*", ref):
        raise ValueError("Référence d'agent ou de skill invalide.")
    path = root / f"{ref}.md"
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("La définition doit rester dans son dossier.")
    return path


def _load_skill(config: Config, skill: str) -> str:
    path = definition_path(config.skills_dir, skill)
    if not path.exists():
        raise FileNotFoundError(f"Skill '{skill}' introuvable ({path})")
    return path.read_text(encoding="utf-8").strip()


def load_agent(config: Config, ref: str) -> AgentDef:
    path = definition_path(config.agents_dir, ref)
    if not path.exists():
        raise FileNotFoundError(f"Agent '{ref}' introuvable ({path})")
    meta, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
    if not isinstance(meta, dict):
        raise ValueError(f"Agent '{ref}' : le frontmatter doit être un objet YAML.")

    skills = meta.get("skills", []) or []
    if not isinstance(skills, list):
        raise ValueError(f"Agent '{ref}' : skills doit être une liste.")
    backstory_parts = [body]
    for skill in skills:
        backstory_parts.append(f"## Skill : {skill}\n\n{_load_skill(config, skill)}")

    role = meta.get("role", Path(ref).name)
    return AgentDef(
        ref=ref,
        name=meta.get("name", Path(ref).name),
        department=meta.get("department", Path(ref).parent.name or "general"),
        role=role,
        goal=meta.get("goal", role),
        backstory="\n\n".join(backstory_parts),
        provider=meta.get("provider"),
        model=meta.get("model"),
        skills=skills,
    )


def list_agents(config: Config) -> list[AgentDef]:
    agents = []
    for path in data_files(config.agents_dir, "*.md", recursive=True):
        ref = str(path.relative_to(config.agents_dir).with_suffix(""))
        agents.append(load_agent(config, ref))
    return agents
