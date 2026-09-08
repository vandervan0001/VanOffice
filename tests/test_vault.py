import yaml

from orchestrator.vault import Vault, read_stage_meta, slugify


def test_slugify_strips_accents_and_symbols():
    assert slugify("Créer une App !! de courses") == "creer-une-app-de-courses"


def test_project_lifecycle(tmp_path):
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()

    project = vault.create_project("Tester le vault", "quick-task")
    assert (project / "00-Mission.md").exists()
    assert vault.read_meta(project)["status"] == "en cours"

    vault.write_stage(project, 1, "implementation", "dev/developer", "# Fait")
    assert (project / "01-implementation.md").read_text(encoding="utf-8").endswith("# Fait\n")

    vault.log("dev", "developer", project, "Étape faite")
    logbook = (vault.logbooks / "dev.md").read_text(encoding="utf-8")
    assert "developer" in logbook and project.name in logbook

    vault.set_status(project, "terminé")
    dashboard = (vault.root / "Dashboard.md").read_text(encoding="utf-8")
    assert "terminé" in dashboard and project.name in dashboard


def test_write_stage_records_tier(tmp_path):
    """Le palier doit être écrit DANS la note : c'est la seule trace durable.
    activity.jsonl n'est qu'un tail de 256 Ko et runs/ n'est pas versionné,
    donc un projet terminé n'y a plus rien ; 00-Casting.md ne porte que le
    palier PLANIFIÉ, qu'un agent épinglant provider:/model: n'a pas suivi."""
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    project = vault.create_project("Palier", "quick-task")

    path = vault.write_stage(project, 1, "spec", "product/product-manager",
                             "# PRD", tier="standard")
    front = yaml.safe_load(path.read_text(encoding="utf-8").split("---")[1])
    assert front["tier"] == "standard"
    assert read_stage_meta(path)["tier"] == "standard"


def test_write_stage_without_tier_omits_the_key(tmp_path):
    """Pas de palier (agent épinglé, étape sautée, note d'avant ce chantier)
    → la clé est ABSENTE, jamais une valeur inventée."""
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    project = vault.create_project("Sans palier", "quick-task")

    path = vault.write_stage(project, 1, "spec-sautee", "dev/qa", "# Sautée")
    assert "tier:" not in path.read_text(encoding="utf-8")
    assert read_stage_meta(path).get("tier") is None


def test_read_stage_meta_ignores_files_without_frontmatter(tmp_path):
    """00-Mission.md, 00-Casting.md et 99-Rapport-Final.md sont écrits en
    write_text direct : ils n'ont pas de `stage:` et doivent s'exclure d'eux-
    mêmes du comptage, sans liste d'exclusions codée en dur."""
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    project = vault.create_project("Sans frontmatter", "quick-task")

    assert read_stage_meta(project / "00-Mission.md") == {}
    (project / "99-Rapport-Final.md").write_text("# Rapport", encoding="utf-8")
    assert read_stage_meta(project / "99-Rapport-Final.md") == {}


def test_duplicate_mission_gets_new_folder(tmp_path):
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    p1 = vault.create_project("Même mission", "research")
    p2 = vault.create_project("Même mission", "research")
    assert p1 != p2
