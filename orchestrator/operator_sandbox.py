"""Sandbox OS fail-closed pour l'opérateur (spec §8).

Fonctions PURES : ce module ne lance ni `claude` ni `sandbox-exec` — il
génère et valide le PROFIL seatbelt texte. La mesure empirique (claude
tourne-t-il vraiment sous ce profil, quel sous-chemin `~/.claude` lui faut-
il ?) est un autre round (B-3, go/no-go — voir la spec §2 et §8).

Mesuré (B-3, 2026-07-18) : un `sandbox-exec` avec `(deny file-write*)` par
défaut est une vraie frontière d'écriture ET claude tourne dessous —
**y compris avec `~/.claude` en LECTURE SEULE** (pas dans les write-allow →
le trou de persistance `~/.claude/settings.json` est fermé) **et un read-deny
CIBLÉ des dossiers de secrets** (`EPERM`, claude fonctionne). Le read-deny
LARGE de `$HOME` casse claude (son binaire vit sous `$HOME/.local`) → on nie
ciblé, jamais tout. La denylist reste de la défense en profondeur (KB : jamais
complète) : le scan de secrets sur la sortie et le refus propre de claude
passent devant.
"""
from __future__ import annotations

import shutil
from pathlib import Path

# Caractères qui casseraient ou injecteraient dans la S-expression seatbelt :
# guillemet (ferme la chaîne trop tôt), retour à la ligne (nouvelle règle),
# parenthèses (ferment/ouvrent une forme). Les repos Prysmial sont propres ;
# un chemin hostile ne doit pas pouvoir sortir du profil (assainir AVANT
# insertion, jamais après).
_CARACTERES_INTERDITS = ('"', "\n", "(", ")")

# Dossiers de secrets d'AUTRES outils (pas ceux de claude, qui a besoin de lire
# ~/.claude pour s'authentifier) : niés en LECTURE au niveau OS. Défense en
# PROFONDEUR — pas le contrôle principal (une denylist ne prouve jamais sa
# complétude, KB) : le scan de secrets sur la sortie et le refus propre de claude
# restent devant. Mesuré en B-3 : un read-deny ciblé donne EPERM et claude tourne
# quand même (contrairement à un deny-read large de $HOME, qui casse claude — son
# binaire vit sous $HOME/.local).
_DOSSIERS_SECRETS = (
    ".aws", ".ssh", ".config/gh", ".wrangler", ".npmrc", ".netrc",
    ".docker", ".config/gcloud", ".kube", ".gnupg",
)


def sandbox_available() -> bool:
    """True si `sandbox-exec` est présent sur l'hôte.

    Ne mesure que la présence du binaire — pas sa compatibilité avec le
    profil complet durci (à mesurer en B-3, cf. spec §2)."""
    return shutil.which("sandbox-exec") is not None


def _safe_subpath(p: str | Path) -> str:
    """Chemin absolu résolu, sûr à insérer tel quel dans une S-expression
    seatbelt (`(subpath "...")`).

    Lève `ValueError` si le chemin (une fois résolu) contient un caractère
    qui casserait ou injecterait dans la S-expression : `"`, retour à la
    ligne, `(` ou `)`. Fail-closed : un chemin refusé ne doit JAMAIS aboutir
    à un profil silencieusement tronqué ou à un fallback non sandboxé."""
    resolu = str(Path(p).expanduser().resolve())
    for caractere in _CARACTERES_INTERDITS:
        if caractere in resolu:
            raise ValueError(
                f"chemin non sûr pour un profil seatbelt (contient {caractere!r}) : {resolu!r}")
    return resolu


def build_seatbelt_profile(
    worktree: str | Path,
    repo_root: str | Path,
    home_scratch: str | Path,
    tmpdir: str | Path = "/private/var/folders",
) -> str:
    """Profil seatbelt fail-closed : `(deny file-write*)` par défaut, puis
    des `allow` ciblés sur le worktree, le tmpdir système et le HOME
    scratch — et enfin un `deny` explicite sur `<repo_root>/.git`.

    Le `deny .git` est délibérément la DERNIÈRE règle de la liste : en
    seatbelt, la dernière règle qui matche gagne, donc il reste prioritaire
    même si un `allow` plus large (ex. un worktree ou un HOME scratch mal
    borné) couvrait par accident `.git`. Le worktree partage l'object store
    du clone principal ; un hook écrit là s'exécuterait au commit/push de
    Tai, invisible au diff (spec §8).

    Tous les chemins passent par `_safe_subpath` : un chemin hostile lève
    `ValueError` plutôt que de s'insérer tel quel dans la S-expression."""
    worktree_s = _safe_subpath(worktree)
    tmpdir_s = _safe_subpath(tmpdir)
    home_scratch_s = _safe_subpath(home_scratch)
    repo_root_s = _safe_subpath(repo_root)
    git_dir_s = f"{repo_root_s}/.git"

    lignes = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f'(allow file-write* (subpath "{worktree_s}"))',
        f'(allow file-write* (subpath "{tmpdir_s}"))',
        f'(allow file-write* (subpath "{home_scratch_s}"))',
        f'(deny file-write* (subpath "{git_dir_s}"))',
        # Le worktree partage le .git du clone via un POINTEUR `<worktree>/.git`
        # (fichier « gitdir: … »). Il est sous le subpath worktree (donc autorisé
        # par l'allow ci-dessus) : le nier explicitement, en DERNIER, sinon l'agent
        # le réécrit pour rediriger le gitdir et planter des hooks (invisible au
        # diff, exécuté au commit/push de l'humain — red-team Round 2).
        f'(deny file-write* (subpath "{worktree_s}/.git"))',
    ]
    # LECTURE : `(allow default)` autorise tout ; on nie CIBLÉMENT les dossiers de
    # secrets d'autres outils (B-3 : EPERM et claude tourne). ~/.claude reste
    # lisible (auth de claude) mais N'EST PAS inscriptible (pas dans les write-allow
    # ci-dessus → le trou de persistance ~/.claude/settings.json est fermé).
    home = _safe_subpath(Path.home())
    for rel in _DOSSIERS_SECRETS:
        lignes.append(f'(deny file-read* (subpath "{home}/{rel}"))')
    return "\n".join(lignes) + "\n"
