"""Tests de orchestrator/operator.py — worktree jetable + gc, sur du VRAI git.

Modèle : tests/test_portfolio.py (_make_repo). Aucune dépendance core/crewai :
ce module doit rester chargeable comme portfolio.py (< 2 s)."""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from orchestrator.config import Config
from orchestrator.operator import RepoTarget, create_worktree, gc_worktrees, resolve_repo


def _config(tmp_path: Path) -> Config:
    return Config(root=tmp_path)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                    capture_output=True, text=True)


def _make_repo(tmp_path: Path, name: str = "depot") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("x", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-qm", "init")
    return repo


def _write_portfolio(tmp_path: Path, repos: list[dict]) -> None:
    if not repos:
        # "repos:" nu (sans item indenté dessous) parse en `null` en YAML,
        # pas en liste vide — écrire explicitement "repos: []".
        (tmp_path / "portfolio.yaml").write_text("repos: []\n", encoding="utf-8")
        return
    lines = ["repos:"]
    for r in repos:
        lines.append(f"  - name: {r['name']}")
        lines.append(f"    path: {r['path']}")
    (tmp_path / "portfolio.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _branch_list(repo: Path, branch: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "branch", "--list", branch],
        capture_output=True, text=True,
    ).stdout


# -- resolve_repo ---------------------------------------------------------------

def test_resolve_repo_missing_from_registry_raises(tmp_path):
    _write_portfolio(tmp_path, [])
    with pytest.raises(RuntimeError):
        resolve_repo(_config(tmp_path), "inconnu")


def test_resolve_repo_without_git_raises(tmp_path):
    ghost = tmp_path / "fantome"
    ghost.mkdir()  # dossier réel mais PAS un dépôt git (pas de .git)
    _write_portfolio(tmp_path, [{"name": "fantome", "path": str(ghost)}])
    with pytest.raises(RuntimeError):
        resolve_repo(_config(tmp_path), "fantome")
    # LECTURE SEULE : resolve_repo n'a pas "réparé" le fantôme en créant .git
    assert not (ghost / ".git").exists()


def test_resolve_repo_valid_returns_dict(tmp_path):
    repo = _make_repo(tmp_path)
    _write_portfolio(tmp_path, [{"name": "depot", "path": str(repo)}])
    result = resolve_repo(_config(tmp_path), "depot")
    assert result["name"] == "depot"
    assert result["path"] == str(repo)


# -- create_worktree --------------------------------------------------------------

def test_create_worktree_outside_repo_new_branch_from_head(tmp_path):
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)

    target = create_worktree(repo, "corrige-bug-x", config)

    assert isinstance(target, RepoTarget)
    assert target.repo_root == repo
    assert target.branch.startswith("hq/")
    assert target.branch.endswith("corrige-bug-x")
    # créé HORS du repo cible
    assert not str(target.worktree).startswith(str(repo) + "/")
    assert target.worktree != repo
    assert target.worktree.parent == config.root / "worktrees"
    assert target.worktree.exists() and target.worktree.is_dir()
    # base HEAD : le fichier du commit initial est bien présent
    assert (target.worktree / "a.txt").read_text(encoding="utf-8") == "x"
    # la branche existe bien dans le repo d'origine (partagée, pas dupliquée)
    assert target.branch in _branch_list(repo, target.branch)


def _git_config_get(repo: Path, key: str, *worktree_scope: str) -> str:
    """Lit une clé de config git (chaîne vide si absente)."""
    return subprocess.run(
        ["git", "-C", str(repo), "config", *worktree_scope, "--get", key],
        capture_output=True, text=True,
    ).stdout.strip()


