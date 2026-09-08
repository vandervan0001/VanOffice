from orchestrator.team import TeamSettings, load_team, save_team, team_path


def test_load_creates_defaults(tmp_path):
    team = load_team(tmp_path)
    assert team_path(tmp_path).exists()
    assert team.max_parallel == 4
    assert team.size("qa_panel") == 3
    assert team.size("dev_squad") == 2
    assert not team.is_disabled("dev/qa")


def test_save_and_reload_roundtrip(tmp_path):
    settings = TeamSettings(
        max_parallel=6,
        sizes={"qa_panel": 5, "dev_squad": 3},
        disabled={"marketing/copywriter"},
    )
    save_team(tmp_path, settings)
    team = load_team(tmp_path)
    assert team.max_parallel == 6
    assert team.size("qa_panel") == 5
    assert team.is_disabled("marketing/copywriter")
    assert not team.is_disabled("dev/qa")


def test_values_are_clamped(tmp_path):
    team_path(tmp_path).write_text(
        "max_parallel: 999\nsizes: {qa_panel: 0, dev_squad: bad}\n",
        encoding="utf-8",
    )
    team = load_team(tmp_path)
    assert team.max_parallel == 16
    assert team.size("qa_panel") == 1
    assert team.size("dev_squad", default=2) == 2  # valeur invalide → défaut


def test_workers_respects_max_parallel():
    team = TeamSettings(max_parallel=3)
    assert team.workers(8) == 3
    assert team.workers(2) == 2
    assert team.workers(0) == 1


def test_corrupt_file_falls_back_to_defaults(tmp_path):
    team_path(tmp_path).write_text("::: pas du yaml :::", encoding="utf-8")
    team = load_team(tmp_path)
    assert team.max_parallel == 4


def test_valid_yaml_but_wrong_shapes_dont_crash(tmp_path):
    for content in ("just a string", "- une\n- liste", "sizes: 7",
                    "agents: [x]", "agents: {disabled: 12}"):
        team_path(tmp_path).write_text(content, encoding="utf-8")
        team = load_team(tmp_path)  # ne doit jamais lever
        assert team.max_parallel == 4
