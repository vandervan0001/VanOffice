"""Portfolio : registry de repos externes + état git LECTURE SEULE.

Le poste de commandement doit voir l'état des 14 repos sans jamais écrire.
Tout est config-gated : sans portfolio.yaml, load_portfolio() renvoie [].
"""
import subprocess
from pathlib import Path

from orchestrator.config import Config
from orchestrator.portfolio import (
    load_portfolio, portfolio_path, repo_state, portfolio_state)


def _config(tmp_path) -> Config:
    return Config(root=tmp_path)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


def _make_repo(tmp_path, name="depot") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("x", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-qm", "init")
    return repo


def test_load_portfolio_missing_file_returns_empty(tmp_path):
    assert load_portfolio(_config(tmp_path)) == []


def test_load_portfolio_reads_repos(tmp_path):
    (tmp_path / "portfolio.yaml").write_text(
        "repos:\n"
        "  - name: app\n    path: /x/app\n    role: le hub\n",
        encoding="utf-8")
    repos = load_portfolio(_config(tmp_path))
    assert len(repos) == 1
    assert repos[0]["name"] == "app"


def test_load_portfolio_skips_entries_without_path(tmp_path):
    (tmp_path / "portfolio.yaml").write_text(
        "repos:\n  - name: sans-chemin\n  - name: ok\n    path: /x/ok\n",
        encoding="utf-8")
    repos = load_portfolio(_config(tmp_path))
    assert [r["name"] for r in repos] == ["ok"]


def test_load_portfolio_broken_yaml_returns_empty(tmp_path):
    (tmp_path / "portfolio.yaml").write_text("repos: [unterminated", encoding="utf-8")
    assert load_portfolio(_config(tmp_path)) == []


def test_load_portfolio_null_repos_key_returns_empty(tmp_path):
    """Une clé `repos:` nue (YAML la parse en None, pas []) ne doit pas lever :
    load_portfolio traite None comme []. Sans ça, `data.get("repos", [])` rend
    None (la clé existe) et l'itération suivante lève TypeError."""
    (tmp_path / "portfolio.yaml").write_text("repos:\n", encoding="utf-8")
    assert load_portfolio(_config(tmp_path)) == []


def test_repo_state_clean_repo(tmp_path):
    repo = _make_repo(tmp_path)
    st = repo_state({"name": "depot", "path": str(repo), "role": "test"})
    assert st["exists"] is True
    assert st["branch"] == "main"
    assert st["dirty"] is False
    assert st["ahead"] == 0 and st["behind"] == 0
    assert st["last_commit"].endswith("init")
    assert st["role"] == "test"


def test_repo_state_dirty(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "a.txt").write_text("modifié", encoding="utf-8")
    assert repo_state({"name": "d", "path": str(repo)})["dirty"] is True


def test_repo_state_missing_path_is_not_created(tmp_path):
    """Un chemin absent NE DOIT PAS être créé (pas de repo fantôme)."""
    ghost = tmp_path / "fantome"
    st = repo_state({"name": "fantome", "path": str(ghost)})
    assert st["exists"] is False
    assert not ghost.exists()   # LECTURE SEULE : rien créé


def test_repo_state_deploy_unknown_by_default(tmp_path):
    repo = _make_repo(tmp_path)
    # deploy_decoupled absent → "inconnu", jamais "déployé"
    assert repo_state({"name": "d", "path": str(repo)})["deploy"] == "inconnu"


def test_portfolio_state_empty_without_registry(tmp_path):
    assert portfolio_state(_config(tmp_path)) == []


def _make_upstream(tmp_path, name="depot") -> tuple[Path, Path]:
    """Dépôt bare (= remote) + un clone local avec upstream configuré et un
    premier commit poussé. Nécessaire pour tester ahead/behind : sans upstream,
    `@{u}` échoue et ahead/behind restent trivialement à 0."""
    bare = tmp_path / f"{name}.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    repo = tmp_path / name
    _git(tmp_path, "clone", "-q", str(bare), str(repo))
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("x", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-qm", "init")
    _git(repo, "push", "-q", "-u", "origin", "main")
    return bare, repo


def test_repo_state_ahead_not_behind(tmp_path):
    """Un commit local non poussé doit compter en ahead, pas en behind.
    Seul test qui exerce vraiment le parsing de
    `git rev-list --left-right --count @{u}...HEAD` (les autres tests n'ont
    pas d'upstream, donc @{u} échoue et ahead/behind valent 0/0 par défaut :
    une inversion left/right passerait inaperçue sans ce test)."""
    _, repo = _make_upstream(tmp_path, "ahead")
    (repo / "b.txt").write_text("y", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(repo, "commit", "-qm", "local non poussé")
    st = repo_state({"name": "d", "path": str(repo)})
    assert st["ahead"] == 1
    assert st["behind"] == 0


def test_repo_state_behind_not_ahead(tmp_path):
    """Un commit distant récupéré par `fetch` (sans fusion) doit compter en
    behind, pas en ahead — vérifie le côté opposé du split left/right."""
    bare, repo = _make_upstream(tmp_path, "behind")
    clone2 = tmp_path / "behind-clone2"
    _git(tmp_path, "clone", "-q", str(bare), str(clone2))
    _git(clone2, "config", "user.email", "t2@t.t")
    _git(clone2, "config", "user.name", "t2")
    (clone2 / "c.txt").write_text("z", encoding="utf-8")
    _git(clone2, "add", "c.txt")
    _git(clone2, "commit", "-qm", "commit distant")
    _git(clone2, "push", "-q")
    _git(repo, "fetch", "-q")   # récupère le commit distant SANS fusionner
    st = repo_state({"name": "d", "path": str(repo)})
    assert st["behind"] == 1
    assert st["ahead"] == 0


def test_repo_state_deploy_decoupled_false(tmp_path):
    repo = _make_repo(tmp_path)
    # deploy_decoupled explicitement False → couplé, push = déploiement
    st = repo_state({"name": "d", "path": str(repo), "deploy_decoupled": False})
    assert st["deploy"] == "auto (push=deploy)"
