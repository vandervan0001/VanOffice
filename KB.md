# Règles issues des bugs corrigés

- **Borner la découverte des tests au dossier `tests/`.** Après une mission réelle, pytest ramassait aussi les tests créés par l’agent dans `output/` : huit tests supplémentaires s’exécutaient au milieu de la suite du studio. Tester les livrables séparément empêche le code généré de se faire passer pour les vérifications du moteur.

- **Un verdict QA négatif doit bloquer la livraison**, y compris après épuisement des corrections ou désactivation du relecteur. Le moteur poursuivait auparavant les étapes aval puis marquait la mission terminée malgré le NO-GO. Une mission réelle a aussi révélé un « GO avec réserves » avec quatre tests rouges : ce verdict doit lui aussi déclencher les corrections.
- **Le rapport final appartient à la transaction de mission.** Une panne de fournisseur à cette étape laissait auparavant le projet « en cours » définitivement. Conserver les notes, écrire la cause et signaler l’échec.
- **Vérifier les fichiers, pas seulement le résumé de l’agent.** Une réponse textuelle et un fournisseur API sans outils peuvent annoncer une implémentation sans rien créer. Les missions avec workspace exigent des outils de fichiers et au moins un fichier exportable.
- **Changer de fournisseur doit aussi supprimer les paliers de l’ancien.** Le choix de Codex pouvait rester invisible aux étapes, encore épinglées à Claude par le palier par défaut.
- **Passer les prompts par stdin.** Le cumul des notes d’étapes dépassait la longueur des arguments système ; les exemples JSON/CSS doivent également rester intacts lors du remplacement des paramètres.
- **Ne jamais tronquer une décomposition de travail.** Garder huit lots sur vingt supprimait douze pans de la mission. Un découpage trop grand doit déclencher un repli couvrant la mission entière.
- **Toute exportation et lecture de note vérifie les liens symboliques.** Un nom de fichier dans le bon dossier peut pointer hors du vault. Garder un fichier témoin exporté dans les tests pour éviter un faux succès sur une liste vide.
- **Les temporaires d’écriture atomique sont uniques.** Un nom temporaire partagé par deux requêtes peut être déplacé ou effacé par la mauvaise écriture. Les dossiers de mission se créent eux aussi exclusivement, sans séquence « exists puis mkdir ».
- **Le chat ne se reconstruit jamais au rythme du polling.** Cela détruit la saisie en cours. Les autres vues conservent la position de lecture et les notes ouvertes pendant leurs rafraîchissements.
- **Une exécution et un agent sont deux identités distinctes.** Une escouade peut lancer deux instances du même agent ; les regrouper par nom en cachait une. Utiliser le run_id et vérifier que le processus est encore vivant.
- **Tester les fonctions de rendu réellement utilisées.** Les tests d’API ne voient ni un écran blanc ni un lien de téléchargement oublié. Conserver les cas vide, erreur, données hostiles et département recruté.
- **Un lancement vérifie l’identité du serveur déjà présent.** Un port qui répond peut appartenir à une autre application ou à une autre copie de VanOffice. Le lanceur compare l’identité de l’espace de travail avant d’ouvrir le navigateur.
