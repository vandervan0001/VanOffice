from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from orchestrator.storage import atomic_write

TEAM_FILE = "team.yaml"

_DEFAULT_TEAM = """\
# Réglages d'équipe — pilotables depuis le dashboard (`serve`).
#
# max_parallel : plafond d'agents simultanés PAR MISSION (= sessions CLI/API
#   en parallèle). C'est ton curseur de débit d'abonnement — attention :
#   N missions en arrière-plan = jusqu'à N × max_parallel sessions.
# sizes : taille des équipes à géométrie variable, référencées par les
#   pipelines via `size_key` (panel QA, escouade dev…).
# agents.disabled : agents désactivés — leurs étapes sont sautées.

max_parallel: 4
sizes:
  qa_panel: 3
  dev_squad: 2
agents:
  disabled: []
"""


@dataclass
class TeamSettings:
    max_parallel: int = 4
    sizes: dict = field(default_factory=dict)
    disabled: set = field(default_factory=set)

    def size(self, key: str | None, default: int = 1) -> int:
        if not key:
            return default
        try:
            return max(1, min(8, int(self.sizes.get(key, default))))
        except (TypeError, ValueError, OverflowError):
            return default

    def is_disabled(self, agent_ref: str) -> bool:
        return agent_ref in self.disabled

    def workers(self, wanted: int) -> int:
        """Nombre de workers réellement accordés pour `wanted` tâches."""
        return max(1, min(wanted, self.max_parallel))


def team_path(root: Path) -> Path:
    return root / TEAM_FILE


def load_team(root: Path) -> TeamSettings:
    """Charge team.yaml, en le créant avec les défauts s'il n'existe pas.
    Tolérant à tout contenu (YAML non-dict, types farfelus) : on retombe
    sur les défauts plutôt que de faire planter serveur ou mission."""
    path = team_path(root)
    if not path.exists():
        path.write_text(_DEFAULT_TEAM, encoding="utf-8")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    agents = data.get("agents")
    if not isinstance(agents, dict):
        agents = {}
    sizes = data.get("sizes")
    if not isinstance(sizes, dict):
        sizes = {}
    disabled = agents.get("disabled")
    if not isinstance(disabled, (list, set, tuple)):
        disabled = []
    try:
        max_parallel = max(1, min(16, int(data.get("max_parallel", 4))))
    except (TypeError, ValueError, OverflowError):
        max_parallel = 4
    return TeamSettings(
        max_parallel=max_parallel,
        sizes=dict(sizes),
        disabled={str(a) for a in disabled},
    )


def save_team(root: Path, settings: TeamSettings) -> None:
    payload = {
        "max_parallel": settings.max_parallel,
        "sizes": settings.sizes,
        "agents": {"disabled": sorted(settings.disabled)},
    }
    content = (
        "# Réglages d'équipe — modifiés via le dashboard ou à la main.\n"
        + yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
    )
    # écriture atomique : une mission détachée peut lire pendant l'écriture
    path = team_path(root)
    atomic_write(path, content)
