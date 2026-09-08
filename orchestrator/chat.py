from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from orchestrator.agent import load_agent
from orchestrator.config import Config
from orchestrator.pipeline import list_pipelines

# -- persistance de l'historique du chat -----------------------------------
#
# Le chat est le point de contact : son historique mérite de survivre au
# redémarrage du serveur (avant, il vivait en mémoire du process, deque 40,
# perdu à l'arrêt). On l'écrit en MARKDOWN dans le vault (Chat.md) : lisible
# directement dans Obsidian, cohérent avec le reste (tout le vault est en md),
# et il sert À LA FOIS de fichier lisible ET de source pour recharger. Le
# fichier garde TOUT l'historique ; l'interface n'en montre que les derniers.

CHAT_FILE = "Chat.md"
# un en-tête de message : `## toi — 2026-07-17 17:40`. La date rend une
# collision avec le corps d'un message quasi impossible (parse robuste).
_CHAT_HEADER = re.compile(
    r"^## (toi|orchestrateur) — \d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?\s*$",
    re.MULTILINE,
)


def chat_path(config: Config) -> Path:
    return config.vault_dir / CHAT_FILE


def append_chat(config: Config, who: str, text: str) -> None:
    """Ajoute un message au journal de chat (append-only, comme activity.jsonl).

    Ne fait jamais échouer l'envoi d'un message : toute erreur disque est
    avalée (le chat doit rester utilisable même si le vault est en lecture
    seule)."""
    try:
        path = chat_path(config)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        block = f"\n## {who} — {stamp}\n\n{text.rstrip()}\n"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(block)
    except OSError:
        pass


def load_chat(config: Config, limit: int = 40) -> list[dict]:
    """Relit le journal, les `limit` derniers messages (pour amorcer le deque
    au démarrage). Tolérant : un fichier absent ou illisible rend []."""
    path = chat_path(config)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return []
    heads = list(_CHAT_HEADER.finditer(text))
    msgs = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        who = "toi" if m.group(1) == "toi" else "orchestrateur"
        body = text[m.end():end].strip()
        msgs.append({"who": who, "text": body})
    return msgs[-limit:]

_JSON_INSTR = """
## Protocole de réponse (impératif)

Tu réponds UNIQUEMENT avec un objet JSON, sans texte autour :
- Pour répondre au client (question, discussion, statut) :
  {"action": "reply", "text": "ta réponse en markdown"}
- Pour lancer une mission quand le client demande de produire quelque chose :
  {"action": "mission", "mission": "reformulation claire et complète de la mission",
   "pipeline": "nom-du-pipeline-ou-null"}

Ne lance une mission que si le client demande clairement un travail à produire.
Si `pipeline` est null, il sera choisi automatiquement.
"""


def _parse(raw: str) -> dict:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict) and "action" in data:
                return data
        except json.JSONDecodeError:
            pass
    return {"action": "reply", "text": raw}


def orchestrator_reply(config: Config, message: str, history: list[str]) -> dict:
    """Le cerveau du point de contact : décide de répondre ou de lancer une
    mission (en arrière-plan). Utilisé par le chat terminal ET le dashboard.

    Retourne {"type": "reply", "text": …} ou
    {"type": "mission", "mission": …, "text": …, "log": …} ou
    {"type": "error", "text": …}."""
    # imports tardifs : crewai est lent, le serveur doit démarrer instantanément
    from orchestrator.core import launch_background
    from orchestrator.llm import build_llm, direct_call

    orch = load_agent(config, "orchestrator")
    llm = build_llm(config, orch.provider, orch.model)
    catalog = "\n".join(
        f"- `{p.name}` : {p.description}" for p in list_pipelines(config)
        if p.name != config.operator_pipeline
    )
    dashboard = ""
    dash_path = config.vault_dir / "Dashboard.md"
    if dash_path.exists():
        dashboard = dash_path.read_text(encoding="utf-8")[:3000]

    prompt = (
        f"## État de l'entreprise (Dashboard Obsidian)\n{dashboard or '(vide)'}\n\n"
        f"## Pipelines disponibles\n{catalog}\n\n"
        f"## Conversation récente\n" + "\n".join(history[-10:]) + "\n\n"
        f"## Message du client\n{message}"
    )
    raw = direct_call(llm, orch.backstory + _JSON_INSTR, prompt)
    decision = _parse(raw)

    if decision.get("action") == "mission" and decision.get("mission"):
        mission = decision["mission"]
        pipeline = decision.get("pipeline") or None
        if pipeline in ("null", "none", ""):
            pipeline = None
        try:
            log_path = launch_background(config, mission, pipeline)
        except Exception as exc:
            return {"type": "error", "text": f"Lancement en échec : {exc}"}
        return {
            "type": "mission",
            "mission": mission,
            "log": str(log_path),
            "text": (f"🚀 Mission lancée en arrière-plan : {mission}\n"
                     "Suis-la en direct dans le Bureau — je te rends le rapport "
                     "dans le vault à la fin."),
        }
    reply = decision.get("text", raw)
    if not isinstance(reply, str) or not reply.strip():
        return {"type": "error", "text": "Le fournisseur n’a pas rendu de réponse textuelle. Réessaie."}
    return {"type": "reply", "text": reply}


def chat_loop(config: Config) -> int:
    """REPL terminal : même cerveau que le chat du dashboard."""
    history: list[str] = []

    print("🎯 Orchestrateur en ligne. Décris une mission, pose une question,")
    print("   ou tape `exit` pour quitter.")
    print("   (Le chat est aussi intégré au dashboard : `serve` → http://localhost:8765)\n")

    while True:
        try:
            user = input("toi> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if user.lower() in {"exit", "quit", "q"}:
            break
        if not user:
            continue
        history.append(f"client: {user}")
        append_chat(config, "toi", user)   # même journal que le chat web (Chat.md)
        try:
            result = orchestrator_reply(config, user, history)
        except Exception as exc:
            print(f"❌ {exc}")
            history.append(f"orchestrateur: erreur : {exc}")
            continue
        print(f"\n🎯 {result['text']}\n")
        if result["type"] == "mission":
            print(f"   log : {result['log']}\n")
        history.append(f"orchestrateur: {result['text'][:300]}")
        append_chat(config, "orchestrateur", result["text"])
    return 0
