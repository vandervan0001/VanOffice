"""Opérateur Phase B : agir sur UN vrai repo, propose-only (PROD).

Spec : docs/operator.md §4-5.
SAFETY-CRITIQUE : ce module manipule de vrais dépôts git. Règles dures :

- `resolve_repo` est LECTURE SEULE (aucun mkdir/écriture) — même contrat que
  `portfolio.py` : un repo fantôme reste fantôme.
- `create_worktree` ne fait **jamais** `worktree.mkdir()` : c'est `git worktree add`
  qui crée le dossier (y compris ses parents manquants — vérifié empiriquement).
  Un mkdir préalable ferait échouer git (le chemin existerait déjà).
- Le worktree est créé HORS du repo cible (dans `config.root/"worktrees"`), sur une
  branche jetable `hq/<date>-<slug>` depuis HEAD — le clone principal n'est jamais
  touché.

Sans dépendance `core`/crewai : reste chargeable < 2 s, comme `portfolio.py`.

`prepare_repo_mission` (Round 2b) compose les gardes d'activation
(`operator_enabled`), le fail-closed sandbox (`sandbox_available`), la
résolution du repo et la création du worktree, dans cet ordre, AVANT tout
lancement de `claude -p`.
"""
from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from orchestrator import operator_sandbox
from orchestrator.config import Config
from orchestrator.portfolio import load_portfolio
from orchestrator.vault import slugify

HQ_BRANCH_PREFIX = "hq/"
_MAX_SUFFIX_ATTEMPTS = 50


@dataclass
class RepoTarget:
    """La cible d'une mission opérateur : un repo réel + son worktree jetable.

    `home_scratch` est le HOME de repli que le profil seatbelt autorise en
    écriture (pour l'état CLI de `claude`, ex. `~/.claude`). Il est rempli par
    `prepare_repo_mission` ; `create_worktree` seul le laisse à `None`."""
    name: str
    repo_root: Path
    worktree: Path
    branch: str
    home_scratch: Path | None = None


def resolve_repo(config: Config, name: str) -> dict:
    """Résout `name` dans le portfolio (LECTURE SEULE, aucune écriture/mkdir).

    Lève `RuntimeError` si le repo est absent du registry OU si son `.git`
    n'existe pas sur disque — un repo fantôme ne doit jamais devenir une cible.
    """
    for repo in load_portfolio(config):
        if repo.get("name") == name:
            if (Path(repo["path"]) / ".git").exists():
                return repo
            break
    raise RuntimeError(f"repo {name} introuvable ou pas un dépôt git")


def operator_env_allowlist(config: Config) -> list[str] | None:
    """L'allowlist d'env (default-deny) portée par le provider opérateur.

    Sert au « scrub GLOBAL » (spec §7) : core.py/casting.py la passent en
    `force_env_allowlist` à leurs sous-appels moteur (choix de pipeline,
    casting, rapport final) pour qu'AUCUN subprocess d'une mission repo
    n'hérite des secrets d'environnement — pas seulement l'étape d'édition.

    `None` si le provider n'existe pas ou ne porte pas d'`env_allowlist`."""
    return config.providers.get(config.operator_provider, {}).get("env_allowlist")


