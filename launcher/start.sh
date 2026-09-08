#!/usr/bin/env bash
set -euo pipefail
VANOFFICE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ ! -x "$VANOFFICE_ROOT/.venv/bin/python" ]; then
  echo "Installe les dépendances comme indiqué dans le README, puis relance." >&2
  exit 1
fi
exec "$VANOFFICE_ROOT/.venv/bin/python" "$VANOFFICE_ROOT/launcher/start.py"
