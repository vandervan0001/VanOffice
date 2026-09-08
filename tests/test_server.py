"""La surface web — qui n'avait AUCUN test avant ce chantier.

Le § 10 de CONTEXT.md revendiquait des propriétés de sécurité « testées » :
elles ne l'étaient qu'à la main. Ce fichier les rend exécutables, et couvre la
nouvelle surface (statiques + APIs JSON).

On ne teste pas via un vrai socket : le handler est piloté directement, avec
un faux `rfile`/`wfile`. C'est plus rapide, déterministe, et sans port à
réserver. `orchestrator.server` n'importe pas `core`, donc pas de crewai ici.
"""

from __future__ import annotations

import io
import json
import threading
from collections import deque
from types import SimpleNamespace

import pytest

from orchestrator import server as srv
from orchestrator.config import Config
from orchestrator.vault import Vault


class _FakeSocket:
    def __init__(self, payload: bytes = b""):
        self._payload = payload

    def makefile(self, mode, *args, **kwargs):
        if "r" in mode:
            return io.BytesIO(self._payload)
        return io.BytesIO()

    def sendall(self, *args, **kwargs):
        pass


class Response:
    def __init__(self, raw: bytes):
        head, _, body = raw.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        self.status = int(lines[0].split()[1]) if lines and lines[0] else 0
        self.headers = {}
        for line in lines[1:]:
            if ":" in line:
                key, _, value = line.partition(":")
                self.headers[key.strip().lower()] = value.strip()
        self.body = body

    def json(self):
        return json.loads(self.body.decode("utf-8"))

    @property
    def text(self):
        return self.body.decode("utf-8", errors="replace")


@pytest.fixture
def make_request(tmp_path):
    """Rend une fonction qui joue une requête HTTP contre le handler."""
    config = Config(root=tmp_path, tiers={"standard": {"model": "sonnet"}})
    (tmp_path / "pipelines").mkdir(exist_ok=True)
    (tmp_path / "agents" / "dev").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agents" / "dev" / "developer.md").write_text(
        "---\nname: developer\ndepartment: dev\nrole: Dev\ngoal: Livrer\n---\nP.",
        encoding="utf-8")
    (tmp_path / "agents" / "orchestrator.md").write_text(
        "---\nname: orchestrator\ndepartment: direction\nrole: Chef\n"
        "goal: Piloter\n---\nP.",
        encoding="utf-8")
    vault = Vault(config.vault_dir)
    vault.ensure_structure()

    handler_cls = type("Handler", (srv._Handler,), {
        "vault": vault, "config": config,
        "chat_history": deque(maxlen=40), "chat_lock": threading.Lock(),
    })

    def request(method: str, path: str, body: bytes | None = None,
                content_length: str | None = None,
                content_type: str = "application/json",
                headers: dict | None = None) -> Response:
        # content_type et headers sont paramétrables EXPRÈS : le harnais
        # d'origine codait application/json en dur et ne posait jamais
        # d'Origin — il était structurellement aveugle au CSRF.
        head = f"{method} {path} HTTP/1.1\r\nHost: {(headers or {}).get('Host', 'localhost:8765')}\r\n"
        for key, value in (headers or {}).items():
            if key != "Host":
                head += f"{key}: {value}\r\n"
        if body is not None:
            length = content_length if content_length is not None else str(len(body))
            head += f"Content-Length: {length}\r\n"
            if content_type:
                head += f"Content-Type: {content_type}\r\n"
        raw = head.encode("latin-1") + b"\r\n" + (body or b"")

        sock = _FakeSocket(raw)
        out = io.BytesIO()
        handler = handler_cls.__new__(handler_cls)
        handler.rfile = io.BytesIO(raw.split(b"\r\n\r\n", 1)[1] if body else b"")
        handler.wfile = out
        handler.connection = sock
        handler.client_address = ("127.0.0.1", 0)
        # le vrai handler lit le port ici pour valider l'Origin
        handler.server = SimpleNamespace(server_address=("127.0.0.1", 8765))
        handler.command = method
        handler.path = path
        handler.request_version = "HTTP/1.1"
        # send_response → log_request évalue self.requestline AVANT d'appeler
        # log_message (Python évalue les arguments d'abord), même quand
        # log_message ne fait rien
        handler.requestline = f"{method} {path} HTTP/1.1"
        handler.headers = _headers(head)
        handler.close_connection = True
        if method == "GET":
            handler.do_GET()
        elif method == "POST":
            handler.do_POST()
        elif method == "HEAD":
            handler.do_HEAD()
        return Response(out.getvalue())

    request.config = config
    request.vault = vault
    return request


