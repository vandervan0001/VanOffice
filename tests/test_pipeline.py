from pathlib import Path

import pytest

from orchestrator.config import Config
from orchestrator.pipeline import (
    Loop, evaluate_gate, list_pipelines, load_pipeline, render_task,
)

ROOT = Path(__file__).resolve().parents[1]


def config() -> Config:
    return Config(root=ROOT)


def test_all_shipped_pipelines_are_valid():
    pipelines = list_pipelines(config())
    assert {p.name for p in pipelines} >= {"product-full", "quick-task", "research"}


def test_product_full_has_loop_and_parallel_group():
    p = load_pipeline(config(), "product-full")
    assert p.loops and p.loops[0].review == "qa" and p.loops[0].fix == "fixes"
    groups = [s.id for s in p.stages if s.group == "post-dev"]
    assert groups == ["docs", "marketing"]
    assert p.uses_workspace


def test_context_must_reference_earlier_stage(tmp_path):
    cfg = Config(root=tmp_path, paths={"pipelines": "pipelines"})
    (tmp_path / "pipelines").mkdir()
    (tmp_path / "pipelines" / "bad.yaml").write_text(
        "stages:\n"
        "  - {id: a, agent: x, task: t, context: [b]}\n"
        "  - {id: b, agent: x, task: t}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="context inconnu"):
        load_pipeline(cfg, "bad")


def test_parallel_group_cannot_self_reference(tmp_path):
    cfg = Config(root=tmp_path, paths={"pipelines": "pipelines"})
    (tmp_path / "pipelines").mkdir()
    (tmp_path / "pipelines" / "bad.yaml").write_text(
        "stages:\n"
        "  - {id: a, agent: x, task: t, group: g}\n"
        "  - {id: b, agent: x, task: t, group: g, context: [a]}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="groupe parallèle"):
        load_pipeline(cfg, "bad")


def test_empty_panel_and_squad_dicts_are_still_validated(tmp_path):
    # panel: {} signifie « panel avec les défauts », pas « pas de panel »
    cfg = Config(root=tmp_path, paths={"pipelines": "pipelines"})
    (tmp_path / "pipelines").mkdir()
    (tmp_path / "pipelines" / "bad.yaml").write_text(
        "stages: [{id: a, agent: x, task: t, panel: {}, squad: {}}]",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exclusifs"):
        load_pipeline(cfg, "bad")
    (tmp_path / "pipelines" / "bad.yaml").write_text(
        "stages: [{id: a, agent: x, task: t, group: g, panel: {}}]",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="groupe parallèle"):
        load_pipeline(cfg, "bad")


def test_gate_verdicts():
    loop = Loop(review="qa", fix="fix")
    assert evaluate_gate("Verdict : GO", loop)
    assert not evaluate_gate("verdict : go avec réserves", loop)
    assert not evaluate_gate("Verdict : NO-GO, bloqueurs…", loop)
    assert not evaluate_gate("aucun verdict rendu", loop)  # prudent → boucle


def test_render_task_is_tolerant():
    assert render_task("{mission} et {inconnu}", {"mission": "X"}) == "X et {inconnu}"
