"""Contrats de livraison : vrai moteur, vrais fichiers, CLI local sans réseau."""
import io
import json
import os
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from orchestrator.config import Config, load_config, select_provider
from orchestrator.deliverables import archive, inventory
from orchestrator.pipeline import Loop, evaluate_gate, render_task
from orchestrator.vault import Vault
from test_server import make_request


@pytest.fixture
def studio(tmp_path):
    script = tmp_path / "provider.py"
    script.write_text('''import sys
from pathlib import Path
text = sys.stdin.read()
assert text, "le fournisseur doit recevoir le prompt"
mode = sys.argv[1]
if "TEST_ORCH" in text:
    if "Casting de mission" in text:
        print('{"recruits": [], "assignments": {}, "tiers": {}}')
    elif mode == "report-fail":
        sys.stderr.write("rapport indisponible")
        sys.exit(1)
    else:
        print("# Rapport final\\nLes fichiers et la QA ont été vérifiés.")
elif "TEST_QA" in text:
    good = mode != "no-go" and (mode != "fix" or Path("fixed.txt").exists())
    print("Final Answer: Verdict : " + ("GO" if good else "NO-GO"))
elif "TEST_FIX" in text:
    Path("fixed.txt").write_text("Correction appliquée")
    print("Final Answer: Correctif appliqué.")
else:
    if mode != "no-files":
        Path("generated.py").write_text("def add(a, b): return a + b\\n")
    print("Final Answer: Implémentation produite et testée.")
''', encoding="utf-8")
    for name in ("orchestrator", "dev", "qa", "fix"):
        path = tmp_path / "agents" / f"{name}.md"
        path.parent.mkdir(exist_ok=True)
        marker = "ORCH" if name == "orchestrator" else name.upper()
        path.write_text(f"---\nrole: {name}\ngoal: Livrer\ndepartment: dev\n---\nTEST_{marker}\n", encoding="utf-8")
    pipeline = {
        "name": "test", "stages": [
            {"id": "implementation", "agent": "dev", "task": "{mission}", "workspace": True},
            {"id": "qa", "agent": "qa", "task": "Vérifie les fichiers et rends GO ou NO-GO.", "workspace": True, "context": ["implementation"]},
            {"id": "fix", "agent": "fix", "task": "Corrige le défaut.", "workspace": True, "context": ["qa"]},
        ], "loops": [{"review": "qa", "fix": "fix", "max_rounds": 1}],
    }
    (tmp_path / "pipelines").mkdir()
    (tmp_path / "pipelines" / "test.yaml").write_text(yaml.safe_dump(pipeline))
    def configure(mode):
        command = [sys.executable, str(script), mode, "{system}\n\n{prompt}"]
        config = Config(root=tmp_path, default_provider="fake", default_pipeline="test", stage_retries=0,
            providers={"fake": {"type": "cli", "command": command, "workspace_command": command}})
        return config
    return configure


@pytest.mark.parametrize("mode", ["pass", "fix"])
def test_real_engine_creates_files_passes_qa_and_exports(studio, mode):
    from orchestrator.core import Orchestrator
    config = studio(mode)
    result = Orchestrator(config, echo=lambda _: None).run_mission("Un additionneur", "test")
    assert Vault(config.vault_dir).read_meta(result.project_dir)["status"] == "terminé"
    assert "Rapport final" in result.report
    with zipfile.ZipFile(io.BytesIO(archive(result.project_dir, result.workspace_dir))) as bundle:
        code = bundle.read("source/generated.py").decode()
        namespace = {}
        exec(code, namespace)
        assert namespace["add"](2, 3) == 5
        assert "notes/99-Rapport-Final.md" in bundle.namelist()
    if mode == "fix":
        assert (result.workspace_dir / "fixed.txt").exists()
        assert len(list(result.project_dir.glob("*qa*"))) == 2


@pytest.mark.parametrize("mode,expected", [
    ("no-go", "QA non validée"), ("no-files", "Aucun fichier livrable"),
    ("report-fail", "rapport indisponible"),
])
def test_failed_delivery_never_becomes_complete(studio, mode, expected):
    from orchestrator.core import Orchestrator
    config = studio(mode)
    with pytest.raises(RuntimeError, match=expected):
        Orchestrator(config, echo=lambda _: None).run_mission("Un additionneur", "test")
    projects = list(Vault(config.vault_dir).projects.iterdir())
    assert len(projects) == 1
    project = projects[0]
    assert Vault(config.vault_dir).read_meta(project)["status"] == "échec"
    assert expected in (project / "98-Erreur.md").read_text()
    assert not (project / "99-Rapport-Final.md").exists()
    assert list(project.glob("*implementation*")), "l'exécution doit avoir eu lieu"


