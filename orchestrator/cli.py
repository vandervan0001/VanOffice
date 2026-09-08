from __future__ import annotations

import argparse
import sys

from orchestrator.config import load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="orchestrator",
        description="VanOffice — studio de développement local.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("chat", help="Discuter avec l'orchestrateur (point de contact unique)")

    p_run = sub.add_parser("run", help="Lancer une mission directement")
    p_run.add_argument("mission", help="La mission, en langage naturel")
    p_run.add_argument("--pipeline", help="Forcer un pipeline (sinon l'orchestrateur choisit)")
    p_run.add_argument("--repo", default=None,
                       help="Cible : nom d'un repo du portfolio (mode PROPOSE-ONLY, "
                            "agit sur un vrai repo)")
    p_run.add_argument("--bg", action="store_true",
                       help="Lancer en arrière-plan (suivi via serve/status/runs/*.log)")

    p_worktree = sub.add_parser("worktree", help="Gérer les worktrees jetables de l'opérateur")
    wt_sub = p_worktree.add_subparsers(dest="worktree_action", required=True)
    p_wt_gc = wt_sub.add_parser("gc", help="Nettoyer les worktrees/branches hq/* "
                                           "(liste seulement par défaut)")
    p_wt_gc.add_argument("--yes", action="store_true",
                         help="Supprimer réellement (sinon liste seulement)")

    sub.add_parser("team", help="Afficher les réglages d'équipe (team.yaml)")

    p_serve = sub.add_parser("serve", help="Studio web local : missions, agents et livrables")
    p_serve.add_argument("--port", type=int, default=8765)

    sub.add_parser("doctor", help="Vérifier l'installation (providers, agents, pipelines)")

    p_search = sub.add_parser("search", help="Recherche plein-texte dans le vault")
    p_search.add_argument("query")

    sub.add_parser("portfolio", help="État git des repos du portfolio (lecture seule)")

    sub.add_parser("init", help="Créer/réparer la structure du vault Obsidian")
    sub.add_parser("agents", help="Lister les agents de l'entreprise")
    sub.add_parser("pipelines", help="Lister les pipelines disponibles")
    sub.add_parser("status", help="État des projets (Dashboard)")

    args = parser.parse_args(argv)
    try:
        config = load_config()
    except Exception as exc:
        print(f"❌ config.yaml illisible : {exc}", file=sys.stderr)
        return 1

    # imports tardifs : crewai est lourd, seules run/chat en ont besoin
    if args.command == "chat":
        from orchestrator.chat import chat_loop
        return chat_loop(config)

    if args.command == "run":
        if args.bg:
            from orchestrator.core import launch_background
            try:
                log_path = launch_background(config, args.mission, args.pipeline,
                                            repo=args.repo)
            except Exception as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            print(f"🚀 Mission lancée en arrière-plan.")
            print(f"   Suivi : python -m orchestrator serve  ·  log : {log_path}")
            return 0
        # mode opérateur : préflight (gardes + sandbox + worktree) AVANT la
        # mission ; import tardif d'operator (seulement si --repo)
        repo_target = None
        if args.repo:
            from orchestrator.operator import prepare_repo_mission
            try:
                repo_target = prepare_repo_mission(config, args.repo, args.mission)
            except Exception as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
        from orchestrator.core import Orchestrator
        try:
            result = Orchestrator(config).run_mission(
                args.mission, args.pipeline, repo_target=repo_target)
        except Exception as exc:  # surface propre plutôt qu'un traceback
            print(f"❌ {exc}", file=sys.stderr)
            return 1
        print(f"\n📄 Rapport final : {result.project_dir / '99-Rapport-Final.md'}")
        if result.workspace_dir:
            print(f"🛠  Livrables : {result.workspace_dir}")
        return 0

    if args.command == "worktree":
        if args.worktree_action == "gc":
            from orchestrator.operator import gc_worktrees
            try:
                report = gc_worktrees(config, confirm=args.yes)
            except Exception as exc:
                print(f"❌ {exc}", file=sys.stderr)
                return 1
            if not report:
                print("Aucun worktree/branche hq/* à nettoyer.")
                return 0
            for line in report:
                print(("🗑  " if args.yes else "•  ") + line)
            if not args.yes:
                print("\n(liste seulement — relance avec --yes pour supprimer)")
            return 0
        return 1

    if args.command == "serve":
        from orchestrator.server import serve
        return serve(config, args.port)

    if args.command == "team":
        from orchestrator.agent import list_agents
        from orchestrator.team import load_team
        team = load_team(config.root)
        print(f"max_parallel : {team.max_parallel} agents simultanés")
        print(f"panel QA     : {team.size('qa_panel')}")
        print(f"escouade dev : {team.size('dev_squad')}")
        disabled = sorted(team.disabled)
        print(f"désactivés   : {', '.join(disabled) if disabled else 'aucun'}")
        active = [a for a in list_agents(config) if not team.is_disabled(a.ref)]
        print(f"actifs       : {len(active)} agents — réglages via le dashboard "
              "(serve → Équipe) ou team.yaml")
        return 0

    if args.command == "doctor":
        from orchestrator.doctor import run_doctor
        return run_doctor(config)

    if args.command == "search":
        from orchestrator.doctor import search_vault
        return search_vault(config, args.query)

    if args.command == "portfolio":
        from orchestrator.portfolio import portfolio_state
        repos = portfolio_state(config)
        if not repos:
            print("Aucun portfolio configuré (portfolio.yaml absent).")
            return 0
        for r in repos:
            flag = "" if r["exists"] else "  ⚠ repo introuvable"
            dirty = " ✱" if r["dirty"] else ""
            ab = f"↑{r['ahead']} ↓{r['behind']}" if (r["ahead"] or r["behind"]) else "à jour"
            print(f"{r['name']:22} {r['branch']:14}{dirty:2} {ab:12} "
                  f"deploy:{r['deploy']:18} {r['role']}{flag}")
        return 0

    if args.command == "init":
        from orchestrator.vault import Vault
        Vault(config.vault_dir).ensure_structure()
        print(f"✅ Vault prêt : {config.vault_dir}")
        print("   Ouvre ce dossier comme vault dans Obsidian.")
        return 0

    if args.command == "agents":
        from orchestrator.agent import list_agents
        try:
            agents = list_agents(config)
        except Exception as exc:
            print(f"❌ agents illisibles : {exc}", file=sys.stderr)
            return 1
        for agent in agents:
            provider = agent.provider or f"{config.default_provider} (défaut)"
            print(f"  {agent.ref:35s} {agent.department:12s} {agent.role}  [{provider}]")
        return 0

    if args.command == "pipelines":
        from orchestrator.pipeline import list_pipelines
        try:
            pipelines = list_pipelines(config)
        except Exception as exc:
            print(f"❌ pipeline invalide : {exc}", file=sys.stderr)
            return 1
        for pipeline in pipelines:
            extras = []
            if pipeline.loops:
                extras.append(f"{len(pipeline.loops)} boucle(s) de révision")
            if pipeline.uses_workspace:
                extras.append("workspace")
            suffix = f"  [{', '.join(extras)}]" if extras else ""
            print(f"  {pipeline.name:20s} {len(pipeline.stages)} étapes — "
                  f"{pipeline.description}{suffix}")
        return 0

    if args.command == "status":
        dashboard = config.vault_dir / "Dashboard.md"
        if dashboard.exists():
            print(dashboard.read_text(encoding="utf-8"))
        else:
            print("Aucun dashboard — lance `python -m orchestrator init` d'abord.")
        return 0

    return 1
