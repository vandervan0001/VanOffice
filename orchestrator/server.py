"""La plateforme localhost : statiques du design v2 + APIs JSON.

Le serveur ne rend plus une ligne de HTML : il sert `design/orchestrator-
dashboard/` et expose le vault en JSON. Tout le rendu — donc tout
l'échappement — vit dans le client (voir `design/orchestrator-dashboard/
html.js`, où l'échappement est le défaut et non une discipline).

Deux règles qui ont coûté cher à établir :

1. **Toute lecture du vault passe par un garde de conteneur.** Les routes
   `/api/projet/<slug>` et `/api/logbook/<dept>` prennent un segment fourni
   par le client : sans `_is_contained`, `..%2f..%2f` lit n'importe quel .md
   du disque via un port HTTP.
2. **Le garde attrape `ValueError` autant qu'`OSError`.** `Path.resolve()`
   lève `ValueError` sur un octet NUL ; ne rattraper qu'`OSError` fermait la
   connexion sans statut, avec un traceback en console.
"""

from __future__ import annotations

import json
import hashlib
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from orchestrator.activity import current_activity
from orchestrator.agent import list_agents
from orchestrator.chat import append_chat, load_chat, orchestrator_reply
from orchestrator.config import Config, select_provider
from orchestrator.deliverables import inventory, archive
from orchestrator.derive import (
    departments_palette,
    list_projects,
    main_stage_ids,
    parse_logbook,
    project_detail,
)
from orchestrator.doctor import search_vault_hits, provider_status
from orchestrator.pipeline import list_pipelines
from orchestrator.portfolio import portfolio_state
from orchestrator.team import TeamSettings, load_team, save_team
from orchestrator.vault import Vault, slugify

ASSETS = Path(__file__).resolve().parent.parent / "design" / "orchestrator-dashboard"

_MAX_BODY = 1_000_000

# Table MIME explicite : la devinette de `mimetypes` dépend de la config
# système, et un .js servi en text/plain casse la page sans un mot.
_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

# Les routes rendues par le client (History API). Tout le reste sans
# extension est une 404 : le repli SPA ne doit pas devenir un fourre-tout.
# Les routes rendues par le client (History API). Doit rester synchronisée
# avec le routeur d'app.js : une route cliente absente d'ici renvoie 404 au
# rechargement (un lien partagé vers cette vue est mort).
_SPA_ROUTES = {"/", "/projets", "/bureau", "/village", "/activite", "/equipe",
               "/logbook", "/chat", "/portfolio"}
_SPA_PREFIXES = ("/p/", "/log/")


def _is_contained(path: Path, root: Path) -> bool:
    """Vrai si `path` reste sous `root` une fois les `..` et liens résolus.

    La comparaison lexicale laisse passer `..` et les liens symboliques.
    `ValueError` est attrapé au même titre qu'`OSError` : `resolve()` la lève
    sur un octet NUL.
    """
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def _clamp(value, default: int, lo: int, hi: int) -> int:
    # OverflowError : `{"max_parallel": Infinity}` est du JSON valide, et
    # int(float('inf')) lève — sans ce rattrapage, la connexion se fermait
    # sans réponse. NaN passe par ValueError.
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def _hostname(header: str) -> str:
    """Le hostname d'un en-tête Host, port et crochets IPv6 retirés."""
    host = (header or "").strip()
    if host.startswith("["):                      # [::1]:8765
        return host.partition("]")[0].lstrip("[")
    return host.rpartition(":")[0] if ":" in host else host