def _headers(head: str):
    import email.parser
    return email.parser.Parser().parsestr(head.split("\r\n", 1)[1])


# -- path traversal sur les statiques ----------------------------------------

@pytest.mark.parametrize("path", [
    "/../../../../etc/passwd",
    "/..%2f..%2f..%2fetc/passwd",
    "/%2e%2e%2f%2e%2e%2fetc/passwd",
    "/....//....//etc/passwd",
    "/design/../../../etc/passwd",
])
def test_static_traversal_is_blocked(make_request, path):
    """Un serveur de fichiers statiques est l'endroit où vit le traversal.
    `unquote` est appliqué AVANT le routage : les variantes encodées doivent
    échouer comme les autres."""
    res = make_request("GET", path)
    assert res.status == 404
    assert b"root:" not in res.body


def test_nul_byte_gets_a_clean_400_not_a_dropped_connection(make_request):
    """`Path.resolve()` lève ValueError sur un octet NUL. L'ancien garde
    n'attrapait qu'OSError → connexion fermée sans statut + traceback."""
    res = make_request("GET", "/app%00.js")
    assert res.status == 400


def test_directory_listing_is_refused(make_request):
    res = make_request("GET", "/fonts")
    assert res.status == 404


def test_unknown_extension_is_refused(make_request):
    """Table MIME explicite : ce qui n'y est pas n'est pas servi."""
    res = make_request("GET", "/config.yaml")
    assert res.status == 404


# -- repli SPA ----------------------------------------------------------------

def test_spa_routes_serve_index(make_request):
    for route in ("/", "/projets", "/bureau", "/village", "/activite",
                  "/equipe", "/logbook", "/p/2026-07-17-x", "/log/dev"):
        res = make_request("GET", route)
        assert res.status == 200, route
        assert res.headers["content-type"].startswith("text/html"), route


def test_every_nav_route_is_served(make_request):
    """Garde-fou de couplage : chaque entrée de nav d'index.html est une vue
    du client, donc doit être une route SPA servie. Sinon, ajouter une vue
    (comme le village) sans toucher server.py rend un 404 au rechargement —
    un lien partagé vers la vue est mort, sans que rien ne le signale."""
    import re
    from orchestrator.server import ASSETS
    html = (ASSETS / "index.html").read_text(encoding="utf-8")
    routes = set(re.findall(r'data-route="([^"]+)"', html))
    assert routes, "aucune entrée de nav trouvée — le test regarde le mauvais fichier"
    for route in routes:
        res = make_request("GET", f"/{route}" if route != "chat" else "/")
        assert res.status == 200, f"la nav pointe /{route}, non servie par le serveur"


def test_spa_fallback_does_not_swallow_asset_requests(make_request):
    """Le piège : sur /p/<slug>, un `<script src="data.js">` relatif se
    résout en GET /p/data.js. Si le repli l'attrapait, index.html partirait
    en application/javascript et la page casserait sans message clair."""
    res = make_request("GET", "/p/data.js")
    assert res.status == 404
    assert b"<!doctype" not in res.body.lower()


def test_unknown_api_route_is_a_json_404_never_index(make_request):
    res = make_request("GET", "/api/inexistant")
    assert res.status == 404
    assert res.headers["content-type"].startswith("application/json")
    assert "error" in res.json()


