"""Dérivation : ce que la plateforme affiche, reconstruit depuis le vault.

Le backend ne stocke ni progression, ni compteur d'exécutions, ni état
d'étape — mais il stocke tout ce qu'il faut pour les reconstituer. Ce module
est la seule frontière où ça se fait, et il ne DOIT rien inventer : quand la
donnée n'existe pas, le champ vaut None et l'UI n'affiche rien.

Aucun import de `core` ici : ce module doit rester chargeable sans crewai
(le serveur démarre en moins de 2 s, et les tests tournent sans le moteur).

Trois pièges, tous payés par une revue de la spec :

1. `write_stage` a DEUX appelants : une exécution d'agent (core.py:370) et
   une étape SAUTÉE (core.py:389). Une note `-sautee` n'a consommé aucune
   session : elle est résolue, mais elle n'est pas une exécution.
2. L'étape `fix` d'une boucle ne tourne que si le verdict échoue. Au
   dénominateur, elle plafonne une mission parfaite sous les 100 % à vie.
3. Les départements sont un ensemble OUVERT (l'orchestrateur recrute) : toute
   table fermée finit par recevoir une clé inconnue.
"""

from __future__ import annotations

import re
from pathlib import Path

from orchestrator.config import Config
from orchestrator.activity import process_alive
from orchestrator.pipeline import Pipeline, load_pipeline
from orchestrator.vault import Vault, read_stage_meta, slugify

SKIP_SUFFIX = "-sautee"
"""Contrat entre le moteur et l'UI (core.py:390). Le renommer casse deux
dérivations : l'état d'étape et le comptage des exécutions."""

# L'identité visuelle de la maquette, pour les départements qu'elle connaît.
_KNOWN_DEPARTMENTS = {
    "direction": ("Direction", "#b25cff"),
    "product": ("Produit", "#2e6bff"),
    "dev": ("Dev", "#28d6c8"),
    "marketing": ("Marketing", "#c8f04a"),
    "ops": ("Ops", "#f0a93b"),
}

# Palette pour les départements recrutés par le casting. Volontairement
# distincte des 5 ci-dessus : une recrue doit se voir comme une recrue.
_FALLBACK_COLORS = ["#7fe28a", "#ff7a7a", "#f0d24a", "#5ec8ff", "#ff9ad5", "#a78bfa"]


def departments_palette(departments) -> dict:
    """Un descripteur par département, y compris pour les recrues.

    Les 5 départements de la maquette gardent leur couleur ; un département
    inconnu en reçoit une, déterministe (même nom → même couleur d'une session
    à l'autre, sinon le Bureau changerait de couleurs à chaque rechargement).
    """
    palette = {}
    for dept in sorted({str(d) for d in departments if d}):
        if dept in _KNOWN_DEPARTMENTS:
            label, hex_color = _KNOWN_DEPARTMENTS[dept]
        else:
            label = dept.replace("-", " ").replace("_", " ").capitalize()
            index = sum(ord(c) for c in dept) % len(_FALLBACK_COLORS)
            hex_color = _FALLBACK_COLORS[index]
        palette[dept] = {"label": label, "hex": hex_color,
                         "slug": slugify(dept),
                         "known": dept in _KNOWN_DEPARTMENTS}
    return palette


def match_stage(stage_value: str, stage_ids) -> str | None:
    """L'étape à laquelle appartient une note, d'après son frontmatter.

    Le frontmatter vaut `stage.id` ou `stage.id + "-" + suffixe`, et les
    suffixes sont composites (`qa-tour2-avis3`) : on n'apparie donc sur aucun
    inventaire fermé, seulement sur le préfixe. Correspondance AU PLUS LONG,
    sans quoi `dev` raflerait les notes de `dev-extra`.
    """
    best = None
    for sid in stage_ids:
        if stage_value == sid or stage_value.startswith(f"{sid}-"):
            if best is None or len(sid) > len(best):
                best = sid
    return best


def _loops_by_review(pipeline: Pipeline) -> dict:
    return {loop.review: loop for loop in pipeline.loops}


def _fix_stage_ids(pipeline: Pipeline) -> set:
    """Les étapes qui n'appartiennent QU'À une boucle : conditionnelles."""
    return {loop.fix for loop in pipeline.loops}


def main_stage_ids(config: Config, pipeline_name: str) -> list[str]:
    """Les étapes du flux principal — hors étapes de correctif.

    Ce sont elles, et elles seules, qui font le dénominateur de la
    progression : `fixes` ne tourne que si la QA rend NO-GO.
    """
    pipeline = load_pipeline(config, pipeline_name)
    fixes = _fix_stage_ids(pipeline)
    return [s.id for s in pipeline.stages if s.id not in fixes]


