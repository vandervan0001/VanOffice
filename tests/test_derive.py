"""Dérivation des chiffres affichés par la plateforme.

Tout ce que la maquette montre doit sortir du vault et des YAML, sans rien
inventer. Ces tests gardent les trois pièges que la revue adversariale de la
spec v1 a levés :

1. `_skip` appelle `write_stage` (core.py:389) → une étape sautée a un
   frontmatter `stage:` alors qu'AUCUN agent ne s'est exécuté ;
2. l'étape `fix` d'une boucle est conditionnelle → la compter au dénominateur
   plafonne une mission parfaite à 87,5 % pour toujours ;
3. une mission en échec doit montrer OÙ ça a cassé, sinon la vue est inutile
   précisément quand on l'ouvre.
"""

from orchestrator.config import Config
from orchestrator.derive import (
    departments_palette,
    list_projects,
    main_stage_ids,
    match_stage,
    parse_logbook,
    project_detail,
)
from orchestrator.vault import Vault


def _config(tmp_path) -> Config:
    root = tmp_path
    (root / "pipelines").mkdir(parents=True, exist_ok=True)
    (root / "pipelines" / "demo.yaml").write_text(
        """
name: demo
description: pipeline de test
loops:
  - review: qa
    fix: fixes
    max_rounds: 2
stages:
  - id: spec
    title: Spécification
    agent: product/product-manager
    task: fais la spec de {mission}
  - id: dev
    title: Développement
    agent: dev/developer
    task: code {mission}
  - id: qa
    title: QA
    agent: dev/qa
    task: relis
  - id: fixes
    title: Correctifs
    agent: dev/developer
    task: corrige
  - id: annonce
    title: Annonce
    agent: marketing/copywriter
    task: annonce
""",
        encoding="utf-8",
    )
    return Config(root=root, paths={"vault": "vault", "pipelines": "pipelines"})


def _vault(tmp_path) -> Vault:
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    return vault


# -- appariement note → étape ------------------------------------------------

def test_match_stage_prefers_the_longest_id():
    """`dev` et `dev-extra` coexistent : une note `dev-extra-lot1` appartient
    à `dev-extra`, pas à `dev`. Sans le plus-long-préfixe, l'étape la plus
    courte rafle les notes de l'autre."""
    ids = ["dev", "dev-extra"]
    assert match_stage("dev-extra-lot1", ids) == "dev-extra"
    assert match_stage("dev-lot1", ids) == "dev"
    assert match_stage("dev", ids) == "dev"


def test_match_stage_handles_composite_suffixes():
    """Les suffixes sont composites (core.py:443 et 516 préfixent `note-`) :
    la règle ne doit dépendre d'aucun inventaire fermé."""
    ids = ["qa", "implementation"]
    assert match_stage("qa-tour2-avis3", ids) == "qa"
    assert match_stage("implementation-lot1", ids) == "implementation"
    assert match_stage("implementation-integration", ids) == "implementation"
    assert match_stage("annonce-sautee", ids) is None


def test_main_stage_ids_excludes_loop_fix_stages(tmp_path):
    """L'étape `fixes` ne tourne QUE si la QA échoue : au dénominateur, elle
    plafonnerait une mission parfaite à 80 % à vie."""
    config = _config(tmp_path)
    assert main_stage_ids(config, "demo") == ["spec", "dev", "qa", "annonce"]


# -- comptage des exécutions --------------------------------------------------

def test_executions_ignores_skipped_stages(tmp_path):
    """`_skip` écrit une note (core.py:389) sans qu'aucun LLM ne tourne.
    La compter afficherait des exécutions fantômes."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.write_stage(project, 1, "spec", "product/product-manager", "ok",
                      tier="standard")
    vault.write_stage(project, 2, "annonce-sautee", "marketing/copywriter",
                      "# Étape sautée")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["executions"] == 1


def test_executions_counts_every_panel_and_squad_note(tmp_path):
    """Un panel de 3 = 3 exécutions réelles, toutes facturées."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    for i in (1, 2, 3):
        vault.write_stage(project, i, f"qa-avis{i}", "dev/qa", "GO", tier="max")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["executions"] == 3


def test_report_and_casting_notes_are_not_executions(tmp_path):
    """00-Casting.md et 99-Rapport-Final.md sont écrits en write_text direct
    (core.py:194 et 217) : sans `stage:`, ils s'excluent d'eux-mêmes."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    (project / "00-Casting.md").write_text("# Casting", encoding="utf-8")
    (project / "99-Rapport-Final.md").write_text("# Rapport", encoding="utf-8")
    vault.write_stage(project, 1, "spec", "product/product-manager", "ok")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["executions"] == 1


# -- progression --------------------------------------------------------------

def test_perfect_mission_reaches_100_percent(tmp_path):
    """Le cœur du bloquant n°3 : une mission réussie sans tour de correctif
    doit afficher 100 %, pas 4/5 = 80 %."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    for i, sid in enumerate(["spec", "dev", "qa", "annonce"], start=1):
        vault.write_stage(project, i, sid, "dev/developer", "ok")
    vault.set_status(project, "terminé")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["progress"] == 100


