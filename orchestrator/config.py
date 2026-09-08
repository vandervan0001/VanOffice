from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from orchestrator.storage import atomic_write

DEFAULT_CONFIG_FILE = "config.yaml"


def data_files(directory: Path, pattern: str, recursive: bool = False) -> list[Path]:
    """Les fichiers de données d'un dossier, triés, sans les parasites.

    Écarte tout fichier commençant par un point — en pratique les
    **AppleDouble** `._agent.md` que macOS sème sur les volumes non-HFS
    (exFAT, NTFS, partages réseau, SSD externes). Ce sont des forks binaires
    que `glob("*.md")` ramasse et qui font lever n'importe quel lecteur UTF-8.

    Le cas est nominal, pas exotique : le dépôt vit sur un SSD externe chez son
    auteur. Et comme ces fichiers ne sont jamais suivis par git, le bug est
    invisible en CI et ne frappe QUE la machine du propriétaire — le roster
    devient vide et la plateforme n'affiche plus un seul agent.
    """
    entries = directory.rglob(pattern) if recursive else directory.glob(pattern)
    return sorted(p for p in entries if not p.name.startswith(".")
                  and not p.is_symlink() and p.resolve().is_relative_to(directory.resolve()))


@dataclass
class Config:
    root: Path
    default_provider: str = "anthropic"
    default_pipeline: str = "product-full"
    default_tier: str = ""
    stage_retries: int = 1
    providers: dict = field(default_factory=dict)
    tiers: dict = field(default_factory=dict)
    paths: dict = field(default_factory=dict)
    operator: dict = field(default_factory=dict)

    def resolve_tier(self, name: str | None) -> tuple[str | None, str | None]:
        """(provider, model) du palier `name` — (None, None) si inconnu."""
        spec = self.tiers.get(name or "")
        if not isinstance(spec, dict):
            return None, None
        return spec.get("provider"), spec.get("model")

    @property
    def vault_dir(self) -> Path:
        return self.root / self.paths.get("vault", "vault")

    @property
    def agents_dir(self) -> Path:
        return self.root / self.paths.get("agents", "agents")

    @property
    def pipelines_dir(self) -> Path:
        return self.root / self.paths.get("pipelines", "pipelines")

    @property
    def skills_dir(self) -> Path:
        return self.root / self.paths.get("skills", "skills")

    @property
    def operator_provider(self) -> str:
        return self.operator.get("provider", "claude-code-propose")

    @property
    def operator_pipeline(self) -> str:
        return self.operator.get("pipeline", "repo-edit")

    @property
    def operator_enabled(self) -> bool:
        # bloc `operator:` absent (ou vide) de config.yaml → False, et donc
        # aucune branche opérateur n'est prise nulle part dans le moteur.
        return bool(self.operator)


def load_config(root: Path | None = None) -> Config:
    root = (root or Path.cwd()).resolve()
    path = root / DEFAULT_CONFIG_FILE
    data = {}
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("config.yaml doit contenir un objet YAML.")
    local_path = root / "config.local.yaml"
    if local_path.exists():
        local = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
        if not isinstance(local, dict):
            raise ValueError("config.local.yaml doit contenir un objet YAML.")
        data.update(local)
    for key in ("providers", "paths", "tiers"):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f"{key} doit contenir un objet YAML.")
    providers = data.get("providers", {})
    for name, spec in providers.items():
        if not isinstance(spec, dict):
            raise ValueError(f"providers.{name} doit contenir un objet YAML.")
        for key in ("command", "workspace_command", "model_args"):
            if key in spec and (not isinstance(spec[key], list) or not spec[key]
                                or not all(isinstance(arg, str) for arg in spec[key])):
                raise ValueError(f"providers.{name}.{key} doit être une liste de textes.")
    retries = data.get("stage_retries", 1)
    if isinstance(retries, bool) or not isinstance(retries, int) or not 0 <= retries <= 3:
        raise ValueError("stage_retries doit être un entier entre 0 et 3.")
    return Config(
        root=root,
        default_provider=data.get("default_provider", "anthropic"),
        default_pipeline=data.get("default_pipeline", "product-full"),
        default_tier=data.get("default_tier", ""),
        stage_retries=retries,
        tiers=data.get("tiers", {}) if isinstance(data.get("tiers"), dict) else {},
        providers=data.get("providers", {}),
        paths=data.get("paths", {}),
        operator=data.get("operator", {}) if isinstance(data.get("operator"), dict) else {},
    )


def select_provider(config: Config, provider: str) -> Config:
    """Un choix utilisateur remplace aussi les paliers de l'ancien fournisseur."""
    if provider not in config.providers or provider == config.operator_provider:
        raise ValueError("Fournisseur inconnu ou réservé au mode opérateur.")
    path = config.root / "config.local.yaml"
    local = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(local, dict):
        local = {}
    local.update(default_provider=provider, default_tier="", tiers={})
    atomic_write(path, yaml.safe_dump(local, allow_unicode=True, sort_keys=False))
    return load_config(config.root)
