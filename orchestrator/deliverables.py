"""Inventaire et export des fichiers produits, sans exécuter leur contenu."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

EXCLUDED = {"node_modules", ".git", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".cache"}
MAX_EXPORT_BYTES = 50 * 1024 * 1024


def source_files(root: Path) -> list[Path]:
    import os
    files = []
    if not root.is_dir() or root.is_symlink():
        return files
    base = root.resolve()
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if name not in EXCLUDED and not name.startswith(".")
                   and not (Path(directory) / name).is_symlink()]
        for name in sorted(names):
            path = Path(directory) / name
            if name.startswith(".") and name not in {".gitignore", ".env.example"}:
                continue
            if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"} or name in {"credentials.json", "auth.json"}:
                continue
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(base):
                files.append(path)
    return sorted(files)


def inventory(root: Path) -> list[dict]:
    return [{"path": str(path.relative_to(root)), "bytes": path.stat().st_size}
            for path in source_files(root)]


def archive(project: Path, workspace: Path) -> bytes:
    selected = [(f, f"source/{f.relative_to(workspace)}") for f in source_files(workspace)]
    selected += [(f, f"notes/{f.name}") for f in source_files(project) if f.parent == project and f.suffix == ".md"]
    if not selected:
        raise ValueError("Aucun livrable disponible.")
    if sum(f.stat().st_size for f, _ in selected) > MAX_EXPORT_BYTES:
        raise ValueError("Archive supérieure à 50 Mo. Récupère les fichiers depuis le dossier output sur cet ordinateur.")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for file, name in selected:
            bundle.write(file, name)
    return output.getvalue()
