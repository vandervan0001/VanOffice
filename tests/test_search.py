"""search_vault_hits : fonction pure de recherche (sert la CLI ET /api/recherche)."""
from orchestrator.config import Config
from orchestrator.doctor import search_vault_hits


def _config(tmp_path) -> Config:
    (tmp_path / "vault").mkdir()
    return Config(root=tmp_path)


def test_hits_returns_matches(tmp_path):
    cfg = _config(tmp_path)
    (cfg.vault_dir / "note.md").write_text("ligne un\nmot-cible ici\nfin", encoding="utf-8")
    hits = search_vault_hits(cfg, "cible")
    assert hits == [{"rel": "note.md", "lineno": 2, "line": "mot-cible ici"}]


def test_hits_case_insensitive(tmp_path):
    cfg = _config(tmp_path)
    (cfg.vault_dir / "n.md").write_text("PRYSMIAL", encoding="utf-8")
    assert len(search_vault_hits(cfg, "prysmial")) == 1


def test_hits_respects_limit(tmp_path):
    cfg = _config(tmp_path)
    (cfg.vault_dir / "n.md").write_text("\n".join(["x"] * 50), encoding="utf-8")
    assert len(search_vault_hits(cfg, "x", limit=10)) == 10


def test_hits_unbounded_when_limit_none(tmp_path):
    """La CLI (limit=None) doit renvoyer TOUS les hits, même au-delà de la
    borne par défaut de 200 utilisée par la route web."""
    cfg = _config(tmp_path)
    (cfg.vault_dir / "n.md").write_text("\n".join(["cible"] * 250), encoding="utf-8")
    hits = search_vault_hits(cfg, "cible", limit=None)
    assert len(hits) == 250


def test_hits_empty_when_no_vault(tmp_path):
    assert search_vault_hits(Config(root=tmp_path), "x") == []


def test_hits_skip_appledouble(tmp_path):
    """Les ._* de l'exFAT ne doivent pas être lus (data_files les filtre)."""
    cfg = _config(tmp_path)
    (cfg.vault_dir / "._parasite.md").write_bytes(b"\x00cible")
    (cfg.vault_dir / "vrai.md").write_text("cible", encoding="utf-8")
    hits = search_vault_hits(cfg, "cible")
    assert [h["rel"] for h in hits] == ["vrai.md"]
