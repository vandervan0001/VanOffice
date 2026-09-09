"""L'échappement du client, testé là où il vit.

Le serveur rend du JSON brut ; c'est le client qui construit le HTML, donc
lui seul peut tenir la garantie XSS que `html.escape` tenait avant ce
chantier. Un test pytest ne peut pas l'observer : il ne voit que le JSON,
volontairement non échappé (cf. test_server.py). On délègue donc à `node`,
et on saute proprement s'il est absent — sans jamais faire croire au vert.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "design" / "orchestrator-dashboard"

needs_node = pytest.mark.skipif(
    shutil.which("node") is None,
    reason="node absent : le client n'est pas vérifié")


def _run(suite: Path):
    result = subprocess.run(
        ["node", "--test", str(suite)],
        capture_output=True, text=True, cwd=ROOT, timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@needs_node
def test_client_side_escaping():
    _run(DESIGN / "html.test.js")


@needs_node
def test_markdown_render():
    """Le rendu Markdown du chat, avec sa 2e surface XSS.

    md.js transforme le Markdown de l'orchestrateur en HTML. C'est le SEUL
    endroit, avec html.js, où du texte arbitraire devient du DOM : les tests
    prouvent que chaque balise émise est choisie ici et que tout le reste
    (texte, URLs de schéma non sûr) est neutralisé."""
    _run(DESIGN / "md.test.js")


@needs_node
def test_views_render():
    """Les 7 vues, rendues pour de vrai.

    Sans ce banc, la suite est passée à 103 verts pendant que le Bureau — la
    vue phare — levait un TypeError sur tout agent AU REPOS, soit l'état le
    plus normal qui soit. Les tests serveur ne regardent que le JSON : ils ne
    peuvent structurellement pas voir une vue morte."""
    _run(DESIGN / "views.test.js")


@needs_node
def test_router_retry_and_navigation():
    """Le routeur conserve le brouillon et ignore un rendu quitté."""
    _run(DESIGN / "app.test.js")
