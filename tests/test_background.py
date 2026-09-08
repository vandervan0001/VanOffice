"""Une mission détachée traverse la CLI et persiste réellement ses résultats."""
import json
import shutil
import time
from pathlib import Path

import yaml

from test_release import studio


def test_background_launch_uses_saved_provider_and_finishes(studio):
    from orchestrator.core import launch_background
    from orchestrator.vault import Vault
    config = studio("pass")
    shutil.copytree(Path(__file__).resolve().parents[1] / "orchestrator", config.root / "orchestrator",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (config.root / "config.yaml").write_text(yaml.safe_dump({
        "default_provider": config.default_provider, "providers": config.providers,
        "default_pipeline": "test", "stage_retries": 0,
    }))
    log = launch_background(config, "Mission détachée", "test")
    assert log.exists()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        events_file = config.root / "runs" / "activity.jsonl"
        events = [json.loads(line) for line in events_file.read_text().splitlines()] if events_file.exists() else []
        if any(e["event"] in ("mission_done", "mission_fail") for e in events):
            break
        time.sleep(.1)
    assert any(e["event"] == "mission_done" for e in events), log.read_text()
    project = next(Vault(config.vault_dir).projects.iterdir())
    assert (config.root / "output" / project.name / "generated.py").exists()
    assert (project / "99-Rapport-Final.md").exists()
