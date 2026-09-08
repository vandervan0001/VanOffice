# Architecture de VanOffice

Lire aussi `KB.md` avant de modifier le moteur, la persistance ou le rendu.

## Exécution

`orchestrator/cli.py` charge la configuration depuis le dossier courant. `server.py` sert les fichiers du frontend et des routes JSON avec le serveur HTTP de la bibliothèque standard. Le serveur reste utilisable sans importer le moteur CrewAI au démarrage.

`core.py` choisit un pipeline, prépare une équipe (`casting.py`), crée un projet dans le vault, puis exécute ses étapes. `_MissionRunner` traite les groupes parallèles, les panels de QA, les lots de développement et les boucles de correction. Le plafond de concurrence appartient à chaque mission.

`llm.py` adapte un CLI à `BaseLLM` ou construit un fournisseur API. Les prompts CLI passent par stdin. Les étapes avec workspace exigent un fournisseur disposant d’outils de fichiers. Le système ne confond pas une réponse textuelle avec un fichier créé.

## État

`vault.py` conserve les notes Markdown et leurs métadonnées YAML. `storage.py` remplace les fichiers par écriture atomique, avec un temporaire unique. Les flux d’activité et le chat utilisent l’ajout en fin de fichier. `derive.py` reconstitue la progression depuis les notes et l’activité ; il ne crée pas de données de démonstration.

`deliverables.py` inventorie les fichiers exportables et construit un ZIP sans exécuter le code des livrables. Le serveur ne sert pas les projets générés comme pages de même origine que le studio.

## Interface

`design/orchestrator-dashboard/` contient du HTML, CSS et JavaScript sans build. `data.js` accède aux API. `views.js` rend les vues. `html.js` échappe les interpolations ; `md.js` rend le sous-ensemble Markdown autorisé. `app.js` gère la navigation, les formulaires et les rafraîchissements. Le chat et les réglages ne sont pas reconstruits par le polling. Le village conserve ses nœuds pendant l’animation et libère sa boucle en quittant la vue.

## Routes principales

- `GET /api/health`, `/api/settings`, `/api/config`, `/api/roster`, `/api/team`, `/api/pipelines`
- `GET /api/projets`, `/api/projet/<slug>`, `/api/export/<slug>`
- `GET /api/activity`, `/api/chat`, `/api/logbook/<department>`
- `POST /api/missions`, `/api/chat`, `/api/team`, `/api/settings`
- `GET /api/portfolio`, `/api/recherche?q=...`

Le serveur valide Host, origine des écritures, Content-Type JSON, taille des messages et confinement des chemins. Les fichiers de configuration contenant des commandes sont des fichiers locaux de confiance ; ils ne sont pas modifiables arbitrairement via les API.

## Extension

Une définition d’agent est un Markdown avec frontmatter dans `agents/`. Un pipeline est un YAML dans `pipelines/`, avec `stages` et éventuellement `loops`. Le nom du fichier fait autorité. Toute nouvelle option exige une validation explicite et un test d’exécution.

Le mode opérateur est indépendant des missions de création. Ses verrous dans `operator.py`, `operator_sandbox.py` et `_stage_llm` doivent rester prioritaires sur les choix de l’agent ou du casting. Voir `docs/operator.md`.
