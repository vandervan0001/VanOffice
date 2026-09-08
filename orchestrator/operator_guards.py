"""Gardes déterministes de l'opérateur (spec §9-10) — fonctions PURES, sans I/O.

Contexte : en mode repo, les LECTURES de l'agent ne sont pas confinables (le
sandbox seatbelt ne borne que les écritures — cf. spec §2/§8). L'agent peut
donc lire un secret sur disque et le recopier dans sa sortie, ou éditer un
fichier qui s'exécutera lors d'un futur `install`/`test`/`commit`/`push` de
Tai — hors de tout sandbox. D'où deux gardes NON-LLM, dont le verdict ne
dépend jamais d'un modèle (un rapport LLM peut être piloté par une injection
— ce n'est pas un signal de sûreté, cf. spec §9) :

- `hot_files` : repère les chemins qui exécutent du code lors des gestes
  humains → à afficher en ROUGE, à côté du rapport d'auto-revue, jamais à sa
  place.
- `scan_secrets` : motifs connus + détection d'entropie sur le diff et les
  sorties d'agent → tout hit est un blocage dur, jamais un simple warning.
"""
from __future__ import annotations

import fnmatch
import math
import re
from collections import Counter
from pathlib import PurePosixPath

# --- Garde fichiers-chauds (spec §9) ---------------------------------------

# Motifs "nom nu" : comparés au *basename* du chemin (fnmatch — gère les
# glob simples comme "*.mk"). Note v1 (hors périmètre le raffinement) :
# tout package.json est signalé, pas seulement si la clé "scripts" change.
_HOT_BASENAME_PATTERNS = [
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "Makefile", "*.mk", "tox.ini", "noxfile.py", "setup.py", "binding.gyp",
    ".pre-commit-config.yaml", ".gitlab-ci.yml", "Dockerfile",
    "wrangler.toml", "vercel.json", "netlify.toml", ".envrc",
]

# Motifs "n'importe quelle profondeur" (**/x) : le chemin se termine par ce
# nom, à la racine ou sous n'importe quel dossier.
_HOT_ANYDEPTH_PATTERNS = ["conftest.py"]

# Motifs "dossier entier" (dir/**) : le chemin est CE dossier ou vit dessous.
_HOT_DIR_PATTERNS = [".husky", ".githooks", ".github/workflows", ".vscode", ".idea"]


def hot_files(paths: list[str]) -> list[str]:
    """Rend, dans l'ordre d'entrée, les chemins de `paths` qui exécutent du
    code lors des gestes humains (install/test/commit/push) — spec §9.

    Chemins comparés en POSIX (git `diff --name-only` rend déjà du '/').
    Fonction PURE : ne touche pas au disque, `paths` est une liste fournie
    par l'appelant (ex. `git diff --name-only`)."""
    hot: list[str] = []
    for raw in paths:
        p = raw.replace("\\", "/")
        if p.startswith("./"):
            p = p[2:]
        name = PurePosixPath(p).name

        if any(fnmatch.fnmatch(name, pat) for pat in _HOT_BASENAME_PATTERNS):
            hot.append(raw)
            continue
        if any(p == pat or p.endswith("/" + pat) for pat in _HOT_ANYDEPTH_PATTERNS):
            hot.append(raw)
            continue
        if any(p == d or p.startswith(d + "/") for d in _HOT_DIR_PATTERNS):
            hot.append(raw)
            continue
    return hot


# --- Scan de secrets (spec §10) --------------------------------------------