# -- traversal sur les nouvelles routes de vault ------------------------------

@pytest.mark.parametrize("slug", [
    "../../../etc", "..%2f..%2f..%2fetc", "../../Documents",
])
def test_projet_api_traversal_is_blocked(make_request, slug):
    """Ces routes remplacent /p/ et /log/ : elles en héritent le risque.
    Sans garde, `GET /api/projet/../../..` lit n'importe quel .md du disque."""
    res = make_request("GET", f"/api/projet/{slug}")
    assert res.status == 404


@pytest.mark.parametrize("dept", ["../../../etc/passwd", "..%2f..%2fconfig"])
def test_logbook_api_traversal_is_blocked(make_request, dept):
    res = make_request("GET", f"/api/logbook/{dept}")
    assert res.status == 404


def test_logbook_symlink_out_of_the_vault_is_blocked(make_request, tmp_path):
    """La comparaison lexicale laisse passer les liens symboliques."""
    secret = tmp_path / "secret.md"
    secret.write_text("mot de passe", encoding="utf-8")
    link = make_request.vault.logbooks / "piege.md"
    link.symlink_to(secret)

    res = make_request("GET", "/api/logbook/piege")
    assert res.status == 404


# -- contrats des APIs --------------------------------------------------------

def test_roster_exposes_pin_and_locked(make_request):
    """Le pin fait ÉCHAPPER l'agent au casting (core.py:310) : sans lui,
    l'utilisateur voit un palier annoncé et un autre modèle facturé."""
    res = make_request("GET", "/api/roster")
    assert res.status == 200
    agents = {a["ref"]: a for a in res.json()["agents"]}
    assert agents["orchestrator"]["locked"] is True
    assert agents["dev/developer"]["locked"] is False
    assert "pin" in agents["dev/developer"]
    assert agents["dev/developer"]["department_slug"] == "dev"


def test_team_api_reads_the_cursors(make_request):
    """La v1 de la spec avait OUBLIÉ cette route : la vue Équipe n'avait
    aucune source pour ses trois curseurs."""
    res = make_request("GET", "/api/team")
    assert res.status == 200
    data = res.json()
    assert data["max_parallel"] == 4
    assert data["sizes"] == {"qa_panel": 3, "dev_squad": 2}
    assert data["disabled"] == []


def test_config_api_derives_departments_from_the_real_roster(make_request):
    """L'orchestrateur recrute : une table fermée de 5 clés finit par
    recevoir `finance` → undefined → écran blanc."""
    agents = make_request.config.agents_dir / "finance"
    agents.mkdir(parents=True)
    (agents / "comptable.md").write_text(
        "---\nname: comptable\ndepartment: finance\nrole: Compte\n"
        "goal: Compter\n---\nP.", encoding="utf-8")

    res = make_request("GET", "/api/config")
    depts = res.json()["departments"]
    assert depts["dev"]["hex"] == "#28d6c8"       # identité de la maquette
    assert depts["finance"]["hex"].startswith("#")  # la recrue a une couleur


def test_projets_api_on_an_empty_vault(make_request):
    """Le premier écran que voit quiconque découvre le projet."""
    res = make_request("GET", "/api/projets")
    assert res.status == 200
    assert res.json() == []


def test_projet_api_returns_the_detail(make_request):
    (make_request.config.pipelines_dir / "demo.yaml").write_text(
        "name: demo\ndescription: d\nstages:\n  - id: spec\n    agent: dev/developer\n"
        "    task: fais\n", encoding="utf-8")
    project = make_request.vault.create_project("Ma mission", "demo")
    make_request.vault.write_stage(project, 1, "spec", "dev/developer", "ok",
                                   tier="standard")

    res = make_request("GET", f"/api/projet/{project.name}")
    assert res.status == 200
    data = res.json()
    assert data["executions"] == 1
    assert data["stages"][0]["tier"] == "standard"
    assert data["progress"] == 100


