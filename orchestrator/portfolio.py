"""Portfolio : registry de repos externes + état git LECTURE SEULE.

Additif et config-gated : sans un fichier portfolio.yaml à la racine de config,
load_portfolio() renvoie [] et le moteur se comporte comme avant. Ne dépend PAS
de core (pas de crewai) : reste chargeable < 2 s comme derive.py.

Règle dure : on ne fait JAMAIS d'écriture git ni de mkdir sur un repo cible.
Un chemin absent reste absent (pas de repo fantôme).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from orchestrator.config import Config

PORTFOLIO_FILE = "portfolio.yaml"


def portfolio_path(config: Config) -> Path:
    return config.root / config.paths.get("portfolio", PORTFOLIO_FILE)


def load_portfolio(config: Config) -> list[dict]:
    """Lit portfolio.yaml → liste de repos (dicts). [] si absent/illisible.

    Un repo sans `path` est ignoré (entrée incomplète)."""
    path = portfolio_path(config)
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return []
    repos = (data.get("repos") or []) if isinstance(data, dict) else []
    return [r for r in repos if isinstance(r, dict) and r.get("path")]


def _git(repo: Path, *args: str) -> str:
    """git LECTURE SEULE dans `repo`. Renvoie stdout strippé, '' en cas d'échec
    (repo absent, pas un repo, pas d'upstream…). Ne lève jamais."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def repo_state(repo: dict) -> dict:
    """État git LECTURE SEULE d'un repo du registry. N'écrit jamais, ne crée
    jamais de dossier. `deploy` = 'inconnu' sauf preuve du contraire (KB :
    jamais prétendre 'déployé')."""
    path = Path(repo["path"])
    exists = (path / ".git").exists()
    branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD") if exists else ""
    dirty = bool(_git(path, "status", "--porcelain")) if exists else False
    ahead = behind = 0
    if exists:
        counts = _git(path, "rev-list", "--left-right", "--count", "@{u}...HEAD")
        if "\t" in counts:
            left, right = counts.split("\t")[:2]  # left=upstream(behind), right=HEAD(ahead)
            behind = int(left or 0)
            ahead = int(right or 0)
    last = _git(path, "log", "-1", "--format=%h %s") if exists else ""
    if repo.get("deploy_decoupled") is False:
        deploy = "auto (push=deploy)"   # ex. Cloudflare Pages : push main = prod ⚠️
    else:
        deploy = "inconnu"             # découplé/indéterminable → jamais 'déployé'
    return {
        "name": repo.get("name", path.name),
        "role": repo.get("role", ""),
        "exists": exists,
        "branch": branch,
        "dirty": dirty,
        "ahead": ahead,
        "behind": behind,
        "last_commit": last,
        "deploy": deploy,
    }


def portfolio_state(config: Config) -> list[dict]:
    """État de tous les repos du registry, dans l'ordre du fichier. [] si pas de
    registry (config-gated)."""
    return [repo_state(r) for r in load_portfolio(config)]
