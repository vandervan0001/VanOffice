import fcntl
import multiprocessing
from pathlib import Path

import pytest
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


def _concurrent_log(root, name, initial_reads, first_finished):
    """Delay one writer after its initial observation, without replacing I/O."""
    vault = Vault(Path(root))
    target = vault.logbooks / "dev.md"
    original_exists = Path.exists

    def observed_exists(path):
        exists = original_exists(path)
        if path == target and not exists:
            # Reproduce the old check/create race deterministically. An
            # implementation that opens in append mode needs no exists call.
            initial_reads.wait(timeout=10)
            if name == "B" and not first_finished.wait(timeout=10):
                raise TimeoutError("First writer did not complete")
        return exists

    try:
        Path.exists = observed_exists
        vault.log("dev", name, vault.projects / name, "ENTRY_" + name)
        if name == "A":
            first_finished.set()
    finally:
        Path.exists = original_exists


@pytest.mark.parametrize("existing", [False, True])
def test_concurrent_log_preserves_each_entry_and_one_header(tmp_path, existing):
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    if existing:
        vault.log("dev", "seed", vault.projects / "seed", "ENTRY_SEED")
    ctx = multiprocessing.get_context("spawn")
    reads, first_finished = ctx.Barrier(2), ctx.Event()
    processes = [ctx.Process(target=_concurrent_log,
                             args=(str(vault.root), name, reads, first_finished))
                 for name in ("A", "B")]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=15)
        assert all(not p.is_alive() and p.exitcode == 0 for p in processes)
        text = (vault.logbooks / "dev.md").read_text(encoding="utf-8")
        assert text.count("# Logbook — dev\n") == 1
        assert text.count("ENTRY_A") == text.count("ENTRY_B") == 1
        assert text.count("ENTRY_SEED") == int(existing)
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=3)


def _log_after_ready(root, ready, completed):
    ready.set()
    vault = Vault(Path(root))
    vault.log("dev", "worker", vault.projects / "worker", "ENTRY_WORKER")
    completed.set()


def test_log_waits_for_another_process_and_recovers_empty_journal(tmp_path):
    vault = Vault(tmp_path / "vault")
    vault.ensure_structure()
    path = vault.logbooks / "dev.md"
    ctx = multiprocessing.get_context("spawn")
    ready, completed = ctx.Event(), ctx.Event()
    process = ctx.Process(target=_log_after_ready, args=(str(vault.root), ready, completed))
    try:
        with path.open("a", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                process.start()
                assert ready.wait(timeout=10), "Writer did not start"
                assert not completed.wait(timeout=.5), "Writer bypassed the held lock"
                assert path.read_text(encoding="utf-8") == ""
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        assert completed.wait(timeout=10), "Writer did not finish after the lock was released"
        process.join(timeout=10)
        assert process.exitcode == 0
        text = path.read_text(encoding="utf-8")
        assert text.count("# Logbook — dev\n") == 1
        assert text.count("ENTRY_WORKER") == 1
    finally:
        if process.is_alive():
            process.terminate()
            process.join(timeout=3)
