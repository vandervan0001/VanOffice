from pathlib import Path

from orchestrator.casting import MissionPlan, _parse_json_object, create_agent_file, casting_note
from orchestrator.config import Config
from orchestrator.llm import build_llm

ROOT = Path(__file__).resolve().parents[1]


def test_parse_json_object_tolerates_prose():
    raw = 'Voici mon plan :\n{"recruits": [], "tiers": {"spec": "eco"}}\nVoilà.'
    assert _parse_json_object(raw)["tiers"] == {"spec": "eco"}
    assert _parse_json_object("pas de json") is None


def test_create_agent_file_writes_and_never_overwrites(tmp_path):
    cfg = Config(root=tmp_path, paths={"agents": "agents"})
    recruit = {"department": "data", "name": "Data Analyst",
               "role": "Analyste data", "goal": "Analyser",
               "prompt": "Tu es l'analyste data."}
    ref = create_agent_file(cfg, recruit)
    assert ref == "data/data-analyst"
    path = cfg.agents_dir / "data/data-analyst.md"
    original = path.read_text(encoding="utf-8")
    assert "Tu es l'analyste data." in original

    recruit["prompt"] = "PROMPT ÉCRASANT"
    assert create_agent_file(cfg, recruit) == ref
    assert path.read_text(encoding="utf-8") == original  # jamais écrasé


def test_create_agent_file_rejects_incomplete(tmp_path):
    cfg = Config(root=tmp_path, paths={"agents": "agents"})
    assert create_agent_file(cfg, {"department": "x"}) is None


def test_resolve_tier():
    cfg = Config(root=ROOT, tiers={"eco": {"provider": "p", "model": "m"}})
    assert cfg.resolve_tier("eco") == ("p", "m")
    assert cfg.resolve_tier("inconnu") == (None, None)
    assert cfg.resolve_tier(None) == (None, None)


def test_cli_model_injection():
    cfg = Config(root=ROOT, providers={
        "cli": {"type": "cli", "command": ["claude", "-p", "{prompt}"]},
    })
    llm = build_llm(cfg, "cli", model="haiku")
    assert llm.command == ["claude", "-p", "--model", "haiku", "{prompt}"]
    assert build_llm(cfg, "cli").command == ["claude", "-p", "{prompt}"]


def test_cli_model_injection_custom_args():
    cfg = Config(root=ROOT, providers={
        "codex": {"type": "cli", "command": ["codex", "exec", "{system}\n{prompt}"],
                  "model_args": ["-m", "{model}"]},
    })
    llm = build_llm(cfg, "codex", model="o4-mini")
    assert llm.command == ["codex", "exec", "-m", "o4-mini", "{system}\n{prompt}"]


def test_casting_note_mentions_decisions():
    plan = MissionPlan(recruits=[{"ref": "data/analyst", "role": "Analyste"}],
                       assignments={"spec": "data/analyst"},
                       tiers={"spec": "eco"})
    note = casting_note(plan, "standard")
    assert "data/analyst" in note and "eco" in note and "standard" in note
