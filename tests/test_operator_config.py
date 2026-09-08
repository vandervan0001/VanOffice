from pathlib import Path

from orchestrator.config import Config, load_config
from orchestrator.pipeline import load_pipeline

ROOT = Path(__file__).resolve().parents[1]


# ── config.py : bloc `operator:` (spec §6) ──────────────────────────────────

def test_operator_defaults_when_block_absent():
    # Rétro-compatibilité ABSOLUE : sans bloc `operator:`, la config nue se
    # comporte comme aujourd'hui — aucune branche opérateur n'est prise.
    cfg = Config(root=ROOT)
    assert cfg.operator == {}
    assert cfg.operator_enabled is False
    assert cfg.operator_provider == "claude-code-propose"
    assert cfg.operator_pipeline == "repo-edit"


def test_operator_values_read_when_block_present():
    cfg = Config(root=ROOT, operator={"provider": "autre-provider", "pipeline": "autre-pipeline"})
    assert cfg.operator_enabled is True
    assert cfg.operator_provider == "autre-provider"
    assert cfg.operator_pipeline == "autre-pipeline"


def test_load_config_parses_operator_block(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "operator:\n  provider: claude-code-propose\n  pipeline: repo-edit\n",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    assert cfg.operator_enabled is True
    assert cfg.operator_provider == "claude-code-propose"
    assert cfg.operator_pipeline == "repo-edit"


def test_load_config_without_operator_block_stays_disabled(tmp_path):
    (tmp_path / "config.yaml").write_text("default_provider: claude-code\n", encoding="utf-8")
    cfg = load_config(tmp_path)
    assert cfg.operator == {}
    assert cfg.operator_enabled is False


def test_load_config_tolerates_malformed_operator_block(tmp_path):
    # `operator:` non-dict (ex. chaîne) ne doit jamais faire planter le
    # chargement — repli sur le comportement désactivé.
    (tmp_path / "config.yaml").write_text("operator: pas-un-dict\n", encoding="utf-8")
    cfg = load_config(tmp_path)
    assert cfg.operator == {}
    assert cfg.operator_enabled is False


# ── pipelines/repo-edit.yaml : se charge et valide (spec §11) ──────────────

def test_repo_edit_pipeline_loads_and_validates():
    cfg = Config(root=ROOT)
    pipeline = load_pipeline(cfg, "repo-edit")
    assert [s.id for s in pipeline.stages] == ["analyse", "edition", "revue"]
    assert pipeline.uses_workspace
    assert all(s.workspace for s in pipeline.stages)


def test_repo_edit_pipeline_context_chains_forward():
    cfg = Config(root=ROOT)
    pipeline = load_pipeline(cfg, "repo-edit")
    by_id = {s.id: s for s in pipeline.stages}
    assert by_id["analyse"].context == []
    assert by_id["edition"].context == ["analyse"]
    assert by_id["revue"].context == ["edition"]


def test_repo_edit_pipeline_agents_exist_in_agents_dir():
    cfg = Config(root=ROOT)
    pipeline = load_pipeline(cfg, "repo-edit")
    for stage in pipeline.stages:
        agent_path = cfg.agents_dir / f"{stage.agent}.md"
        assert agent_path.exists(), f"agent '{stage.agent}' introuvable ({agent_path})"


def test_repo_edit_pipeline_has_no_bash_stage():
    # Aucune étape ne doit référencer Bash — l'edit-only repose entièrement
    # sur le verrou provider (claude-code-propose), pas sur la tâche.
    cfg = Config(root=ROOT)
    pipeline = load_pipeline(cfg, "repo-edit")
    for stage in pipeline.stages:
        assert "Bash" not in stage.task or "NI shell" in stage.task


# ── config.yaml réel : provider claude-code-propose (spec §8) ──────────────

def test_real_config_yaml_parses():
    cfg = load_config(ROOT)
    # Opérateur ACTIVÉ (B-3 GO + e2e validé) : `--repo` agit sur un vrai repo en
    # propose-only (sandbox fail-closed, sans Bash, humain dans la boucle).
    assert cfg.operator_enabled is True
    assert cfg.operator_provider == "claude-code-propose"
    assert cfg.operator_pipeline == "repo-edit"


def test_real_config_has_claude_code_propose_provider_without_bash():
    cfg = load_config(ROOT)
    spec = cfg.providers.get("claude-code-propose")
    assert spec is not None, "provider 'claude-code-propose' absent de config.yaml"
    assert spec.get("type") == "cli"
    command = spec.get("workspace_command", [])
    assert command, "workspace_command manquant"
    # `--allowedTools` ne doit JAMAIS contenir Bash pour ce provider (verrou
    # moteur §3.1 : Bash ne doit pas pouvoir rentrer par ce provider).
    allowed_tools_idx = command.index("--allowedTools") + 1
    allowed_tools = command[allowed_tools_idx]
    assert "Bash" not in allowed_tools.split(",")
    assert "--allowedTools" in command


def test_real_config_claude_code_propose_has_env_allowlist_and_sandbox():
    cfg = load_config(ROOT)
    spec = cfg.providers["claude-code-propose"]
    allowlist = spec.get("env_allowlist")
    assert allowlist, "env_allowlist manquant sur claude-code-propose"
    assert "PATH" in allowlist and "HOME" in allowlist
    # default-deny : pas de secrets/tokens d'environnement dans l'allowlist
    for forbidden in ("ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "GH_TOKEN"):
        assert forbidden not in allowlist
    assert spec.get("sandbox", {}).get("enabled") is True


def test_real_config_claude_code_provider_keeps_bash_intact():
    # Le provider `claude-code` existant (non-opérateur) doit rester intact —
    # garder Bash — pour ne rien casser du moteur nu.
    cfg = load_config(ROOT)
    spec = cfg.providers["claude-code"]
    command = spec.get("workspace_command", [])
    allowed_tools_idx = command.index("--allowedTools") + 1
    assert "Bash" in command[allowed_tools_idx].split(",")
