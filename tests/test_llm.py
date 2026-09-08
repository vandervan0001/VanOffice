from pathlib import Path

import pytest

from orchestrator.config import Config
from orchestrator.llm import LLMBuildError, SubscriptionCLI, _flatten, build_llm

ROOT = Path(__file__).resolve().parents[1]


def test_flatten_separates_system_from_conversation():
    system, prompt = _flatten([
        {"role": "system", "content": "Tu es dev."},
        {"role": "user", "content": "Fais X"},
        {"role": "assistant", "content": [{"type": "text", "text": "OK"}]},
    ])
    assert system == "Tu es dev."
    assert "[user]\nFais X" in prompt and "OK" in prompt


def test_flatten_accepts_plain_string():
    assert _flatten("juste un prompt") == ("", "juste un prompt")


def test_subscription_cli_runs_command(tmp_path):
    script = tmp_path / "fake.sh"
    script.write_text("#!/bin/bash\necho \"S=$1 P=$2\"\n", encoding="utf-8")
    script.chmod(0o755)
    llm = SubscriptionCLI(model="fake", command=[str(script), "{system}", "{prompt}"])
    out = llm.call([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hello"},
    ])
    assert out.startswith("S=sys P=")


def test_subscription_cli_strips_nul_bytes(tmp_path):
    script = tmp_path / "nul.sh"
    script.write_text("#!/bin/bash\nprintf 'avant\\x00apres'\n", encoding="utf-8")
    script.chmod(0o755)
    llm = SubscriptionCLI(model="fake", command=[str(script)])
    assert llm.call("x") == "avantapres"  # le NUL ne se propage pas


def test_build_llm_unknown_provider():
    cfg = Config(root=ROOT, providers={})
    with pytest.raises(LLMBuildError, match="absent de config.yaml"):
        build_llm(cfg, "nope")


def test_build_llm_workspace_switches_command(tmp_path):
    cfg = Config(root=ROOT, providers={
        "cli": {"type": "cli", "command": ["a", "{prompt}"],
                "workspace_command": ["b", "{prompt}"]},
    })
    assert build_llm(cfg, "cli").command[0] == "a"
    assert build_llm(cfg, "cli", workspace=tmp_path).command[0] == "b"
