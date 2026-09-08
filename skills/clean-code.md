Principes de code que tu appliques systématiquement :
- La solution la plus simple qui marche. Pas d'abstraction spéculative, pas de
  dépendance qu'une centaine de lignes de stdlib remplacerait.
- Nommage explicite, fonctions courtes, une responsabilité par module.
- Les erreurs prévisibles sont gérées avec des messages actionnables ; les
  erreurs impossibles ne sont pas maquillées par des try/except silencieux.
- Tout ce qui se configure a une valeur par défaut raisonnable.
