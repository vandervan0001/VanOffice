#!/usr/bin/env bash
# Crée un raccourci qui pointe sur le dépôt, sans remplacer un fichier existant.
set -euo pipefail
VANOFFICE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VANOFFICE_SHORTCUT="$HOME/Desktop/VanOffice.command"
if [ -e "$VANOFFICE_SHORTCUT" ]; then
  echo "Le raccourci $VANOFFICE_SHORTCUT existe déjà ; il est conservé." >&2
  exit 1
fi
# printf %q protège aussi les espaces, quotes et substitutions dans le chemin.
(set -o noclobber; printf '#!/usr/bin/env bash\nexec bash %q\n' "$VANOFFICE_ROOT/launcher/start.sh" > "$VANOFFICE_SHORTCUT")
chmod +x "$VANOFFICE_SHORTCUT"
echo "Raccourci créé : $VANOFFICE_SHORTCUT"
