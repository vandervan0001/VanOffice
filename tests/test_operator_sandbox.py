"""Sandbox seatbelt de l'opérateur (spec §8) — fonctions PURES.

Ce module ne valide QUE la génération/l'assainissement du profil texte.
Aucun `sandbox-exec` ni `claude` n'est invoqué ici (la mesure empirique du
profil complet durci est un autre round, B-3 — cf. spec §2)."""
from pathlib import Path

import pytest

from orchestrator.operator_sandbox import (
    _safe_subpath, build_seatbelt_profile, sandbox_available)


def _dirs(tmp_path):
    worktree = tmp_path / "worktree"
    repo_root = tmp_path / "repo"
    home_scratch = tmp_path / "home-scratch"
    tmpdir = tmp_path / "tmpdir"
    for d in (worktree, repo_root, home_scratch, tmpdir):
        d.mkdir()
    return worktree, repo_root, home_scratch, tmpdir


def test_sandbox_available_returns_bool():
    # Dépend de l'hôte (macOS a sandbox-exec, pas forcément le CI Linux) :
    # on n'asserte QUE le type, jamais la valeur.
    assert isinstance(sandbox_available(), bool)


def test_profile_contains_worktree_subpath_allow(tmp_path):
    worktree, repo_root, home_scratch, tmpdir = _dirs(tmp_path)
    profil = build_seatbelt_profile(worktree, repo_root, home_scratch, tmpdir)
    worktree_resolue = str(worktree.resolve())
    assert f'(allow file-write* (subpath "{worktree_resolue}"))' in profil


def test_profile_denies_file_write_by_default(tmp_path):
    worktree, repo_root, home_scratch, tmpdir = _dirs(tmp_path)
    profil = build_seatbelt_profile(worktree, repo_root, home_scratch, tmpdir)
    assert "(deny file-write*)" in profil


def test_profile_denies_git_dir_after_allows(tmp_path):
    worktree, repo_root, home_scratch, tmpdir = _dirs(tmp_path)
    profil = build_seatbelt_profile(worktree, repo_root, home_scratch, tmpdir)
    git_dir_resolu = str(repo_root.resolve()) + "/.git"
    deny_git_ligne = f'(deny file-write* (subpath "{git_dir_resolu}"))'
    assert deny_git_ligne in profil

    lignes = profil.splitlines()
    idx_deny_git = lignes.index(deny_git_ligne)
    idx_allows = [i for i, l in enumerate(lignes) if l.startswith("(allow file-write*")]
    assert idx_allows, "le profil doit contenir au moins un allow file-write*"
    assert idx_deny_git > max(idx_allows), (
        "le deny .git doit venir APRÈS les allow : dernière règle qui matche "
        "gagne en seatbelt")


def test_profile_denies_worktree_git_pointer(tmp_path):
    # Le worktree partage le .git du clone via un pointeur `<worktree>/.git` : il
    # est sous le subpath worktree (autorisé), donc doit être nié explicitement
    # APRÈS les allow, sinon l'agent le réécrit pour planter des hooks.
    worktree, repo_root, home_scratch, tmpdir = _dirs(tmp_path)
    profil = build_seatbelt_profile(worktree, repo_root, home_scratch, tmpdir)
    wt_git = str(worktree.resolve()) + "/.git"
    deny_wt_git = f'(deny file-write* (subpath "{wt_git}"))'
    assert deny_wt_git in profil
    lignes = profil.splitlines()
    idx_deny = lignes.index(deny_wt_git)
    idx_allows = [i for i, l in enumerate(lignes) if l.startswith("(allow file-write*")]
    assert idx_deny > max(idx_allows)


def test_profile_default_tmpdir(tmp_path):
    worktree, repo_root, home_scratch, _ = _dirs(tmp_path)
    profil = build_seatbelt_profile(worktree, repo_root, home_scratch)
    assert '(subpath "/private/var/folders")' in profil


@pytest.mark.parametrize("caractere", ['"', ")", "\n"])
def test_safe_subpath_rejects_hostile_characters(tmp_path, caractere):
    hostile = str(tmp_path / f"a{caractere}b")
    with pytest.raises(ValueError):
        _safe_subpath(hostile)


@pytest.mark.parametrize("caractere", ['"', ")", "\n"])
def test_build_seatbelt_profile_rejects_hostile_worktree(tmp_path, caractere):
    _, repo_root, home_scratch, tmpdir = _dirs(tmp_path)
    hostile_worktree = str(tmp_path / f"wt{caractere}evil")
    with pytest.raises(ValueError):
        build_seatbelt_profile(hostile_worktree, repo_root, home_scratch, tmpdir)


def test_safe_subpath_resolves_to_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sub").mkdir()
    resolu = _safe_subpath("sub")
    assert Path(resolu).is_absolute()
    assert resolu == str((tmp_path / "sub").resolve())


# ── read-deny ciblé des dossiers de secrets (durcissement B-3) ──────────────

def test_profile_denies_reading_secret_dirs_but_not_all_home():
    import pathlib
    from pathlib import Path
    import tempfile
    worktree, repo_root, home_scratch, tmpdir = _dirs(pathlib.Path(tempfile.mkdtemp()))
    profil = build_seatbelt_profile(worktree, repo_root, home_scratch, tmpdir)
    home = str(Path.home().resolve())
    # les dossiers de secrets d'autres outils sont niés en LECTURE
    assert f'(deny file-read* (subpath "{home}/.aws"))' in profil
    assert f'(deny file-read* (subpath "{home}/.ssh"))' in profil
    assert f'(deny file-read* (subpath "{home}/.wrangler"))' in profil
    # mais PAS un deny-read large de $HOME (casserait claude : binaire sous ~/.local)
    assert f'(deny file-read* (subpath "{home}"))' not in profil
    # ~/.claude reste lisible (auth) : jamais nié en lecture
    assert f'(deny file-read* (subpath "{home}/.claude"))' not in profil
