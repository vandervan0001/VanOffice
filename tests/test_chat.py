"""Persistance de l'historique du chat (Chat.md dans le vault).

L'historique du point de contact doit survivre au redémarrage du serveur —
avant, il vivait en mémoire (deque 40) et disparaissait à l'arrêt.
"""

from orchestrator.chat import append_chat, chat_path, load_chat
from orchestrator.config import Config


def _config(tmp_path) -> Config:
    return Config(root=tmp_path, paths={"vault": "vault"})


def test_append_then_load_round_trip(tmp_path):
    config = _config(tmp_path)
    append_chat(config, "toi", "Salut, fais-moi un CLI.")
    append_chat(config, "orchestrateur", "🚀 Mission lancée.")

    msgs = load_chat(config)
    assert msgs == [
        {"who": "toi", "text": "Salut, fais-moi un CLI."},
        {"who": "orchestrateur", "text": "🚀 Mission lancée."},
    ]


def test_multiline_message_is_preserved(tmp_path):
    """Une réponse du LLM tient souvent sur plusieurs lignes : le parse ne
    doit pas la couper."""
    config = _config(tmp_path)
    texte = "Voici le plan :\n- étape 1\n- étape 2\n\nJe m'y mets."
    append_chat(config, "orchestrateur", texte)

    msgs = load_chat(config)
    assert len(msgs) == 1
    assert msgs[0]["text"] == texte


def test_body_containing_hash_hash_does_not_break_parsing(tmp_path):
    """Un message qui contient une ligne « ## quelque chose » ne doit pas être
    pris pour un nouvel en-tête : l'en-tête exige `who — date`."""
    config = _config(tmp_path)
    append_chat(config, "toi", "Utilise un titre markdown ## Chapitre 1 stp")
    append_chat(config, "orchestrateur", "D'accord.")

    msgs = load_chat(config)
    assert len(msgs) == 2
    assert "## Chapitre 1" in msgs[0]["text"]


def test_load_keeps_only_the_last_limit(tmp_path):
    config = _config(tmp_path)
    for i in range(50):
        append_chat(config, "toi", f"message {i}")

    msgs = load_chat(config, limit=40)
    assert len(msgs) == 40
    assert msgs[0]["text"] == "message 10"
    assert msgs[-1]["text"] == "message 49"


def test_full_history_is_kept_on_disk_even_if_ui_shows_less(tmp_path):
    """Le fichier garde TOUT ; seule la lecture est bornée. On peut ouvrir
    Chat.md pour relire l'intégralité."""
    config = _config(tmp_path)
    for i in range(50):
        append_chat(config, "toi", f"m{i}")

    all_msgs = load_chat(config, limit=1000)
    assert len(all_msgs) == 50


def test_missing_file_returns_empty(tmp_path):
    assert load_chat(_config(tmp_path)) == []


def test_chat_md_lives_in_the_vault(tmp_path):
    config = _config(tmp_path)
    append_chat(config, "toi", "coucou")
    path = chat_path(config)
    assert path.name == "Chat.md"
    assert path.parent == config.vault_dir
    assert path.exists()
    # lisible tel quel (markdown)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("\n## toi — ") or text.startswith("## toi — ")