def test_create_worktree_ignore_filemode_scoped_to_worktree(tmp_path):
    # exFAT (le SSD de Tai) ne stocke pas le bit exécutable → sans ce réglage,
    # git verrait tout le worktree en 755 et polluerait le diff relu par l'humain.
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)

    target = create_worktree(repo, "corrige-mode", config)

    # le worktree ignore le bit exécutable, SCOPÉ à lui (extensions.worktreeConfig)
    assert _git_config_get(target.worktree, "core.fileMode", "--worktree") == "false"
    assert _git_config_get(repo, "extensions.worktreeConfig") == "true"
    # le clone principal, lui, N'EST PAS touché : il garde son suivi des modes
    assert _git_config_get(repo, "core.fileMode", "--worktree") != "false"


def test_create_worktree_branch_collision_gets_suffix(tmp_path):
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)

    first = create_worktree(repo, "meme-slug", config)
    second = create_worktree(repo, "meme-slug", config)

    assert first.branch != second.branch
    assert second.branch.endswith("meme-slug-2")
    assert first.worktree != second.worktree
    assert first.worktree.exists()
    assert second.worktree.exists()
    assert first.branch in _branch_list(repo, first.branch)
    assert second.branch in _branch_list(repo, second.branch)


def test_no_blind_mkdir(tmp_path):
    """Aucun mkdir/os.makedirs/Path.mkdir ne doit être appelé sur le chemin
    worktree avant `git worktree add` — c'est git qui crée le dossier (et ses
    parents manquants). Un mkdir préalable ferait échouer git."""
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)

    ok = MagicMock(returncode=0, stdout="", stderr="")
    with patch("orchestrator.operator.subprocess.run", return_value=ok) as mock_run, \
         patch("pathlib.Path.mkdir") as mock_mkdir, \
         patch("os.makedirs") as mock_makedirs:
        target = create_worktree(repo, "sans-mkdir", config)

    mock_mkdir.assert_not_called()
    mock_makedirs.assert_not_called()
    assert mock_run.called
    # c'est git (worktree add) qui crée le dossier, pas nous : l'appel existe bien
    # (des `git config` de réglage peuvent suivre, cf. ignore-filemode — on le
    # cherche donc parmi tous les appels, pas en supposant qu'il est le dernier).
    add_calls = [c.args[0] for c in mock_run.call_args_list
                 if c.args and c.args[0][:4] == ["git", "-C", str(repo), "worktree"]]
    assert len(add_calls) == 1
    assert "add" in add_calls[0]
    assert str(target.worktree) in add_calls[0]


# -- gc_worktrees -----------------------------------------------------------------

def test_gc_worktrees_confirm_false_lists_without_deleting(tmp_path):
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)
    target = create_worktree(repo, "a-nettoyer", config)
    _write_portfolio(tmp_path, [{"name": "depot", "path": str(repo)}])

    report = gc_worktrees(config, confirm=False)

    assert any("depot" in line and target.branch in line for line in report)
    # confirm=False : rien n'est supprimé
    assert target.worktree.exists()
    assert target.branch in _branch_list(repo, target.branch)


def test_gc_worktrees_confirm_true_removes_clean_worktree(tmp_path):
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)
    target = create_worktree(repo, "a-supprimer", config)
    _write_portfolio(tmp_path, [{"name": "depot", "path": str(repo)}])

    report = gc_worktrees(config, confirm=True)

    assert any(target.branch in line for line in report)
    assert not target.worktree.exists()
    assert target.branch not in _branch_list(repo, target.branch)


def test_gc_worktrees_confirm_true_keeps_dirty_worktree(tmp_path):
    repo = _make_repo(tmp_path)
    config = _config(tmp_path)
    target = create_worktree(repo, "sale", config)
    (target.worktree / "nouveau.txt").write_text("modif non commitée", encoding="utf-8")
    _write_portfolio(tmp_path, [{"name": "depot", "path": str(repo)}])

    report = gc_worktrees(config, confirm=True)

    assert any("SALE" in line for line in report)
    # jamais supprimé en silence
    assert target.worktree.exists()
    assert target.branch in _branch_list(repo, target.branch)