_SECRET_PATTERNS: list[tuple[str, "re.Pattern[str]"]] = [
    ("AWS Access Key ID (AKIA)", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("Clé privée (BEGIN … PRIVATE KEY)", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")),
    ("Jeton Slack (xox…)", re.compile(r"xox[baprs]-[0-9A-Za-z-]+")),
    ("Jeton GitHub (ghp_)", re.compile(r"ghp_[0-9A-Za-z]{36}")),
    ("Clé secrète Stripe live (sk_live_)", re.compile(r"sk_live_[0-9A-Za-z]+")),
    ("Clé API Google (AIza)", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("JWT", re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")),
]

# Blob base64/hex contigu ≥ 32 caractères — candidat à un test d'entropie.
_HIGH_ENTROPY_BLOB = re.compile(r"[A-Za-z0-9+/=_-]{32,}")
_ENTROPY_THRESHOLD = 4.0  # bits/caractère — cf. spec §10 ("~4.0")


def shannon_entropy(s: str) -> float:
    """Entropie de Shannon de `s`, en bits par caractère. '' → 0.0.

    Un texte répétitif ("aaaa") a une entropie proche de 0 ; un blob
    aléatoire (clé, token généré) tend vers log2(taille de l'alphabet)."""
    if not s:
        return 0.0
    n = len(s)
    counts = Counter(s)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _redact(value: str) -> str:
    """Aperçu caviardé d'un hit — NE rend JAMAIS la valeur complète en clair.

    Garde un court préfixe (utile pour recouper avec la source) et remplace
    tout le reste par une mention de longueur, jamais des caractères réels."""
    prefix = value[:4]
    return f"{prefix}…[{len(value)} caractères caviardés]"


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(s < end and start < e for s, e in spans)


def scan_secrets(text: str) -> list[dict]:
    """Scanne `text` (diff de worktree ou sortie d'agent) : motifs connus de
    secrets + blobs haute entropie — spec §10. Tout hit est un blocage dur en
    amont (write_stage/rapport/persistance Chat.md), jamais un warning.

    Rend une liste de hits `{pattern, apercu, ligne}`, `apercu` toujours
    caviardé (cf. `_redact`). [] si rien trouvé — pas de faux positif sur du
    code normal. Fonction PURE, aucune I/O."""
    hits: list[dict] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        spans: list[tuple[int, int]] = []

        for name, pattern in _SECRET_PATTERNS:
            for m in pattern.finditer(line):
                spans.append(m.span())
                hits.append({
                    "pattern": name,
                    "apercu": _redact(m.group()),
                    "ligne": lineno,
                })

        for m in _HIGH_ENTROPY_BLOB.finditer(line):
            start, end = m.span()
            if _overlaps(spans, start, end):
                continue  # déjà couvert par un motif connu (ex. segment d'un JWT)
            blob = m.group()
            if shannon_entropy(blob) > _ENTROPY_THRESHOLD:
                spans.append((start, end))
                hits.append({
                    "pattern": "blob haute entropie",
                    "apercu": _redact(blob),
                    "ligne": lineno,
                })

    return hits


_MASK = "‹SECRET-CAVIARDE›"


def redact_secrets(text: str) -> tuple[str, list[dict]]:
    """Comme `scan_secrets`, mais REND aussi le texte avec chaque secret remplacé
    par un masque. Sert à nettoyer la sortie d'un agent AVANT qu'elle n'atteigne
    le vault / le rapport / Chat.md : les lectures ne sont pas confinées, donc un
    agent peut recopier un secret lu sur disque dans sa sortie (hors du diff que
    l'humain relit — spec §10). Retourne `(texte_nettoyé, hits)`. Fonction PURE."""
    hits = scan_secrets(text)
    if not hits:
        return text, []
    rebuilt = []
    for line in text.splitlines():
        spans: list[tuple[int, int]] = []
        for _name, pattern in _SECRET_PATTERNS:
            for m in pattern.finditer(line):
                spans.append(m.span())
        for m in _HIGH_ENTROPY_BLOB.finditer(line):
            s, e = m.span()
            if not _overlaps(spans, s, e) and shannon_entropy(m.group()) > _ENTROPY_THRESHOLD:
                spans.append((s, e))
        # remplacer du DERNIER au premier pour ne pas décaler les index
        for s, e in sorted(spans, reverse=True):
            line = line[:s] + _MASK + line[e:]
        rebuilt.append(line)
    return "\n".join(rebuilt), hits