def prepare_repo_mission(config: Config, name: str, mission: str) -> RepoTarget:
    """Préflight complet d'une mission opérateur, dans l'ordre des gardes.

    1. `operator_enabled` faux → refus clair (le mode opérateur n'est activé
       que par un bloc `operator:` dans config.yaml).
    2. **Fail-closed sandbox** : `sandbox-exec` absent → refus. On n'agit
       JAMAIS sur un vrai repo sans la frontière d'écriture prouvée (spec §8).
    3. `resolve_repo` (lève si le repo est fantôme / pas un dépôt git).
    4. `create_worktree` (branche jetable `hq/<date>-<slug>` depuis HEAD).
    5. `home_scratch = ~/.claude` — config PROUVÉE fonctionnelle (T4bis).

    ⚠️ B-3 (connu, hors périmètre ici) : `home_scratch = ~/.claude` rend
    `~/.claude` inscriptible sous le profil seatbelt → l'agent pourrait y
    écrire un hook/MCP persistant (ré-escalade hors worktree). Le durcissement
    (`~/.claude` en lecture seule + HOME jetable, sous-chemin minimal mesuré)
    est un item Round 3. Ne PAS présumer ce durcissement acquis."""
    if not config.operator_enabled:
        raise RuntimeError(
            "mode opérateur désactivé : ajoute un bloc `operator:` dans "
            "config.yaml pour agir sur un vrai repo (--repo)"
        )
    if not operator_sandbox.sandbox_available():
        raise RuntimeError(
            "sandbox-exec requis mais absent — impossible d'agir sur un vrai "
            "repo sans confinement d'écriture (fail-closed, spec §8)"
        )
    # Le verrou moteur force operator_provider ; on refuse ici tout provider
    # operator qui embarquerait un shell (Bash) — propose-only l'exige, et une
    # config mal réglée ne doit pas rouvrir Bash sous couvert du mode repo.
    op_spec = config.providers.get(config.operator_provider, {})
    op_cmd = list(op_spec.get("workspace_command", [])) + list(op_spec.get("command", []))
    if any("Bash" in str(arg) for arg in op_cmd):
        raise RuntimeError(
            f"operator_provider '{config.operator_provider}' embarque Bash — "
            "refus : le mode propose-only exige un provider sans shell"
        )
    repo = resolve_repo(config, name)
    target = create_worktree(Path(repo["path"]), mission, config)
    # HOME scratch JETABLE (pas ~/.claude) : les écritures d'état éventuelles de
    # claude vont dans un dossier temporaire, jamais dans ~/.claude → le trou de
    # persistance (hook/MCP dans ~/.claude/settings.json) est fermé. B-3 a mesuré
    # que claude tourne avec ~/.claude en lecture seule.
    home_scratch = Path(tempfile.mkdtemp(prefix="hq-home-"))
    return replace(target, home_scratch=home_scratch)


def _branch_exists(repo_root: Path, branch: str) -> bool:
    """`branch` existe-t-elle déjà dans `repo_root` ? LECTURE SEULE."""
    out = subprocess.run(
        ["git", "-C", str(repo_root), "branch", "--list", branch],
        capture_output=True, text=True,
    )
    return out.returncode == 0 and bool(out.stdout.strip())


def create_worktree(repo_root: Path, slug: str, config: Config) -> RepoTarget:
    """Crée un worktree jetable pour `repo_root`, HORS du repo cible.

    Branche `hq/<YYYY-MM-DD>-<slug>` depuis HEAD ; worktree à
    `config.root/"worktrees"/<repo_root.name>-<stamp>-<slug>`. En cas de
    collision de branche, suffixe `-2`, `-3`, ... jusqu'à trouver un nom libre
    (vérifié via `git branch --list`, jamais en parsant un message d'erreur —
    ce dernier est localisé selon la langue du système, cf. KB NFC/NFD : ne
    jamais faire reposer une détection sur du texte humain).

    Aucun `mkdir`/`os.makedirs`/`Path.mkdir` n'est appelé sur le chemin worktree :
    c'est `git worktree add` qui crée le dossier ET ses parents manquants.
    """
    slug = slugify(slug)
    now = datetime.now()
    date_str = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y%m%d-%H%M%S")

    candidate = slug
    branch = f"{HQ_BRANCH_PREFIX}{date_str}-{candidate}"
    attempt = 1
    while _branch_exists(repo_root, branch):
        attempt += 1
        if attempt > _MAX_SUFFIX_ATTEMPTS:
            raise RuntimeError(
                f"impossible de trouver une branche libre pour hq/{date_str}-{slug} "
                f"(après {_MAX_SUFFIX_ATTEMPTS} tentatives)"
            )
        candidate = f"{slug}-{attempt}"
        branch = f"{HQ_BRANCH_PREFIX}{date_str}-{candidate}"

    worktree = config.root / "worktrees" / f"{repo_root.name}-{stamp}-{candidate}"

    result = subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "add", "-b", branch, str(worktree), "HEAD"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git worktree add a échoué pour {branch} : {result.stderr.strip()}"
        )
    _ignore_filemode_on_worktree(repo_root, worktree)
    return RepoTarget(name=repo_root.name, repo_root=repo_root, worktree=worktree, branch=branch)


