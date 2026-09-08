# Dépôts existants : mode opérateur

Ce mode avancé est distinct de la création d’un projet dans `output/`. Il exige macOS, `sandbox-exec`, Git et Claude Code connecté. Le dashboard affiche le Portfolio en lecture seule. L’édition d’un dépôt se lance uniquement en CLI avec `--repo`.

Créez un `portfolio.yaml` local, ignoré par Git :

```yaml
repos:
  - name: mon-app
    path: /chemin/absolu/vers/mon-app
    role: Application personnelle
```

```sh
python -m orchestrator portfolio
python -m orchestrator run "Corrige le défaut décrit dans ce brief" --repo mon-app
```

Le moteur vérifie la cible puis crée un worktree jetable. Il force le pipeline `repo-edit` et le fournisseur `claude-code-propose`, quels que soient le modèle épinglé par un agent ou les décisions du casting. L’agent peut lire et modifier les fichiers autorisés. Il ne reçoit pas d’outil Bash ; il ne peut pas installer, exécuter des tests ou pousser du code par ce mode.

Le profil système confine les écritures au worktree et bloque des emplacements de secrets connus. L’environnement est réduit à une liste explicite. Si le confinement requis est absent, la mission refuse de démarrer. Les sorties sont filtrées avant leur stockage et les fichiers susceptibles de s’exécuter lors d’une installation ou d’un commit sont signalés.

Ces contrôles ne rendent pas le diff automatiquement sûr. Examinez les changements, exécutez les tests dans un environnement approprié et décidez vous-même du commit, du push et du déploiement. Le mode n’intègre ni ne publie les modifications. Son rapport peut donc décrire une proposition non exécutée.

Pour voir les worktrees conservés :

```sh
python -m orchestrator worktree gc
```

Cette commande liste sans supprimer. L’option `--yes` demande le nettoyage effectif après les contrôles du moteur. Conservez les worktrees contenant un travail que vous voulez récupérer.
