from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from crewai import LLM
from crewai.llms.base_llm import BaseLLM

from orchestrator import operator_sandbox
from orchestrator.config import Config


class LLMBuildError(RuntimeError):
    pass


def _flatten(messages) -> tuple[str, str]:
    """Aplati la conversation CrewAI en (system, prompt) pour un CLI."""
    if isinstance(messages, str):
        return "", messages
    system_parts, prompt_parts = [], []
    for msg in messages:
        content = msg.get("content", "")
        if isinstance(content, list):  # blocs multimodaux → texte seul
            content = "\n".join(
                b.get("text", "") for b in content if isinstance(b, dict)
            )
        if msg.get("role") == "system":
            system_parts.append(content)
        else:
            prompt_parts.append(f"[{msg.get('role', 'user')}]\n{content}")
    return "\n\n".join(system_parts), "\n\n".join(prompt_parts)


class SubscriptionCLI(BaseLLM):
    """LLM CrewAI adossé à un CLI agentique d'abonnement.

    C'est la pièce maîtresse du mode « abonnement » : Claude Code (`claude -p`)
    ou Codex (`codex exec`) font le travail sur tes crédits, sans clé API.
    {system} et {prompt} sont substitués dans le template de commande.

    Si `workdir` est défini (mode workspace), le CLI est lancé dans ce dossier :
    l'agent y crée et modifie réellement des fichiers avec ses propres outils —
    livrables concrets, pas seulement du texte.

    Deux garde-fous s'activent en mode opérateur (Phase B, missions `--repo`) :

    - `env_allowlist` (default-deny) : si non `None`, le sous-processus ne reçoit
      QUE les variables d'environnement listées (`env=`). Tout le reste
      (CLOUDFLARE_*, AWS_*, GH_TOKEN, ANTHROPIC_API_KEY, *_SECRET…) disparaît par
      construction. `None` → héritage complet de `os.environ` (moteur nu, inchangé).
    - `sandbox` (fail-closed) : si non `None` (dict `{repo_root, home_scratch,
      tmpdir?}`), la commande est préfixée par `sandbox-exec -f <profil>`. Si
      `sandbox-exec` est absent, `call()` LÈVE plutôt que de lancer hors sandbox —
      jamais de run non confiné quand un confinement est demandé.
    """

    command: list[str]
    workdir: str | None = None
    cli_timeout: int = 3600
    env_allowlist: list[str] | None = None
    sandbox: dict | None = None

    def call(
        self, messages, tools=None, callbacks=None, available_functions=None,
        from_task=None, from_agent=None, response_model=None,
    ) -> str:
        system, prompt = _flatten(messages)
        # stdin évite la limite de longueur des arguments système, y compris
        # pour le prompt Codex qui contient aussi le message système.
        cmd, stdin_data = [], None
        for arg in self.command:
            rendered = re.sub(r"\{(system|prompt)\}", lambda m: system if m[1] == "system" else prompt, arg)
            if "{prompt}" in arg:
                stdin_data = rendered
            else:
                cmd.append(rendered)
        if self.workdir:
            Path(self.workdir).mkdir(parents=True, exist_ok=True)

        # ── Env scrub (default-deny) ─────────────────────────────────────────
        # env_allowlist None → env=None → héritage complet (moteur nu inchangé).
        # Sinon on ne recopie QUE les clés listées présentes dans l'environnement :
        # tout le reste (secrets cloud, tokens, clés API) n'atteint jamais le CLI.
        run_env = None
        if self.env_allowlist is not None:
            run_env = {
                k: os.environ[k] for k in self.env_allowlist if k in os.environ
            }

        # ── Sandbox OS fail-closed ───────────────────────────────────────────
        # Un sandbox demandé ne doit JAMAIS déboucher sur un lancement non confiné.
        # Le fichier de profil est créé APRÈS toutes les vérifs (aucune fuite si
        # l'une lève) et nettoyé dans le `finally` du run (succès comme échec).
        profil_path = None
        if self.sandbox is not None:
            if not self.workdir:
                raise RuntimeError(
                    "sandbox demandé sans worktree (workdir) — refus fail-closed"
                )
            if not operator_sandbox.sandbox_available():
                raise RuntimeError(
                    "sandbox-exec requis mais absent — refus de lancer hors sandbox"
                )
            profil = operator_sandbox.build_seatbelt_profile(
                self.workdir,
                self.sandbox["repo_root"],
                self.sandbox["home_scratch"],
                self.sandbox.get("tmpdir", "/private/var/folders"),
            )
            handle = tempfile.NamedTemporaryFile(
                "w", prefix="operator-seatbelt-", suffix=".sb",
                delete=False, encoding="utf-8",
            )
            try:
                handle.write(profil)
            finally:
                handle.close()
            profil_path = handle.name
            cmd = ["sandbox-exec", "-f", profil_path, *cmd]

        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, errors="replace",
                timeout=self.cli_timeout, cwd=self.workdir, env=run_env,
                input=stdin_data,
            )
        except FileNotFoundError as exc:
            raise LLMBuildError(
                f"CLI '{self.command[0]}' introuvable — installé et dans le PATH ?"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise LLMBuildError(f"CLI '{self.command[0]}' : timeout") from exc
        finally:
            if profil_path is not None:
                try:
                    os.unlink(profil_path)
                except OSError:
                    pass
        if result.returncode != 0:
            raise LLMBuildError(
                f"CLI '{self.command[0]}' a échoué (code {result.returncode}) : "
                f"{result.stderr.strip()[:500]}"
            )
        # un octet NUL dans la sortie ferait planter le subprocess suivant
        # (« embedded null byte ») quand elle est réinjectée en contexte
        output = result.stdout.replace("\0", "").strip()
        if not output:
            raise LLMBuildError(f"CLI '{self.command[0]}' : réponse vide, aucun travail validé.")
        return output

    def supports_stop_words(self) -> bool:
        return False


def build_llm(
    config: Config,
    provider_name: str | None = None,
    model: str | None = None,
    workspace: Path | None = None,
    *,
    force_env_allowlist: list[str] | None = None,
    force_sandbox: dict | None = None,
):
    """Construit le LLM CrewAI pour un provider de config.yaml.

    - type `cli`   → SubscriptionCLI (abonnement Claude Code / Codex)
    - type `api`   → crewai.LLM (LiteLLM : Anthropic, OpenAI, Ollama, vLLM…)
      Les anciens types `anthropic` et `openai-compatible` sont acceptés.

    Mode opérateur (Phase B, kwargs keyword-only) :
    - `force_env_allowlist` prime sur `spec["env_allowlist"]` — permet à
      core.py de scruber AUSSI les sous-appels moteur (choix de pipeline,
      rapport final…) avec l'allowlist de l'opérateur, pas seulement l'étape
      d'édition. `None` → on retombe sur l'allowlist du provider (ou rien).
    - `force_sandbox` (dict `{repo_root, home_scratch, tmpdir?}`) confine le
      lancement. Il vient TOUJOURS de l'appelant : le `sandbox:{enabled:true}`
      du spec est une simple intention (pas de repo_root/home_scratch), donc
      il n'est PAS lu ici. Absent → aucun sandbox (comportement moteur nu).

    Sans ces kwargs et pour un provider ordinaire → `env_allowlist=None` /
    `sandbox=None` → comportement actuel strictement inchangé.
    """
    name = provider_name or config.default_provider
    spec = config.providers.get(name)
    if spec is None:
        raise LLMBuildError(
            f"Provider '{name}' absent de config.yaml "
            f"(connus : {', '.join(config.providers) or 'aucun'})"
        )
    ptype = spec.get("type", "api")

    if ptype == "cli":
        command = spec.get("command")
        if workspace is not None and not spec.get("workspace_command"):
            raise LLMBuildError(f"Le provider '{name}' ne dispose pas de workspace_command pour créer les fichiers.")
        if workspace is not None and spec.get("workspace_command"):
            command = spec["workspace_command"]
        if not command:
            raise LLMBuildError(f"providers.{name}.command manquant dans config.yaml")
        if model:
            # l'orchestrateur choisit la puissance : on injecte le modèle
            # dans la commande (ex. --model haiku) juste avant le prompt
            rendered = [a.replace("{model}", model)
                        for a in spec.get("model_args", ["--model", "{model}"])]
            idx = next((i for i, a in enumerate(command) if "{prompt}" in a),
                       len(command))
            command = command[:idx] + rendered + command[idx:]
        env_allowlist = (
            force_env_allowlist if force_env_allowlist is not None
            else spec.get("env_allowlist")
        )
        return SubscriptionCLI(
            model=f"{name}:{model}" if model else name,
            command=command,
            workdir=str(workspace) if workspace else None,
            cli_timeout=spec.get("timeout", 3600),
            env_allowlist=env_allowlist,
            sandbox=force_sandbox,
        )

    if workspace is not None:
        raise LLMBuildError("Les étapes de développement nécessitent un CLI avec outils (Claude Code ou Codex). Un provider API seul ne crée pas de fichiers.")
    model_id = model or spec.get("model", "")
    if ptype == "anthropic" and "/" not in model_id:
        model_id = f"anthropic/{model_id}"
    if ptype == "openai-compatible" and "/" not in model_id:
        model_id = f"openai/{model_id}"
    if not model_id:
        raise LLMBuildError(f"providers.{name}.model manquant dans config.yaml")
    kwargs: dict = {"model": model_id}
    if spec.get("base_url"):
        kwargs["base_url"] = spec["base_url"]
    if spec.get("api_key"):
        kwargs["api_key"] = spec["api_key"]
    if spec.get("max_tokens"):
        kwargs["max_tokens"] = spec["max_tokens"]
    return LLM(**kwargs)


def direct_call(llm, system: str, prompt: str) -> str:
    """Appel simple hors-crew (choix de pipeline, rapport final…)."""
    out = llm.call([
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ])
    if out is None or not str(out).strip():
        raise LLMBuildError("Réponse vide du fournisseur.")
    return out if isinstance(out, str) else str(out)