class _Handler(BaseHTTPRequestHandler):
    config: Config  # injectés par serve()
    vault: Vault
    chat_history: deque
    chat_lock: threading.Lock

    server_version = "VanOffice"
    settings_lock = threading.Lock()

    def log_message(self, *args):  # pas de bruit console
        pass

    # -- envoi -----------------------------------------------------------------

    def _send_bytes(self, content: bytes, mime: str, status: int = 200, download: str | None = None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        # le vault change sous le client : rien n'est mis en cache
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _send_json(self, data, status: int = 200):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(payload, _MIME[".json"], status)

    def _error(self, status: int, message: str):
        self._send_json({"error": message}, status)

    # -- routage ---------------------------------------------------------------

    def _path(self) -> str | None:
        """Le chemin décodé, ou None s'il est hostile (octet NUL)."""
        raw = self.path.split("?")[0].split("#")[0]
        try:
            path = unquote(raw, errors="strict")
        except UnicodeDecodeError:
            return None
        if "\x00" in path:
            return None
        return path

    # -- gardes d'origine ------------------------------------------------------

    def _local_port(self) -> str:
        try:
            return str(self.server.server_address[1])
        except (AttributeError, IndexError, TypeError):
            return ""

    def _bad_host(self) -> bool:
        """Contre le rebinding DNS : un nom qui résout vers 127.0.0.1 laisse un
        site tiers LIRE le vault, malgré le bind local. On n'accepte que les
        noms de bouclage."""
        return _hostname(self.headers.get("Host", "")) not in _LOCAL_HOSTS

    def _cross_origin(self) -> bool:
        """Vrai si la requête vient d'un autre site.

        `Origin` et `Sec-Fetch-Site` ne sont testés QUE s'ils sont présents :
        curl et les tests n'en envoient pas, et les exiger casserait le
        débogage à la main sans rien gagner — un navigateur, lui, envoie
        toujours Sec-Fetch-Site.
        """
        origin = self.headers.get("Origin")
        if origin:
            port = self._local_port()
            allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if origin not in allowed:
                return True
        site = self.headers.get("Sec-Fetch-Site")
        return bool(site) and site != "same-origin"

    def do_GET(self):  # noqa: N802
        if self._bad_host():
            return self._error(403, "Host non local.")
        path = self._path()
        if path is None:
            return self._error(400, "Requête invalide.")
        if path.startswith("/api/"):
            return self._api_get(path)
        return self._static(path)

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def _api_get(self, path: str):
        route = path.rstrip("/") or path
        if route == "/api/health":
            return self._send_json({"app": "VanOffice", "workspace": hashlib.sha256(str(self.config.root.resolve()).encode()).hexdigest()[:16]})
        if route == "/api/activity":
            return self._send_json(current_activity(self.config))
        if route == "/api/roster":
            return self._send_json(self._roster())
        if route == "/api/team":
            return self._send_json(self._team())
        if route == "/api/config":
            return self._send_json(self._app_config())
        if route == "/api/settings":
            return self._send_json({"provider": self.config.default_provider, "providers": provider_status(self.config)})
        if route.startswith("/api/export/"):
            return self._export(route[len("/api/export/"):])
        if route == "/api/pipelines":
            return self._send_json(self._pipelines())
        if route == "/api/projets":
            return self._send_json(
                list_projects(self.config, self.vault, current_activity(self.config)))
        if route == "/api/chat":
            with self.chat_lock:
                return self._send_json({"messages": list(self.chat_history)})
        if route.startswith("/api/projet/"):
            return self._projet(route[len("/api/projet/"):])
        if route.startswith("/api/logbook/"):
            return self._logbook(route[len("/api/logbook/"):])
        if route == "/api/portfolio":
            return self._send_json(portfolio_state(self.config))
        if route == "/api/recherche":
            from urllib.parse import urlparse, parse_qs
            query = parse_qs(urlparse(self.path).query).get("q", [""])[0]
            hits = search_vault_hits(self.config, query) if query else []
            return self._send_json({"query": query, "hits": hits})
        self._error(404, "Route inconnue.")

    def do_POST(self):  # noqa: N802
        """Les écritures. Les gardes passent AVANT toute lecture du body.

        Sans elles, n'importe quel site ouvert dans le navigateur de Tai
        pilotait la plateforme : `fetch('http://localhost:8765/api/chat',
        {method:'POST', mode:'no-cors', headers:{'Content-Type':'text/plain'},
        body:'{"message":"…"}'})`. Un `Content-Type: text/plain` fait une
        requête « simple » au sens CORS : **aucun préflight**, le POST part, la
        réponse est opaque — mais l'effet de bord a eu lieu. Ça écrivait
        `team.yaml` et ça atteignait le cerveau de l'orchestrateur, qui détache
        des process d'agents (chat.py → launch_background). Le bind sur
        127.0.0.1 n'est pas une défense : le client local, c'est le navigateur
        de la victime.

        Exiger `application/json` suffit à retirer ces POST du régime des
        requêtes simples (donc à forcer un préflight, que l'absence totale
        d'en-têtes CORS fait échouer) ; Origin et Sec-Fetch-Site sont la
        ceinture par-dessus les bretelles.
        """
        if self._bad_host():
            return self._error(403, "Host non local.")
        if self.headers.get_content_type() != "application/json":
            return self._error(415, "Content-Type application/json requis.")
        if self._cross_origin():
            return self._error(403, "Origine tierce refusée.")
        path = self._path()
        if path is None:
            return self._error(400, "Requête invalide.")
        route = path.rstrip("/") or path
        if route == "/api/chat":
            return self._chat_post()
        if route == "/api/team":
            return self._team_post()
        if route == "/api/settings":
            return self._settings_post()
        if route == "/api/missions":
            return self._mission_post()
        self._error(404, "Route inconnue.")

    # -- statiques -------------------------------------------------------------

    def _static(self, path: str):
        """Sert le design v2, avec repli SPA sur les routes du client.

        Le repli est réservé aux routes DÉCLARÉES : s'il attrapait toute route
        sans extension, un `<script src>` relatif résolu en `/p/data.js`
        recevrait index.html — servi en `application/javascript`, la page
        casse sans message clair.
        """
        # une extension ⇒ c'est un asset, jamais une route du client. Sans ce
        # test, `/p/<slug>` + un `<script src="data.js">` relatif donnerait
        # GET /p/data.js → index.html servi en application/javascript.
        # (les slugs n'ont jamais de point : slugify écrase tout non-alphanum)
        is_asset = bool(PurePosixPath(path).suffix)
        if not is_asset and (path in _SPA_ROUTES or path.startswith(_SPA_PREFIXES)):
            return self._file(ASSETS / "index.html")
        target = ASSETS / path.lstrip("/")
        if not _is_contained(target, ASSETS):
            return self._error(404, "Introuvable.")
        if target.is_dir():  # jamais de listing de répertoire
            return self._error(404, "Introuvable.")
        return self._file(target)

    def _file(self, target: Path):
        mime = _MIME.get(target.suffix.lower())
        if mime is None or not _is_contained(target, ASSETS):
            return self._error(404, "Introuvable.")
        try:
            content = target.read_bytes()
        except (OSError, ValueError):
            return self._error(404, "Introuvable.")
        self._send_bytes(content, mime)

    # -- APIs ------------------------------------------------------------------

    def _safe_agents(self):
        """list_agents sans faire tomber le serveur sur un .md malformé."""
        try:
            return list_agents(self.config), ""
        except Exception as exc:
            return [], f"agents illisibles ({exc}) — corrige le fichier et recharge"

    def _roster(self) -> dict:
        agents, warning = self._safe_agents()
        team = load_team(self.config.root)
        return {
            "warning": warning,
            "agents": [
                {
                    "ref": a.ref,
                    "name": a.name,
                    "department": a.department,
                    # les logbooks sont nommés slugify(department) (vault.py:114) :
                    # l'URL doit utiliser le slug, pas le libellé
                    "department_slug": slugify(a.department),
                    "role": a.role,
                    "disabled": team.is_disabled(a.ref),
                    # le pin fait ÉCHAPPER l'agent au casting et aux paliers
                    # (core.py:310-312) : c'est l'info la plus contre-intuitive
                    # du moteur, elle doit se voir
                    "pin": " · ".join(x for x in (a.provider, a.model) if x) or None,
                    "locked": a.ref == "orchestrator",  # le point de contact reste
                }
                for a in sorted(agents, key=lambda x: (x.department, x.name))
            ],
        }

    def _team(self) -> dict:
        team = load_team(self.config.root)
        return {
            "max_parallel": team.max_parallel,
            "sizes": {"qa_panel": team.size("qa_panel"),
                      "dev_squad": team.size("dev_squad")},
            "disabled": sorted(team.disabled),
        }

    def _app_config(self) -> dict:
        agents, _ = self._safe_agents()
        depts = {a.department for a in agents}
        return {
            "tiers": self.config.tiers,
            "default_tier": self.config.default_tier,
            # dérivés du roster RÉEL : l'orchestrateur recrute, l'ensemble des
            # départements est ouvert et aucune table fermée ne tient
            "departments": departments_palette(depts),
        }

    def _pipelines(self) -> dict:
        try:
            pipelines = list_pipelines(self.config)
        except Exception as exc:
            return {"warning": f"pipelines illisibles ({exc})", "pipelines": []}
        out = []
        for p in pipelines:
            if p.name == self.config.operator_pipeline:
                continue
            try:
                count = len(main_stage_ids(self.config, p.name))
            except Exception:
                count = len(p.stages)
            out.append({"id": p.name, "description": p.description,
                        "stages": count, "workspace": p.uses_workspace})
        return {"warning": "", "pipelines": out}

    def _projet(self, slug: str):
        target = self.vault.projects / slug
        if not slug or not _is_contained(target, self.vault.projects):
            return self._error(404, "Projet introuvable.")
        if not target.is_dir():
            return self._error(404, "Projet introuvable.")
        detail = project_detail(self.config, self.vault, target,
                                current_activity(self.config))
        detail["notes"] = self._notes(target)
        detail["files"] = inventory(self.config.root / "output" / target.name)
        detail["download_url"] = f"/api/export/{target.name}"
        self._send_json(detail)

    def _export(self, slug: str):
        project = self.vault.projects / slug
        if not slug or "/" in slug or not _is_contained(project, self.vault.projects) or not project.is_dir():
            return self._error(404, "Projet introuvable.")
        try:
            content = archive(project, self.config.root / "output" / slug)
        except (OSError, ValueError) as exc:
            return self._error(400, str(exc))
        self._send_bytes(content, "application/zip", download=f"{slugify(slug)}.zip")

    def _notes(self, project_dir: Path) -> list[dict]:
        """Le contenu des notes, pour la vue Détail projet."""
        notes = []
        try:
            files = sorted(project_dir.glob("*.md"))
        except OSError:
            return []
        for f in files:
            if f.is_symlink() or not _is_contained(f, project_dir):
                continue
            try:
                notes.append({"name": f.stem,
                              "text": f.read_text(encoding="utf-8")})
            except (OSError, ValueError):
                continue
        return notes

    def _logbook(self, dept: str):
        target = self.vault.logbooks / f"{dept}.md"
        if not dept or not _is_contained(target, self.vault.logbooks):
            return self._error(404, "Logbook introuvable.")
        self._send_json({"department": dept, "entries": parse_logbook(target)})

    # -- écriture --------------------------------------------------------------

    def _read_json(self):
        """Le body JSON, ou (None, réponse d'erreur déjà envoyée).

        Rejet STRICT : un body corrompu doit être refusé, pas « réparé » puis
        appliqué — il pourrait p. ex. désactiver tous les agents.
        """
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= _MAX_BODY:
                return None
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, OSError, UnicodeDecodeError):
            return None
        # json.loads("[]") réussit, puis data.get lève AttributeError et ferme
        # la connexion sans réponse : on refuse tout ce qui n'est pas un objet
        return data if isinstance(data, dict) else None

    def _chat_post(self):
        """Le chat de la plateforme : même cerveau que le chat terminal.
        L'appel LLM peut durer — ThreadingHTTPServer garde le reste de la
        plateforme réactif pendant ce temps."""
        data = self._read_json()
        if data is None:
            return self._error(400, "Requête invalide.")
        if not isinstance(data.get("message"), str):
            return self._error(400, "Le message doit être du texte.")
        message = data["message"].strip()
        if not message or len(message) > 20_000:
            return self._error(400, "Le message doit contenir entre 1 et 20 000 caractères.")

        with self.chat_lock:
            self.chat_history.append({"who": "toi", "text": message})
            history = [f"{m['who']}: {m['text'][:300]}" for m in self.chat_history]
        append_chat(self.config, "toi", message)   # persiste dans le vault (Chat.md)
        try:
            result = orchestrator_reply(self.config, message, history)
        except Exception as exc:
            result = {"type": "error", "text": f"Orchestrateur indisponible : {exc}"}
        reply = result.get("text", "")
        with self.chat_lock:
            self.chat_history.append(
                {"who": "orchestrateur", "text": reply,
                 "kind": result.get("type", "reply"),
                 "mission": result.get("mission", "")})
        append_chat(self.config, "orchestrateur", reply)
        self._send_json(result)

    def _settings_post(self):
        data = self._read_json()
        if data is None or not isinstance(data.get("provider"), str):
            return self._error(400, "Choisis un fournisseur.")
        try:
            with self.settings_lock:
                type(self).config = select_provider(self.config, data["provider"])
        except (OSError, ValueError) as exc:
            return self._error(400, str(exc))
        self._send_json({"provider": self.config.default_provider, "providers": provider_status(self.config)})

    def _mission_post(self):
        data = self._read_json()
        if data is None:
            return self._error(400, "Requête invalide.")
        mission = data.get("mission")
        pipeline = data.get("pipeline", "quick-task")
        if not isinstance(mission, str) or not 1 <= len(mission.strip()) <= 20_000:
            return self._error(400, "Décris une mission de 1 à 20 000 caractères.")
        try:
            from orchestrator.core import launch_background
            log = launch_background(self.config, mission.strip(), pipeline)
        except Exception as exc:
            return self._error(400, f"Lancement impossible : {exc}")
        reply = f"Mission lancée : {mission.strip()}\n\nLe suivi et les fichiers seront disponibles dans Projets."
        append_chat(self.config, "toi", mission.strip())
        append_chat(self.config, "orchestrateur", reply)
        with self.chat_lock:
            self.chat_history.append({"who": "toi", "text": mission.strip()})
            self.chat_history.append({"who": "orchestrateur", "text": reply})
        self._send_json({"type": "mission", "text": reply, "log": log.name}, 202)

    def _team_post(self):
        """Les curseurs. SÉMANTIQUE DE FUSION : une clé absente est INCHANGÉE.

        Le formulaire supprimé dérivait `disabled` de l'absence d'une case
        cochée. Transposé tel quel en JSON, un body partiel — le réflexe
        naturel pour ne bouger qu'un curseur — aurait désactivé TOUS les
        agents, silencieusement, avec un 200.
        """
        data = self._read_json()
        if data is None:
            return self._error(400, "Requête invalide.")

        current = load_team(self.config.root)
        max_parallel = current.max_parallel
        if "max_parallel" in data:
            max_parallel = _clamp(data["max_parallel"], current.max_parallel, 1, 16)

        sizes = dict(current.sizes)
        incoming = data.get("sizes")
        if isinstance(incoming, dict):
            for key in ("qa_panel", "dev_squad"):
                if key in incoming:
                    sizes[key] = _clamp(incoming[key], current.size(key), 1, 8)

        disabled = set(current.disabled)
        if "disabled" in data:
            wanted = data["disabled"]
            if not isinstance(wanted, list):
                return self._error(400, "`disabled` doit être une liste de refs.")
            agents, warning = self._safe_agents()
            if warning:
                return self._error(500, warning)
            known = {a.ref for a in agents}
            unknown = [r for r in map(str, wanted) if r not in known]
            if unknown:
                return self._error(
                    400, f"agent(s) inconnu(s) : {', '.join(sorted(unknown))}")
            # le point de contact ne se débranche pas
            disabled = {r for r in map(str, wanted) if r != "orchestrator"}

        # clamps AVANT écriture : team.yaml est un fichier que l'utilisateur
        # ouvre à la main, il ne doit pas contenir max_parallel: 9999
        save_team(self.config.root, TeamSettings(
            max_parallel=max_parallel,
            sizes={k: _clamp(v, 1, 1, 8) for k, v in sizes.items()},
            disabled=disabled,
        ))
        self._send_json(self._team())


def serve(config: Config, port: int = 8765) -> int:
    """La plateforme localhost : design v2 servi en statique + APIs JSON."""
    if not (ASSETS / "index.html").is_file():
        print(f"❌ Plateforme introuvable : {ASSETS}/index.html")
        return 1
    vault = Vault(config.vault_dir)
    vault.ensure_structure()
    handler = type("Handler", (_Handler,), {
        "vault": vault, "config": config,
        # l'historique du chat SURVIT au redémarrage : on amorce le deque
        # depuis Chat.md (les 40 derniers messages) au lieu de repartir vide
        "chat_history": deque(load_chat(config, 40), maxlen=40),
        "chat_lock": threading.Lock(),
    })
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"🌐 Plateforme : http://localhost:{port}  (Ctrl+C pour arrêter)")
    print("   Parle à l'orchestrateur, regarde le Bureau, règle les curseurs.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt de la plateforme.")
    return 0