def test_projet_api_404_on_unknown_slug(make_request):
    res = make_request("GET", "/api/projet/nexiste-pas")
    assert res.status == 404


def test_pipelines_api_counts_main_stages_only(make_request):
    (make_request.config.pipelines_dir / "demo.yaml").write_text(
        "name: demo\ndescription: d\nloops:\n  - review: qa\n    fix: fixes\n"
        "stages:\n"
        "  - id: qa\n    agent: dev/developer\n    task: t\n"
        "  - id: fixes\n    agent: dev/developer\n    task: t\n",
        encoding="utf-8")
    res = make_request("GET", "/api/pipelines")
    assert res.json()["pipelines"][0]["stages"] == 1  # `fixes` est conditionnelle


# -- portfolio et recherche ----------------------------------------------------

def test_api_portfolio_empty_without_registry(make_request):
    res = make_request("GET", "/api/portfolio")
    assert res.status == 200
    assert res.json() == []


def test_api_portfolio_lists_registry(make_request, tmp_path):
    # make_request.config.root est un tmp_path ; on y pose un portfolio.yaml
    (make_request.config.root / "portfolio.yaml").write_text(
        "repos:\n  - name: app\n    path: /introuvable/app\n    role: hub\n",
        encoding="utf-8")
    res = make_request("GET", "/api/portfolio")
    assert res.status == 200
    data = res.json()
    assert data[0]["name"] == "app"
    assert data[0]["exists"] is False   # chemin bidon → pas créé, lecture seule


def test_api_recherche_parses_query(make_request):
    (make_request.config.vault_dir / "n.md").write_text("trouve-moi", encoding="utf-8")
    res = make_request("GET", "/api/recherche?q=trouve")
    assert res.status == 200
    body = res.json()
    assert body["query"] == "trouve"
    assert body["hits"][0]["rel"] == "n.md"


def test_api_recherche_empty_query(make_request):
    res = make_request("GET", "/api/recherche?q=")
    assert res.status == 200
    assert res.json()["hits"] == []


def test_portfolio_is_a_spa_route(make_request):
    """/portfolio ne doit pas 404 au reload → présent dans _SPA_ROUTES."""
    from orchestrator.server import _SPA_ROUTES
    assert "/portfolio" in _SPA_ROUTES


def test_broken_agent_file_does_not_kill_the_server(make_request):
    """Un .md cassé rend un warning, pas une exception qui tue le thread.

    Le vrai cas est un frontmatter YAML INVALIDE (yaml lève ParserError) : un
    fichier sans frontmatter du tout est toléré par load_agent, qui retombe
    sur le nom de fichier."""
    (make_request.config.agents_dir / "casse.md").write_text(
        "---\n: : : [\n---\nPrompt.", encoding="utf-8")
    res = make_request("GET", "/api/roster")
    assert res.status == 200
    assert res.json()["warning"]
    assert res.json()["agents"] == []


# -- POST /api/team : la seule route d'écriture -------------------------------

def test_partial_body_does_not_disable_everyone(make_request):
    """LE piège. Le formulaire supprimé dérivait `disabled` de l'absence
    d'une case cochée. Transposé en JSON, `{"max_parallel": 8}` — le réflexe
    naturel — aurait désactivé TOUS les agents, en silence, avec un 200."""
    res = make_request("POST", "/api/team", json.dumps({"max_parallel": 8}).encode())
    assert res.status == 200
    assert res.json()["disabled"] == []
    assert res.json()["max_parallel"] == 8
    assert res.json()["sizes"]["qa_panel"] == 3  # inchangé


def test_clamps_are_applied_before_writing_the_file(make_request):
    """team.yaml est un fichier que l'utilisateur ouvre à la main : il ne
    doit pas contenir max_parallel: 9999."""
    make_request("POST", "/api/team", json.dumps({"max_parallel": 9999}).encode())
    written = (make_request.config.root / "team.yaml").read_text(encoding="utf-8")
    assert "9999" not in written
    assert make_request("GET", "/api/team").json()["max_parallel"] == 16