def _stage_notes(project_dir: Path) -> list[dict]:
    """Les notes d'exécution d'un projet, dans l'ordre du vault.

    Le critère est la présence de `stage:` — posé par le seul `write_stage`.
    00-Mission.md, 00-Casting.md et 99-Rapport-Final.md, écrits en write_text
    direct, s'excluent donc d'eux-mêmes, sans liste à maintenir.
    """
    notes = []
    try:
        files = sorted(project_dir.glob("*.md"))
    except OSError:
        return []
    for path in files:
        meta = read_stage_meta(path)
        if not meta:
            continue
        notes.append({
            "file": path.name,
            "stage": str(meta.get("stage", "")),
            "agent": str(meta.get("agent", "")),
            "date": str(meta.get("date", "")),
            "tier": meta.get("tier") or None,
        })
    return notes


def _is_skip(note: dict) -> bool:
    return note["stage"].endswith(SKIP_SUFFIX)


def _failed_stages(activity: dict, project_name: str) -> set:
    """Les étapes que le flux déclare en échec, pour CE projet.

    `agent_fail` porte `stage` et `project` (core.py:355). C'est la seule
    source qui sache où une mission a cassé quand l'étape fautive a laissé des
    notes derrière elle (un panel dont un seul avis échoue).
    """
    return {
        e["stage"] for e in (activity or {}).get("recent", [])
        if e.get("event") in ("agent_fail", "gate_fail")
        and e.get("project") == project_name
        and e.get("stage")
    }


def _active_stages(activity: dict, project_name: str) -> dict:
    """Les étapes en cours pour ce projet, d'après le flux d'activité."""
    running = {}
    for event in (activity or {}).get("active", []):
        if event.get("project") != project_name:
            continue
        stage = event.get("stage")
        if stage:
            running.setdefault(stage, event)
    return running


def project_detail(config: Config, vault: Vault, project_dir: Path,
                   activity: dict) -> dict:
    """Tout ce que la vue Détail projet affiche, dérivé.

    Ne lève jamais : un vault partiel (projet sans project.md, pipeline
    disparu) rend un `warning` et des listes vides — jamais un écran blanc.
    """
    slug = project_dir.name
    meta = vault.read_meta(project_dir)
    if meta.get("status") == "en cours" and meta.get("pid") and not process_alive(meta["pid"]):
        meta["status"] = "interrompu"
    notes = _stage_notes(project_dir)
    detail = {
        "slug": slug,
        "title": re.sub(r"^\d{4}-\d{2}-\d{2}-", "", slug),
        "mission": str(meta.get("mission") or "") or slug,
        "pipeline": str(meta.get("pipeline") or ""),
        "status": str(meta.get("status") or "?"),
        "created": str(meta.get("created") or ""),
        "updated": str(meta.get("updated") or meta.get("created") or ""),
        "executions": sum(1 for n in notes if not _is_skip(n)),
        "stages": [],
        "progress": 0,
        "resume": "",
        "dept": None,
        "warning": "",
    }

    # le département du projet = celui de la note la plus récente (la maquette
    # colore chaque projet ; le backend n'a pas ce champ)
    for note in reversed(notes):
        if "/" in note["agent"]:
            detail["dept"] = note["agent"].split("/")[0]
            break

    if not meta:
        detail["warning"] = "project.md illisible ou absent"
        return detail
    if not detail["pipeline"]:
        detail["warning"] = "aucun pipeline déclaré dans project.md"
        return detail
    try:
        pipeline = load_pipeline(config, detail["pipeline"])
    except (FileNotFoundError, KeyError, ValueError) as exc:
        detail["warning"] = f"pipeline « {detail['pipeline']} » illisible ({exc})"
        return detail

    stage_ids = [s.id for s in pipeline.stages]
    fixes = _fix_stage_ids(pipeline)
    loops = _loops_by_review(pipeline)
    running = _active_stages(activity, slug)

    # notes groupées par étape
    by_stage: dict = {sid: [] for sid in stage_ids}
    for note in notes:
        owner = match_stage(note["stage"], stage_ids)
        if owner:
            by_stage[owner].append(note)

    failed = detail["status"] in ("échec", "interrompu")
    broken = _failed_stages(activity, slug)
    rupture_marked = bool(broken)
    stages = []
    for stage in pipeline.stages:
        mine = by_stage[stage.id]
        skipped = bool(mine) and all(_is_skip(n) for n in mine)
        if stage.id in broken:
            # le flux fait AUTORITÉ, et il prime sur les notes : un panel de 3
            # dont un avis échoue laisse deux notes derrière lui. Sans ça,
            # l'étape fautive s'affichait « faite » et la mission en échec
            # montait à 100 % — la vue devenait inutile au moment précis où
            # on l'ouvre pour savoir OÙ ça a cassé.
            state = "fail"
        elif stage.id in running:
            state = "run"
        elif skipped:
            state = "skip"
        elif mine:
            state = "done"
        elif failed and stage.id not in fixes and not rupture_marked:
            # rien dans le flux (tail de 256 Ko perdu) : à défaut, le moteur
            # s'arrête au premier échec, donc la première étape non résolue
            # est la rupture la plus probable. Approximation assumée — elle ne
            # vaut pas pour un GROUPE, dont les étapes tournent en parallèle,
            # d'où la priorité donnée au flux ci-dessus.
            state, rupture_marked = "fail", True
        else:
            state = "pend"

        # le palier : celui de la dernière exécution réelle, jamais deviné
        tier = next((n["tier"] for n in reversed(mine)
                     if n["tier"] and not _is_skip(n)), None)
        modes = {}
        if stage.panel is not None:
            modes["panel"] = stage.panel.get("size_key") or True
        if stage.squad is not None:
            modes["squad"] = stage.squad.get("size_key") or True
        if stage.group:
            modes["group"] = stage.group
        if stage.id in loops:
            modes["loop"] = {"fix": loops[stage.id].fix,
                             "max_rounds": loops[stage.id].max_rounds}
        if stage.id in fixes:
            modes["loop_only"] = True

        stages.append({
            "id": stage.id,
            "title": stage.title or stage.id,
            "agent": stage.agent,
            "state": state,
            "tier": tier,
            "workspace": stage.workspace,
            "notes": [n["file"] for n in mine],
            "runs": len(mine),
            "date": mine[-1]["date"] if mine else "",
            **modes,
        })

    main = [s for s in stages if s["id"] not in fixes]
    resolved = [s for s in main if s["state"] in ("done", "skip")]
    if detail["status"] == "terminé":
        detail["progress"] = 100  # le statut fait autorité sur l'arithmétique
    elif main:
        detail["progress"] = min(100, round(100 * len(resolved) / len(main)))

    if failed:
        # « échec » et « 100 % » ne peuvent pas coexister. Si le flux ne dit
        # plus où ça a cassé (runs/ n'est pas versionné et n'est lu que sur
        # ses derniers 256 Ko), on le DIT plutôt que d'afficher un chiffre
        # rassurant et faux.
        detail["progress"] = min(detail["progress"], 99)
        if not any(s["state"] == "fail" for s in stages):
            detail["warning"] = (
                "mission en échec, mais l'étape fautive n'est plus dans le "
                "flux d'activité (runs/ n'est pas versionné) — voir le vault"
            )

    detail["stages"] = stages
    detail["resume"] = _resume(stages, main, detail["status"])
    return detail


