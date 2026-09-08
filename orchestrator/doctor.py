from __future__ import annotations

import os
import shutil
import urllib.error
import urllib.request

from orchestrator.agent import list_agents
from orchestrator.config import Config, data_files
from orchestrator.pipeline import list_pipelines


def provider_status(config: Config) -> list[dict]:
    """Configuration détectée ; ne prétend pas vérifier la connexion du compte."""
    result = []
    for name, spec in config.providers.items():
        if name == config.operator_provider:
            continue
        if spec.get("type") == "cli":
            command = spec.get("command") or spec.get("workspace_command") or [""]
            available = bool(shutil.which(command[0]))
            detail = "CLI disponible · connexion vérifiée au lancement" if available else f"CLI {command[0]} à installer"
        else:
            key = spec.get("api_key") or (os.environ.get("ANTHROPIC_API_KEY") if str(spec.get("model", "")).startswith("anthropic/") else os.environ.get("OPENAI_API_KEY"))
            available = bool(key or spec.get("base_url"))
            detail = "Configuration présente ; disponibilité non vérifiée" if available else "Clé API manquante"
        result.append({"id": name, "available": available, "workspace": bool(spec.get("workspace_command")), "detail": detail})
    return result


def _ping(url: str) -> bool:
    try:
        urllib.request.urlopen(url, timeout=3)
        return True
    except urllib.error.HTTPError:
        return True  # le serveur répond, même en 4xx
    except Exception:
        return False


def run_doctor(config: Config) -> int:
    """Vérifie que l'entreprise peut tourner : providers, agents, pipelines."""
    ok = True

    def check(label: str, good: bool, hint: str = "", warn: bool = False):
        nonlocal ok
        icon = "✅" if good else ("⚠️ " if warn else "❌")
        print(f"{icon} {label}" + (f" — {hint}" if hint and not good else ""))
        if not good and not warn:
            ok = False

    print(f"— Providers (défaut : {config.default_provider}) —")
    if config.default_provider not in config.providers:
        check(f"provider par défaut '{config.default_provider}'", False,
              "absent de config.yaml")
    for name, spec in config.providers.items():
        ptype = spec.get("type", "api")
        is_default = name == config.default_provider
        if ptype == "cli":
            binary = (spec.get("command") or spec.get("workspace_command") or ["?"])[0]
            found = shutil.which(binary) is not None
            check(f"{name} : CLI `{binary}`", found,
                  f"introuvable dans le PATH — installe-le ou change default_provider",
                  warn=not is_default)
        else:
            model = spec.get("model", "")
            base_url = spec.get("base_url")
            if base_url:
                up = _ping(base_url)
                check(f"{name} : endpoint {base_url}", up,
                      "injoignable — le serveur local tourne-t-il ?",
                      warn=not is_default)
            elif model.startswith("anthropic/"):
                has_key = bool(os.environ.get("ANTHROPIC_API_KEY")
                               or spec.get("api_key"))
                check(f"{name} : clé API Anthropic", has_key,
                      "export ANTHROPIC_API_KEY=…", warn=not is_default)
            else:
                check(f"{name} : configuré ({model})", True)

    if config.tiers:
        print("\n— Paliers de puissance —")
        for tier_name, spec in config.tiers.items():
            provider = (spec or {}).get("provider", config.default_provider)
            known = provider in config.providers
            check(f"palier `{tier_name}` → {provider}:{(spec or {}).get('model', '?')}",
                  known, f"provider '{provider}' inconnu dans config.yaml")
        if config.default_tier and config.default_tier not in config.tiers:
            check(f"default_tier '{config.default_tier}'", False,
                  "absent de la section tiers")

    print("\n— Entreprise —")
    try:
        agents = list_agents(config)
        check(f"{len(agents)} agents chargés", len(agents) > 0, "dossier agents/ vide")
        refs = {a.ref for a in agents}
        if "orchestrator" not in refs:
            check("agent 'orchestrator'", False, "agents/orchestrator.md manquant")
    except Exception as exc:
        check("chargement des agents", False, str(exc))
        refs = set()

    try:
        pipelines = list_pipelines(config)
        check(f"{len(pipelines)} pipelines valides", len(pipelines) > 0,
              "dossier pipelines/ vide")
        for p in pipelines:
            missing = [s.agent for s in p.stages if s.agent not in refs]
            if missing:
                check(f"pipeline '{p.name}' : agents", False,
                      f"agents inconnus : {sorted(set(missing))}")
    except Exception as exc:
        check("chargement des pipelines", False, str(exc))

    try:
        config.vault_dir.mkdir(parents=True, exist_ok=True)
        probe = config.vault_dir / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        check(f"vault accessible en écriture ({config.vault_dir})", True)
    except Exception as exc:
        check("vault accessible en écriture", False, str(exc))

    print("\n" + ("✅ Installation détectée. Connecte ton CLI avant la première mission ; ce diagnostic ne teste pas ton abonnement." if ok
                  else "❌ Corrige les points ci-dessus avant de lancer une mission."))
    return 0 if ok else 1


def search_vault_hits(config: Config, query: str, limit: int | None = 200) -> list[dict]:
    """Recherche naïve plein-texte dans le vault. Fonction PURE : retourne
    [{rel, lineno, line}] borné à `limit` (limit=None = pas de borne, illimité).
    data_files filtre les ._* (exFAT).
    Sert la CLI (search_vault, illimitée) ET la route web /api/recherche (bornée à 200)."""
    root = config.vault_dir
    if not root.exists():
        return []
    needle = query.lower()
    hits: list[dict] = []
    for path in data_files(root, "*.md", recursive=True):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if needle in line.lower():
                hits.append({"rel": str(path.relative_to(root)),
                             "lineno": lineno, "line": line.strip()[:160]})
                if limit is not None and len(hits) >= limit:
                    return hits
    return hits


def search_vault(config: Config, query: str) -> int:
    """Wrapper CLI : imprime tous les hits, sans borne (comportement d'origine
    conservé : aucune limite, à la différence de la route web /api/recherche)."""
    if not config.vault_dir.exists():
        print("Vault vide — lance d'abord une mission.")
        return 1
    hits = search_vault_hits(config, query, limit=None)
    for h in hits:
        print(f"{h['rel']}:{h['lineno']}: {h['line']}")
    print(f"\n{len(hits)} résultat(s) pour « {query} »")
    return 0
