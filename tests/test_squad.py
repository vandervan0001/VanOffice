from orchestrator.core import parse_lots


def test_parse_lots_extracts_json_array():
    raw = """Voici le découpage :
[{"titre": "Backend API", "consignes": "Construire l'API REST", "dossier": "backend"},
 {"titre": "Frontend", "consignes": "Construire l'UI", "dossier": "Front End!"}]
"""
    lots = parse_lots(raw, 2)
    assert len(lots) == 2
    assert lots[0]["dossier"] == "backend"
    assert lots[1]["dossier"] == "front-end"  # slugifié


def test_parse_lots_keeps_extra_lots():
    # le découpage est une décomposition complète : on ne tronque pas
    raw = '[{"consignes": "a"}, {"consignes": "b"}, {"consignes": "c"}]'
    assert len(parse_lots(raw, 2)) == 3


def test_parse_lots_refuses_overflow_without_dropping_scope():
    raw = "[" + ",".join(f'{{"consignes": "l{i}"}}' for i in range(20)) + "]"
    assert parse_lots(raw, 20) is None


def test_parse_lots_dedupes_folders():
    raw = ('[{"consignes": "a", "dossier": "api"},'
           ' {"consignes": "b", "dossier": "api"},'
           ' {"consignes": "c", "dossier": "旅行"}]')
    lots = parse_lots(raw, 3)
    dirs = [l["dossier"] for l in lots]
    assert len(set(dirs)) == 3          # tous uniques
    assert dirs[0] == "api" and dirs[1] == "api-2"
    assert dirs[2] == "projet"          # non-ASCII → fallback slugify


def test_parse_lots_rejects_garbage():
    assert parse_lots("pas de JSON ici", 2) is None
    assert parse_lots('[{"titre": "sans consignes"}]', 2) is None
    assert parse_lots('[{"consignes": ["mauvais", "type"]}]', 2) is not None  # str() tolérant


def test_parse_lots_rejects_invalid_json():
    assert parse_lots("[{cassé}]", 2) is None