def _resume(stages: list, main: list, status: str) -> str:
    """Le mot qui résume un projet : l'étape courante, la rupture, ou l'état."""
    running = next((s["id"] for s in stages if s["state"] == "run"), "")
    if running:
        return running
    broken = next((s["id"] for s in stages if s["state"] == "fail"), "")
    if broken:
        return broken
    if status == "terminé":
        return "terminé"
    if status in ("échec", "interrompu"):
        return "échec"   # on ne sait pas OÙ, on ne prétend pas le contraire
    pending = next((s["id"] for s in main if s["state"] == "pend"), "")
    return pending or status


def list_projects(config: Config, vault: Vault, activity: dict) -> list[dict]:
    """La table des projets, du plus récent au plus ancien.

    Une entrée cassée n'en fait pas tomber une autre : chaque projet est
    dérivé indépendamment, et `project_detail` ne lève pas.
    """
    if not vault.projects.exists():
        return []
    projets = []
    try:
        entries = sorted(vault.projects.iterdir(), reverse=True)
    except OSError:
        return []
    for project_dir in entries:
        if not project_dir.is_dir() or project_dir.is_symlink():
            continue
        detail = project_detail(config, vault, project_dir, activity)
        detail.pop("stages", None)  # la liste est lourde et inutile ici
        projets.append(detail)
    return sorted(projets, key=lambda p: (p["created"], p["slug"]), reverse=True)


_LOG_ENTRY = re.compile(
    r"^##\s+(?P<ts>[\d-]+\s+[\d:]+)\s+—\s+(?P<agent>.+?)\s*$", re.MULTILINE)
_LOG_PROJECT = re.compile(r"^-\s+Projet\s*:\s*\[\[(?P<slug>[^/\]|]+)",
                          re.MULTILINE)


def parse_logbook(path: Path) -> list[dict]:
    """Les entrées d'un logbook de département, plus récent en tête.

    Format écrit par `vault.log` (vault.py:117-121). C'est de la prose
    markdown, pas un contrat : un fichier qui ne matche pas rend une liste
    vide plutôt qu'une erreur — le § 4 de la spec interdit l'écran blanc.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    entries = []
    matches = list(_LOG_ENTRY.finditer(text))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end]
        project = ""
        project_match = _LOG_PROJECT.search(body)
        if project_match:
            project = project_match.group("slug").strip()
        message = " ".join(
            line.strip("- ").strip()
            for line in body.splitlines()
            if line.strip().startswith("-") and "Projet :" not in line
        ).strip()
        entries.append({
            "ts": match.group("ts").strip(),
            "agent": match.group("agent").strip(),
            "project": project,
            "message": message,
        })
    entries.reverse()  # le plus récent en haut, comme la maquette
    return entries