def test_empty_cli_and_api_without_file_tools_fail(tmp_path):
    from orchestrator.llm import SubscriptionCLI, build_llm, LLMBuildError
    with pytest.raises(LLMBuildError, match="vide"):
        SubscriptionCLI(model="empty", command=[sys.executable, "-c", "print('')"]).call("Une mission")
    config = Config(root=tmp_path, default_provider="api", providers={"api": {"type": "api", "model": "openai/test"}})
    with pytest.raises(LLMBuildError, match="ne crée pas de fichiers"):
        build_llm(config, workspace=tmp_path)


def test_exports_have_files_but_no_links_or_credentials(make_request, tmp_path):
    request = make_request
    project = request.vault.create_project("Export", "test")
    workspace = request.config.root / "output" / project.name
    workspace.mkdir(parents=True)
    (workspace / "index.html").write_text("<h1>Livrable témoin</h1>")
    (workspace / ".env").write_text("PRIVATE=secret")
    (workspace / "private.key").write_text("secret")
    secret = tmp_path / "private.md"
    secret.write_text("confidentiel")
    (workspace / "link.md").symlink_to(secret)
    (project / "link.md").symlink_to(secret)
    files = inventory(workspace)
    assert files == [{"path": "index.html", "bytes": len((workspace / "index.html").read_bytes())}]
    response = request("GET", f"/api/export/{project.name}")
    assert response.status == 200
    with zipfile.ZipFile(io.BytesIO(response.body)) as bundle:
        assert bundle.read("source/index.html") == (workspace / "index.html").read_bytes()
        assert "notes/00-Mission.md" in bundle.namelist()
        assert not any("link" in n or "private" in n or ".env" in n for n in bundle.namelist())
    assert request("GET", "/api/export/..%2f..%2f").status == 404


def test_provider_change_persists_and_removes_old_tiers(tmp_path):
    data = {"default_provider": "claude", "default_tier": "max", "tiers": {"max": {"provider": "claude"}},
            "providers": {"claude": {"type": "cli", "command": ["claude"]}, "codex": {"type": "cli", "command": ["codex"]}}}
    path = tmp_path / "config.yaml"
    original = yaml.safe_dump(data)
    path.write_text(original)
    select_provider(load_config(tmp_path), "codex")
    current = load_config(tmp_path)
    assert current.default_provider == "codex" and current.tiers == {} and current.default_tier == ""
    assert path.read_text() == original


def test_concurrent_projects_keep_every_mission(tmp_path):
    vault = Vault(tmp_path)
    vault.ensure_structure()
    with ThreadPoolExecutor(max_workers=8) as pool:
        projects = list(pool.map(lambda _: vault.create_project("Même mission", "test"), range(12)))
    assert len(set(projects)) == 12
    assert all(vault.read_meta(p)["mission"] == "Même mission" for p in projects)


@pytest.mark.parametrize("verdict", ["Django", "NO GO", "NO–GO", "NO-GO", "GO avec réserves", "Pas de verdict"])
def test_gate_rejects_ambiguous_or_negative_verdicts(verdict):
    assert evaluate_gate("Verdict : GO", Loop("qa", "fix"))
    assert not evaluate_gate(verdict, Loop("qa", "fix"))


def test_json_and_css_in_prompts_are_preserved():
    template = '{mission} : {"config": {"x": 1}} .box { color: red; }'
    assert render_task(template, {"mission": "Crée"}) == 'Crée : {"config": {"x": 1}} .box { color: red; }'


def test_interrupted_process_is_not_reported_as_working(make_request, monkeypatch):
    from orchestrator import activity
    from orchestrator.derive import project_detail
    project = make_request.vault.create_project("Mission interrompue", "test")
    activity.emit(make_request.config, "agent_start", run_id="a", project=project.name)
    monkeypatch.setattr("orchestrator.activity.process_alive", lambda pid: False)
    monkeypatch.setattr("orchestrator.derive.process_alive", lambda pid: False)
    assert activity.current_activity(make_request.config)["active"] == []
    assert project_detail(make_request.config, make_request.vault, project, {})["status"] == "interrompu"


@pytest.mark.parametrize("length", ["-1", "1000001"])
def test_oversized_or_negative_request_is_rejected(make_request, length):
    assert make_request("POST", "/api/missions", b"{}", content_length=length).status == 400