def test_skipped_stage_counts_as_resolved(tmp_path):
    """Une étape sautée est RÉSOLUE : le pipeline est passé outre. Sinon un
    agent désactivé — le cas nominal mis en scène par la maquette — condamne
    la mission à ne jamais finir."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    for i, sid in enumerate(["spec", "dev", "qa"], start=1):
        vault.write_stage(project, i, sid, "dev/developer", "ok")
    vault.write_stage(project, 4, "annonce-sautee", "marketing/copywriter", "x")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["progress"] == 100
    assert detail["executions"] == 3
    etats = {s["id"]: s["state"] for s in detail["stages"]}
    assert etats["annonce"] == "skip"


def test_fixes_round_does_not_inflate_progress(tmp_path):
    """L'étape de boucle a tourné : elle s'affiche, mais ne peut pas pousser
    la progression au-delà de 100 %."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    for i, sid in enumerate(["spec", "dev", "qa-tour1", "fixes-tour1",
                             "qa-tour2", "annonce"], start=1):
        vault.write_stage(project, i, sid, "dev/developer", "ok")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["progress"] == 100
    assert detail["executions"] == 6


# -- états d'étape ------------------------------------------------------------

def test_failed_mission_marks_the_broken_stage(tmp_path):
    """Sans état « échec », tout ce qui suit la rupture s'affiche « en
    attente » — la vue devient inutile au moment où on l'ouvre."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.write_stage(project, 1, "spec", "product/product-manager", "ok")
    vault.set_status(project, "échec")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    etats = {s["id"]: s["state"] for s in detail["stages"]}
    assert etats["spec"] == "done"
    assert etats["dev"] == "fail"      # la première non résolue = la rupture
    assert etats["qa"] == "pend"       # jamais atteinte
    assert detail["resume"] == "dev"


def test_failed_stage_with_notes_is_marked_from_activity(tmp_path):
    """Le piège : un panel de 3 dont UN avis échoue laisse quand même des
    notes. La règle « première étape non résolue » ne voit alors aucune
    rupture, et l'étape fautive s'affiche « faite » — mission en échec à
    100 %. `agent_fail` porte le `stage` : c'est lui qui fait autorité."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    for i, sid in enumerate(["spec", "dev", "qa-avis1", "qa-avis3", "annonce"], 1):
        vault.write_stage(project, i, sid, "dev/qa", "ok")
    vault.set_status(project, "échec")
    activity = {"active": [], "recent": [
        {"event": "agent_fail", "agent": "dev/qa", "stage": "qa",
         "project": project.name, "run_id": "1-3"},
    ]}

    detail = project_detail(config, vault, project, activity)
    etats = {s["id"]: s["state"] for s in detail["stages"]}
    assert etats["qa"] == "fail", "l'étape fautive prime sur ses notes"
    assert detail["progress"] < 100, "une mission en échec n'est pas à 100 %"
    assert detail["resume"] == "qa"


def test_failed_mission_never_reports_100_percent(tmp_path):
    """Même sans trace dans le flux (tail de 256 Ko perdu), « échec » et
    « 100 % » ne peuvent pas coexister : on le dit plutôt que de mentir."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    for i, sid in enumerate(["spec", "dev", "qa", "annonce"], 1):
        vault.write_stage(project, i, sid, "dev/developer", "ok")
    vault.set_status(project, "échec")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["progress"] < 100
    assert detail["warning"], "on prévient qu'on ne sait pas où ça a cassé"
    assert detail["resume"] == "échec"


def test_activity_fail_of_another_project_is_ignored(tmp_path):
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.write_stage(project, 1, "spec", "dev/developer", "ok")
    activity = {"active": [], "recent": [
        {"event": "agent_fail", "agent": "dev/qa", "stage": "spec",
         "project": "un-autre-projet", "run_id": "9-9"},
    ]}

    detail = project_detail(config, vault, project, activity)
    etats = {s["id"]: s["state"] for s in detail["stages"]}
    assert etats["spec"] == "done", "l'échec d'un AUTRE projet ne salit pas celui-ci"


def test_group_stages_that_both_fail_are_both_marked(tmp_path):
    """Les étapes d'un groupe tournent en PARALLÈLE : « la première non
    résolue » n'a pas de sens, elles peuvent échouer ensemble."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.write_stage(project, 1, "spec", "dev/developer", "ok")
    vault.set_status(project, "échec")
    activity = {"active": [], "recent": [
        {"event": "agent_fail", "agent": "dev/developer", "stage": "dev",
         "project": project.name, "run_id": "1-2"},
        {"event": "agent_fail", "agent": "dev/qa", "stage": "qa",
         "project": project.name, "run_id": "1-3"},
    ]}

    detail = project_detail(config, vault, project, activity)
    etats = {s["id"]: s["state"] for s in detail["stages"]}
    assert etats["dev"] == "fail" and etats["qa"] == "fail"


