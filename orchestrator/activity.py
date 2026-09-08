from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from orchestrator.config import Config

ACTIVITY_FILE = "runs/activity.jsonl"
_MAX_TAIL_BYTES = 256 * 1024


def _path(config: Config) -> Path:
    return config.root / ACTIVITY_FILE


def emit(config: Config, event: str, **fields) -> None:
    """Ajoute un événement au flux d'activité (une ligne JSON).

    Alimente le Bureau animé du dashboard. Les appends d'une ligne courte
    sont atomiques sur POSIX, donc multi-process (missions détachées) sans
    verrou. Ne doit jamais faire échouer une mission : erreurs avalées."""
    try:
        path = _path(config)
        path.parent.mkdir(exist_ok=True)
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "event": event,
            **fields,
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def tail_events(config: Config, limit: int = 200) -> list[dict]:
    """Les derniers événements du flux (lecture du tail du fichier)."""
    path = _path(config)
    if not path.exists():
        return []
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - _MAX_TAIL_BYTES))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    events = []
    for line in lines[-limit:]:
        try:
            record = json.loads(line)
            if isinstance(record, dict):
                events.append(record)
        except json.JSONDecodeError:
            continue
    return events


def process_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def current_activity(config: Config, limit: int = 200) -> dict:
    """État vivant du bureau : agents actuellement au travail + flux récent.

    Un agent est « au travail » si son événement `start` n'a pas encore été
    suivi du `done`/`fail` portant le même `run_id`."""
    events = tail_events(config, limit)
    active: dict[str, dict] = {}
    for record in events:
        run_id = record.get("run_id")
        if not run_id:
            continue
        if record.get("event") == "agent_start":
            active[run_id] = record
        elif record.get("event") in ("agent_done", "agent_fail"):
            active.pop(run_id, None)
    return {"active": [e for e in active.values() if process_alive(e.get("pid"))], "recent": events[-30:]}
