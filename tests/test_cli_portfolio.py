"""`orchestrator portfolio` : tableau terminal de l'état des repos."""
import subprocess
from pathlib import Path

from orchestrator.cli import main


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True)


def test_portfolio_command_lists_repos(tmp_path, capsys, monkeypatch):
    repo = tmp_path / "app"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / "f").write_text("x", encoding="utf-8")
    _git(repo, "add", "f")
    _git(repo, "commit", "-qm", "init")
    (tmp_path / "portfolio.yaml").write_text(
        f"repos:\n  - name: app\n    path: {repo}\n    role: le hub\n",
        encoding="utf-8")
    monkeypatch.chdir(tmp_path)   # config root = cwd
    rc = main(["portfolio"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "app" in out
    assert "main" in out


def test_portfolio_command_empty_registry(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rc = main(["portfolio"])
    assert rc == 0
    assert "portfolio" in capsys.readouterr().out.lower()
