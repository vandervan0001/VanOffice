# Contribuer à VanOffice

Décrivez le problème rencontré, le résultat attendu et un exemple permettant de le reproduire. Retirez les clés, conversations et chemins personnels des logs partagés.

Le projet utilise Python 3.12/3.13 et du JavaScript sans framework. Le nom du paquet Python reste `orchestrator` pour conserver la compatibilité des commandes. Le produit et le dépôt s’appellent VanOffice.

Lisez `CONTEXT.md` et `KB.md`, créez un environnement Python puis installez `requirements-dev.txt`. Node.js 22 est nécessaire aux tests du frontend. Lancez `python -m pytest -q` avant une proposition de modification. Une modification visuelle exige aussi une vérification dans un navigateur, sur bureau et mobile.

Les tests doivent fonctionner sans clé API et sans fournisseur payant. Les appels réels aux modèles se font séparément, sur un projet jetable. N’utilisez pas un dépôt client ou des variables de production pour faire passer un test.

Gardez les définitions des agents et les pipelines lisibles. Une option de pipeline doit être validée par le chargeur et exercée par un test. Conservez les notices des ressources tierces. N’ajoutez pas le vault, les sorties des agents ou les réglages locaux dans un commit.

Pour actualiser les dépendances avec uv :

```sh
uv pip compile requirements.in --universal --python-version 3.12 -o requirements.txt
uv pip compile requirements-dev.in --universal --python-version 3.12 -o requirements-dev.txt
```

Vérifiez ensuite l’installation dans un environnement neuf, puis la suite complète. Un changement de version de CLI demande aussi une mission réelle avant d’annoncer sa compatibilité.