def test_orchestrator_can_never_be_disabled(make_request):
    res = make_request("POST", "/api/team",
                       json.dumps({"disabled": ["orchestrator",
                                                "dev/developer"]}).encode())
    assert res.status == 200
    assert res.json()["disabled"] == ["dev/developer"]


def test_unknown_agent_ref_is_rejected(make_request):
    res = make_request("POST", "/api/team",
                       json.dumps({"disabled": ["dev/fantome"]}).encode())
    assert res.status == 400
    assert "fantome" in res.json()["error"]


@pytest.mark.parametrize("body", [b"[]", b'"x"', b"3", b"null"])
def test_non_object_json_body_gets_400_not_a_dropped_connection(make_request, body):
    """json.loads("[]") réussit, puis data.get lève AttributeError et ferme
    la connexion sans réponse — pire qu'un 500 : le client ne voit rien."""
    for route in ("/api/team", "/api/chat"):
        res = make_request("POST", route, body)
        assert res.status == 400, route


def test_non_utf8_body_is_rejected_strictly(make_request):
    """Rejet strict : un body corrompu ne doit pas être « réparé » puis
    appliqué — il pourrait désactiver tous les agents."""
    res = make_request("POST", "/api/team", b"\xff\xfe\x00invalide")
    assert res.status == 400


def test_hostile_content_length_is_rejected(make_request):
    res = make_request("POST", "/api/team", b"{}", content_length="pas-un-nombre")
    assert res.status == 400


def test_sizes_are_merged_not_replaced(make_request):
    res = make_request("POST", "/api/team",
                       json.dumps({"sizes": {"qa_panel": 7}}).encode())
    assert res.json()["sizes"] == {"qa_panel": 7, "dev_squad": 2}


# -- CSRF : la plateforme n'est pas pilotable depuis un autre site ------------

def test_text_plain_body_is_refused_before_any_side_effect(make_request):
    """LE trou : `Content-Type: text/plain` fait une requête « simple » au sens
    CORS — donc SANS préflight. N'importe quel site ouvert dans le navigateur
    de Tai pouvait POSTer sur localhost et écrire team.yaml, en silence, avec
    un 200. Le bind sur 127.0.0.1 n'y change rien : le client local, c'est le
    navigateur de la victime.

    On assert sur le FICHIER, pas seulement sur le code : c'est la seule
    manière de prouver que le refus arrive avant l'effet de bord."""
    avant = (make_request.config.root / "team.yaml")
    make_request("GET", "/api/team")  # force la création du fichier par défaut
    contenu = avant.read_text(encoding="utf-8")

    res = make_request("POST", "/api/team",
                       json.dumps({"max_parallel": 1,
                                   "disabled": ["dev/developer"]}).encode(),
                       content_type="text/plain;charset=UTF-8",
                       headers={"Origin": "https://site-malveillant.example"})
    assert res.status == 415
    assert avant.read_text(encoding="utf-8") == contenu, "team.yaml a été écrit !"


def test_cross_origin_json_post_is_refused(make_request):
    res = make_request("POST", "/api/team", json.dumps({"max_parallel": 1}).encode(),
                       headers={"Origin": "https://site-malveillant.example"})
    assert res.status == 403
    assert make_request("GET", "/api/team").json()["max_parallel"] == 4


def test_sec_fetch_site_cross_site_is_refused(make_request):
    res = make_request("POST", "/api/chat", b'{"message": "coucou"}',
                       headers={"Sec-Fetch-Site": "cross-site"})
    assert res.status == 403