def _ignore_filemode_on_worktree(repo_root: Path, worktree: Path) -> None:
    """Fait ignorer le bit exécutable DANS ce worktree seulement.

    Le SSD externe de Tai est en **exFAT** : ce système de fichiers ne stocke pas
    le bit exécutable, donc git voit tous les fichiers du worktree en 755 et
    pollue le diff que l'humain relit de « old mode 100644 / new mode 100755 »
    (bruit sur des fichiers que l'agent n'a parfois même pas édités). `core.fileMode
    false` le neutralise. On le **scope au worktree** (`extensions.worktreeConfig`)
    pour ne PAS toucher la config du clone principal, qui garde son suivi des modes.
    Best-effort : c'est cosmétique — un échec ne bloque pas la mission."""
    for cmd in (
        ["git", "-C", str(repo_root), "config", "extensions.worktreeConfig", "true"],
        ["git", "-C", str(worktree), "config", "--worktree", "core.fileMode", "false"],
    ):
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass  # cosmétique : au pire, le diff garde le bruit de mode exFAT


def _parse_worktree_list(repo_root: Path) -> list[dict]:
    """Parse `git worktree list --porcelain` en liste de {path, branch}.

    LECTURE SEULE. `branch` est absent des entrées "detached" (pas notre cas
    pour des worktrees hq/*, mais on reste défensif)."""
    out = subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        return []
    entries: list[dict] = []
    current: dict = {}
    for line in out.stdout.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
            current = {}
            continue
        if line.startswith("worktree "):
            current["path"] = line[len("worktree "):]
        elif line.startswith("branch "):
            ref = line[len("branch "):]
            current["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    if current:
        entries.append(current)
    return entries


def _list_hq_branches(repo_root: Path) -> list[str]:
    """Toutes les branches locales `hq/*` de `repo_root`. LECTURE SEULE."""
    out = subprocess.run(
        ["git", "-C", str(repo_root), "branch", "--list", f"{HQ_BRANCH_PREFIX}*",
         "--format=%(refname:short)"],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def _is_dirty(worktree_path: str) -> bool:
    """Le worktree a-t-il des modifications non commitées ?

    Si le dossier a déjà disparu (supprimé à la main), rien à perdre → pas
    "sale". Si `git status` échoue pour une autre raison, on reste PRUDENT :
    traité comme sale (jamais de suppression silencieuse par excès de
    confiance)."""
    path = Path(worktree_path)
    if not path.exists():
        return False
    out = subprocess.run(
        ["git", "-C", worktree_path, "status", "--porcelain"],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        return True
    return bool(out.stdout.strip())


def gc_worktrees(config: Config, confirm: bool = False) -> list[str]:
    """Nettoie les worktrees/branches `hq/*` de tous les repos du portfolio.

    `confirm=False` (défaut) : ne supprime rien, renvoie la liste de ce qui
    SERAIT supprimé (une entrée par worktree/branche `hq/*`, `[SALE — ignoré]`
    pour celles qu'un worktree dirty protège).
    `confirm=True` : supprime réellement (`git worktree remove` + `git branch
    -D` + `git worktree prune`) — mais **jamais** un worktree dirty en silence :
    il reste listé, jamais supprimé.
    """
    report: list[str] = []
    for repo in load_portfolio(config):
        repo_root = Path(repo["path"])
        if not (repo_root / ".git").exists():
            continue
        name = repo.get("name", repo_root.name)

        worktrees = [e for e in _parse_worktree_list(repo_root)
                     if e.get("branch", "").startswith(HQ_BRANCH_PREFIX)]
        handled_branches: set[str] = set()

        for wt in worktrees:
            branch = wt.get("branch", "?")
            handled_branches.add(branch)
            label = f"{name}:{branch} ({wt['path']})"
            if _is_dirty(wt["path"]):
                report.append(f"{label} [SALE — ignoré]")
                continue
            report.append(label)
            if confirm:
                subprocess.run(
                    ["git", "-C", str(repo_root), "worktree", "remove", wt["path"]],
                    capture_output=True, text=True,
                )
                subprocess.run(
                    ["git", "-C", str(repo_root), "branch", "-D", branch],
                    capture_output=True, text=True,
                )

        for branch in _list_hq_branches(repo_root):
            if branch in handled_branches:
                continue
            report.append(f"{name}:{branch} (branche orpheline, sans worktree)")
            if confirm:
                subprocess.run(
                    ["git", "-C", str(repo_root), "branch", "-D", branch],
                    capture_output=True, text=True,
                )

        if confirm:
            subprocess.run(
                ["git", "-C", str(repo_root), "worktree", "prune"],
                capture_output=True, text=True,
            )
    return report
