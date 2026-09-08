"""Garde-fous de l'opérateur (Phase B) portés par llm.py : scrub d'env
default-deny + wrapper sandbox fail-closed. SAFETY-CRITICAL — c'est la
frontière d'écriture et la barrière anti-fuite de secrets.

`subprocess.run` est TOUJOURS mocké : on ne lance jamais `claude` ni
`sandbox-exec` pour de vrai (la mesure empirique est un autre round). On lit
« N passed », jamais le RC.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestrator.config import Config
from orchestrator.llm import SubscriptionCLI, build_llm

ROOT = Path(__file__).resolve().parents[1]


def _ok_run(captured_into):
    """Fabrique un faux subprocess.run qui capture ses arguments (dans le dict
    passé PAR RÉFÉRENCE) et rend un résultat de code retour 0."""
    def fake_run(cmd, **kwargs):
        captured_into["cmd"] = list(cmd)
        captured_into["kwargs"] = kwargs
        captured_into["env"] = kwargs.get("env", "ABSENT")
        # si un profil sandbox est en jeu, le lire TANT QU'il existe encore
        # (le nettoyage a lieu dans le finally, après ce run)
        if list(cmd) and cmd[0] == "sandbox-exec":
            captured_into["profil_path"] = cmd[2]
            captured_into["profil_contenu"] = Path(cmd[2]).read_text(encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")
    return fake_run


# ── Env scrub (default-deny) ─────────────────────────────────────────────────

def test_env_allowlist_drops_secrets_keeps_listed(monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("HOME", "/home/tai")
    cap = {}
    monkeypatch.setattr("orchestrator.llm.subprocess.run", _ok_run(cap))

    llm = SubscriptionCLI(
        model="fake", command=["claude", "{prompt}"],
        env_allowlist=["PATH", "HOME"],
    )
    assert llm.call("salut") == "ok"

    env = cap["env"]
    assert env is not None and env != "ABSENT"
    assert env.get("PATH") == "/usr/bin"
    assert env.get("HOME") == "/home/tai"
    # le secret n'atteint JAMAIS le sous-processus
    assert "AWS_SECRET_ACCESS_KEY" not in env


def test_env_allowlist_none_inherits_full_environ(monkeypatch):
    # None → env=None → héritage complet (moteur nu, non régressé)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    cap = {}
    monkeypatch.setattr("orchestrator.llm.subprocess.run", _ok_run(cap))

    llm = SubscriptionCLI(model="fake", command=["claude", "{prompt}"])
    llm.call("salut")
    assert cap["env"] is None  # env=None passé explicitement à subprocess.run


def test_env_allowlist_skips_absent_keys(monkeypatch):
    # une clé listée mais absente de l'environnement n'est pas fabriquée
    monkeypatch.delenv("PAS_DEFINIE_DU_TOUT", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")
    cap = {}
    monkeypatch.setattr("orchestrator.llm.subprocess.run", _ok_run(cap))

    llm = SubscriptionCLI(
        model="fake", command=["claude", "{prompt}"],
        env_allowlist=["PATH", "PAS_DEFINIE_DU_TOUT"],
    )
    llm.call("x")
    assert cap["env"] == {"PATH": "/usr/bin"}


# ── Sandbox wrapper (préfixe sandbox-exec) ───────────────────────────────────

def test_sandbox_prefixes_command_with_seatbelt(monkeypatch, tmp_path):
    worktree = tmp_path / "worktrees" / "repo-x"
    worktree.mkdir(parents=True)
    repo_root = tmp_path / "repo"
    home_scratch = tmp_path / "home"

    monkeypatch.setattr("orchestrator.operator_sandbox.sandbox_available", lambda: True)
    cap = {}
    monkeypatch.setattr("orchestrator.llm.subprocess.run", _ok_run(cap))

    llm = SubscriptionCLI(
        model="fake", command=["claude", "-p", "{prompt}"],
        workdir=str(worktree),
        sandbox={"repo_root": str(repo_root), "home_scratch": str(home_scratch)},
    )
    assert llm.call("salut") == "ok"

    cmd = cap["cmd"]
    # la commande COMMENCE par sandbox-exec -f <fichier>
    assert cmd[0] == "sandbox-exec"
    assert cmd[1] == "-f"
    # le `{prompt}` autonome part par STDIN (pas en positionnel — sinon `claude -p`
    # le perd), donc la commande d'origine est "claude -p" sans le prompt
    assert cmd[3:] == ["claude", "-p"]
    assert cap["kwargs"].get("input") == "salut"

    # le fichier de profil contient le subpath (résolu) du worktree
    attendu = str(Path(str(worktree)).expanduser().resolve())
    assert attendu in cap["profil_contenu"]
    assert '(deny file-write*)' in cap["profil_contenu"]

    # le fichier temporaire est nettoyé après le run
    assert not Path(cap["profil_path"]).exists()


# ── Fail-closed ──────────────────────────────────────────────────────────────

def test_sandbox_fail_closed_when_unavailable(monkeypatch, tmp_path):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr("orchestrator.operator_sandbox.sandbox_available", lambda: False)

    ran = {"run": False}

    def boom(*a, **k):
        ran["run"] = True
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr("orchestrator.llm.subprocess.run", boom)

    llm = SubscriptionCLI(
        model="fake", command=["claude", "{prompt}"], workdir=str(worktree),
        sandbox={"repo_root": str(tmp_path / "r"), "home_scratch": str(tmp_path / "h")},
    )
    with pytest.raises(RuntimeError):
        llm.call("salut")
    # JAMAIS de lancement non sandboxé
    assert ran["run"] is False


def test_sandbox_without_workdir_raises(monkeypatch, tmp_path):
    # un sandbox sans worktree n'a pas de sens → lève avant tout lancement
    monkeypatch.setattr("orchestrator.operator_sandbox.sandbox_available", lambda: True)
    ran = {"run": False}
    monkeypatch.setattr(
        "orchestrator.llm.subprocess.run",
        lambda *a, **k: ran.__setitem__("run", True),
    )
    llm = SubscriptionCLI(
        model="fake", command=["claude", "{prompt}"], workdir=None,
        sandbox={"repo_root": str(tmp_path / "r"), "home_scratch": str(tmp_path / "h")},
    )
    with pytest.raises(RuntimeError):
        llm.call("x")
    assert ran["run"] is False


# ── build_llm : câblage des deux kwargs + non-régression ─────────────────────

def test_build_llm_force_env_allowlist_overrides_spec(tmp_path):
    cfg = Config(root=ROOT, providers={
        "op": {"type": "cli", "workspace_command": ["claude", "{prompt}"],
               "env_allowlist": ["PATH"]},
    })
    # force prime sur le spec
    llm = build_llm(cfg, "op", workspace=tmp_path,
                    force_env_allowlist=["HOME", "USER"])
    assert llm.env_allowlist == ["HOME", "USER"]
    # sans force → on retombe sur l'allowlist du provider
    llm2 = build_llm(cfg, "op", workspace=tmp_path)
    assert llm2.env_allowlist == ["PATH"]


def test_build_llm_force_sandbox_passed_through(tmp_path):
    cfg = Config(root=ROOT, providers={
        "op": {"type": "cli", "workspace_command": ["claude", "{prompt}"]},
    })
    sb = {"repo_root": "/r", "home_scratch": "/h"}
    llm = build_llm(cfg, "op", workspace=tmp_path, force_sandbox=sb)
    assert llm.sandbox == sb
    # le sandbox du spec (intention seule, sans repo_root) n'est PAS lu ici
    assert build_llm(cfg, "op", workspace=tmp_path).sandbox is None


def test_build_llm_ordinary_provider_unchanged():
    # non-régression : provider ordinaire, aucun kwarg → scrub/sandbox inertes
    cfg = Config(root=ROOT, providers={
        "cli": {"type": "cli", "command": ["claude", "{prompt}"]},
    })
    llm = build_llm(cfg, "cli")
    assert llm.env_allowlist is None
    assert llm.sandbox is None


def test_all_prompts_go_to_stdin(monkeypatch):
    cap = {}
    monkeypatch.setattr("orchestrator.llm.subprocess.run", _ok_run(cap))
    SubscriptionCLI(model="m", command=["claude", "-p", "{prompt}"]).call("SALUT")
    assert cap["cmd"] == ["claude", "-p"] and cap["kwargs"]["input"] == "SALUT"
    prompt = "x" * 200_000
    SubscriptionCLI(model="m", command=["codex", "exec", "-", "{system}\n\n{prompt}"]).call(prompt)
    assert cap["cmd"] == ["codex", "exec", "-"]
    assert cap["kwargs"]["input"] == "\n\n" + prompt