def test_running_stage_comes_from_activity(tmp_path):
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.write_stage(project, 1, "spec", "product/product-manager", "ok")
    activity = {"active": [{"agent": "dev/developer", "stage": "dev",
                            "project": project.name, "tier": "standard",
                            "run_id": "1-2"}],
                "recent": []}

    detail = project_detail(config, vault, project, activity)
    etats = {s["id"]: s["state"] for s in detail["stages"]}
    assert etats["dev"] == "run"


def test_tier_comes_from_the_note_frontmatter(tmp_path):
    """La seule trace durable du palier. Absent → pas de pastille, jamais une
    valeur inventée."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.write_stage(project, 1, "spec", "product/product-manager", "ok",
                      tier="standard")
    vault.write_stage(project, 2, "dev", "dev/developer", "ok")  # agent épinglé

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    tiers = {s["id"]: s["tier"] for s in detail["stages"]}
    assert tiers["spec"] == "standard"
    assert tiers["dev"] is None


def test_stage_modes_are_derived_from_the_pipeline(tmp_path):
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "demo")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    qa = next(s for s in detail["stages"] if s["id"] == "qa")
    assert qa["loop"] == {"fix": "fixes", "max_rounds": 2}


# -- vault partiel : jamais d'écran blanc ------------------------------------

def test_project_without_meta_degrades_with_a_warning(tmp_path):
    """Un projet sans project.md ne doit ni lever, ni disparaître."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    orphan = vault.projects / "2026-07-17-orphelin"
    orphan.mkdir(parents=True)

    detail = project_detail(config, vault, orphan, {"active": [], "recent": []})
    assert detail["warning"]
    assert detail["stages"] == []
    assert detail["progress"] == 0


def test_unknown_pipeline_degrades_with_a_warning(tmp_path):
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission", "pipeline-fantome")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["warning"]
    assert detail["stages"] == []


def test_list_projects_is_newest_first_and_survives_a_broken_entry(tmp_path):
    config, vault = _config(tmp_path), _vault(tmp_path)
    vault.create_project("Ancienne", "demo")
    (vault.projects / "2020-01-01-casse").mkdir()

    projets = list_projects(config, vault, {"active": [], "recent": []})
    assert len(projets) == 2
    assert projets[0]["slug"] > projets[-1]["slug"]


def test_project_title_and_dept_are_derived_not_invented(tmp_path):
    """`title` et `dept` n'existent pas dans le backend : title = le slug sans
    sa date, dept = le département de la note la plus récente."""
    config, vault = _config(tmp_path), _vault(tmp_path)
    project = vault.create_project("Mission de test", "demo")
    vault.write_stage(project, 1, "spec", "product/product-manager", "ok")

    detail = project_detail(config, vault, project, {"active": [], "recent": []})
    assert detail["title"] == "mission-de-test"
    assert detail["dept"] == "product"
    assert detail["mission"] == "Mission de test"


# -- logbooks -----------------------------------------------------------------

def test_parse_logbook_reads_entries_newest_first(tmp_path):
    vault = _vault(tmp_path)
    project = vault.create_project("Mission", "demo")
    vault.log("dev", "developer", project, "Étape `dev` : fait")
    vault.log("dev", "qa", project, "Étape `qa` : GO")

    entries = parse_logbook(vault.logbooks / "dev.md")
    assert len(entries) == 2
    assert entries[0]["agent"] == "qa"
    assert "GO" in entries[0]["message"]
    assert entries[0]["project"] == project.name


def test_parse_logbook_of_a_malformed_file_returns_empty(tmp_path):
    vault = _vault(tmp_path)
    (vault.logbooks / "casse.md").write_text("n'importe quoi\n\n## pas une entrée",
                                             encoding="utf-8")
    assert parse_logbook(vault.logbooks / "casse.md") == []


def test_parse_logbook_of_a_missing_file_returns_empty(tmp_path):
    vault = _vault(tmp_path)
    assert parse_logbook(vault.logbooks / "fantome.md") == []


# -- départements : ensemble OUVERT ------------------------------------------

def test_known_departments_keep_the_mockup_identity():
    palette = departments_palette(["direction", "dev", "ops"])
    assert palette["dev"]["hex"] == "#28d6c8"
    assert palette["direction"]["hex"] == "#b25cff"


def test_recruited_department_gets_a_stable_color():
    """Le casting recrute : `finance` n'est dans aucune table codée en dur.
    Sans couleur, `D["finance"]` est undefined → TypeError → écran blanc."""
    palette = departments_palette(["dev", "finance"])
    assert "finance" in palette
    assert palette["finance"]["hex"].startswith("#")
    assert departments_palette(["finance"])["finance"]["hex"] == \
        palette["finance"]["hex"]  # stable d'un appel à l'autre
