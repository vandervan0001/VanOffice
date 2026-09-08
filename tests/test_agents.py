from pathlib import Path

from orchestrator.agent import list_agents, load_agent
from orchestrator.config import Config
from orchestrator.pipeline import list_pipelines

ROOT = Path(__file__).resolve().parents[1]


def config() -> Config:
    return Config(root=ROOT)


def test_all_agents_load_with_goal_and_backstory():
    agents = list_agents(config())
    assert len(agents) >= 9
    for a in agents:
        assert a.role and a.goal and a.backstory, a.ref


def test_skills_are_injected_into_backstory():
    dev = load_agent(config(), "dev/developer")
    assert "Skill : clean-code" in dev.backstory


def test_every_pipeline_agent_exists():
    refs = {a.ref for a in list_agents(config())}
    for p in list_pipelines(config()):
        for s in p.stages:
            assert s.agent in refs, f"{p.name}: agent inconnu {s.agent}"


def test_appledouble_files_are_ignored(tmp_path):
    """macOS sème des forks binaires `._x.md` sur les volumes non-HFS (exFAT,
    NTFS, SSD externes) — exactement là où vit ce dépôt. `rglob("*.md")` les
    ramasse et tout lecteur UTF-8 lève : le roster devient vide et la
    plateforme n'affiche plus un seul agent.

    Ils ne sont jamais suivis par git : le bug est invisible en CI et ne
    frappe QUE la machine du propriétaire. D'où ce test."""
    agents_dir = tmp_path / "agents" / "dev"
    agents_dir.mkdir(parents=True)
    (agents_dir / "developer.md").write_text(
        "---\nname: developer\ndepartment: dev\nrole: Dev\ngoal: Livrer\n---\nPrompt.",
        encoding="utf-8",
    )
    # le vrai contenu d'un AppleDouble : binaire, indécodable en UTF-8
    (agents_dir / "._developer.md").write_bytes(b"\x00\x05\x16\x07\x00\x02\xb0\xff")

    agents = list_agents(Config(root=tmp_path))
    assert [a.ref for a in agents] == ["dev/developer"]