def test_chat_post_persists_both_sides_to_disk(make_request, monkeypatch):
    """Un POST /api/chat réussi écrit le message ET la réponse dans Chat.md,
    pour que l'historique survive au redémarrage. On court-circuite le LLM :
    le test ne doit rien coûter en crédits."""
    monkeypatch.setattr(
        srv, "orchestrator_reply",
        lambda config, message, history: {"type": "answer", "text": "Bien reçu."})
    res = make_request("POST", "/api/chat",
                       json.dumps({"message": "Bonjour"}).encode(),
                       headers={"Origin": "http://localhost:8765"})
    assert res.status == 200
    from orchestrator.chat import load_chat
    assert load_chat(make_request.config) == [
        {"who": "toi", "text": "Bonjour"},
        {"who": "orchestrateur", "text": "Bien reçu."},
    ]


def test_same_origin_post_still_works(make_request):
    """Non-régression : le vrai client envoie bien ces en-têtes."""
    res = make_request("POST", "/api/team", json.dumps({"max_parallel": 6}).encode(),
                       headers={"Origin": "http://localhost:8765",
                                "Sec-Fetch-Site": "same-origin"})
    assert res.status == 200
    assert res.json()["max_parallel"] == 6


def test_post_without_origin_still_works(make_request):
    """curl et les tests n'envoient ni Origin ni Sec-Fetch-Site : les exiger
    casserait le débogage à la main sans rien gagner (un navigateur, lui, les
    envoie toujours)."""
    res = make_request("POST", "/api/team", json.dumps({"max_parallel": 5}).encode())
    assert res.status == 200


def test_dns_rebinding_host_is_refused(make_request):
    """Un nom qui résout vers 127.0.0.1 laisserait un site tiers LIRE le vault
    malgré le bind local."""
    res = make_request("GET", "/api/roster",
                       headers={"Host": "attacker-rebind.example"})
    assert res.status == 403


def test_ipv6_loopback_host_is_accepted(make_request):
    res = make_request("GET", "/api/roster", headers={"Host": "[::1]:8765"})
    assert res.status == 200


def test_infinity_does_not_kill_the_handler(make_request):
    """`{"max_parallel": Infinity}` est du JSON valide, et int(float('inf'))
    lève OverflowError — que _clamp n'attrapait pas : connexion fermée sans
    statut."""
    res = make_request("POST", "/api/team", b'{"max_parallel": Infinity}')
    assert res.status == 200
    assert res.json()["max_parallel"] == 4  # retombe sur le défaut, sans lever


# -- le Bureau : deux exécutions du même agent --------------------------------

def test_two_concurrent_runs_of_one_agent_are_both_visible(make_request):
    """Le bug que la maquette a révélé : `activeByRef[e.agent] = e` écrasait
    les exécutions concurrentes. Une escouade dev ×2 — le cas NORMAL — ne
    montrait qu'un seul sprite. Invisible en usage : aucune exception."""
    from orchestrator import activity
    activity.emit(make_request.config, "agent_start", run_id="1-1",
                  agent="dev/developer", stage="dev", project="p", tier="standard")
    activity.emit(make_request.config, "agent_start", run_id="1-2",
                  agent="dev/developer", stage="dev", project="p", tier="standard")

    res = make_request("GET", "/api/activity")
    active = res.json()["active"]
    assert len(active) == 2
    assert {e["run_id"] for e in active} == {"1-1", "1-2"}


# -- le JSON n'échappe pas : c'est le client qui rend -------------------------

def test_api_returns_raw_text_escaping_belongs_to_the_client(make_request):
    """Contrat explicite : l'API rend le texte BRUT. L'échappement vit dans
    le client (html.js), là où le HTML est construit. Un test pytest ne peut
    pas observer le rendu du template — la v1 de la spec le prétendait."""
    (make_request.config.pipelines_dir / "demo.yaml").write_text(
        "name: demo\ndescription: d\nstages:\n  - id: spec\n    agent: dev/developer\n"
        "    task: t\n", encoding="utf-8")
    make_request.vault.create_project("<img src=x onerror=alert(1)>", "demo")

    res = make_request("GET", "/api/projets")
    assert "<img src=x onerror=alert(1)>" in res.json()[0]["mission"]
