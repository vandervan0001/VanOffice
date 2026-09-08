# Assets du village — crédits & licences

Le village (`village.js`) rend ces images pixel-art. Ce sont des **assets**, pas
du code : servis en statique par le serveur Python stdlib, aucune dépendance
npm, aucun build — même statut que les polices `.woff2`.

## Origine

Repris du projet **[Agent-Quest](https://github.com/FulAppiOS/Agent-Quest)**
(Fulvio Scichilone, MIT), qui les organise sous `tiny-swords-cc0/`.

| Dossier | Contenu | Licence |
|---|---|---|
| `terrain/`, `char/`, `deco/` | pack **Tiny Swords** de **Pixel Frog** | **CC0 1.0** (domaine public) |
| `buildings/library, forge, tavern, tower, alchemist` | bâtiments custom d'Agent-Quest | **MIT** (Fulvio Scichilone) |
| `buildings/castle, house, construction` | Tiny Swords (Pixel Frog) | **CC0 1.0** |

- Tiny Swords : https://pixelfrog-assets.itch.io/tiny-swords — CC0, réutilisable
  y compris commercialement, sans attribution obligatoire (on crédite quand même).
- Agent-Quest : MIT — redistribution autorisée avec cette mention.

## Ce qui est embarqué (≈ 900 Ko)

- `terrain/grass.png` — tilemap d'herbe (on utilise la tuile pleine 1,1)
- `terrain/tree.png` — arbre (forêt)
- `char/pawn.png` — personnage (spritesheet 6×6 de 192 px ; rangée 0 = idle,
  animée pendant le déplacement)
- `buildings/*.png` — un type par département + `construction.png` (mission en
  cours = bâtiment en construction)
- `deco/*.png` — buissons, rochers

## Remplacer / étendre

Les chemins sont dans `village.js` (`ASSETS`). Pour re-télécharger depuis
Agent-Quest :
`raw.githubusercontent.com/FulAppiOS/Agent-Quest/HEAD/client/public/assets/themes/tiny-swords-cc0/<chemin>`

## Version et notices

Ces 17 images correspondent octet pour octet au thème `tiny-swords-cc0` d’Agent-Quest ; les empreintes et chemins amont sont dans `provenance.json`. Tiny Swords existe aussi dans une édition récente sous une autre licence : ces crédits concernent la version historique CC0, toujours proposée comme « TS_old version_CC0 Licensed » par Pixel Frog.

Le texte MIT d’Agent-Quest est fourni dans `AGENT-QUEST-LICENSE.txt`. La dédicace CC0 est consultable sur https://creativecommons.org/publicdomain/zero/1.0/.
