# Polices embarquées

Les trois familles sont sous **SIL Open Font License 1.1** (OFL), qui autorise
explicitement la redistribution, y compris embarquée dans un logiciel.

| Famille | Auteurs | Source |
|---|---|---|
| Newsreader | Production Type | https://fonts.google.com/specimen/Newsreader |
| Hanken Grotesk | Alfredo Marco Pradil | https://fonts.google.com/specimen/Hanken+Grotesk |
| JetBrains Mono | JetBrains | https://fonts.google.com/specimen/JetBrains+Mono |

Texte de la licence : https://openfontlicense.org/

## Pourquoi ces fichiers sont ici

La plateforme est un outil **localhost**. Charger les polices depuis
`fonts.googleapis.com` avait deux coûts : hors-ligne la typographie tombait sur
`system-ui` (la maquette perdait son identité), et chaque ouverture signalait
l'usage de son propriétaire à un tiers.

## Ce qui est embarqué, et pas plus

Seules les graisses que le CSS utilise réellement, en `latin` + `latin-ext` :

- **Newsreader** 300 normal + 300 italique (`h1.serif`, `.kpi .kv`, `.cursor .cv`,
  `.brand`, `.sect-head h2`)
- **Hanken Grotesk** 400 + 500 (corps de texte, `.callout b`)
- **JetBrains Mono** 400 + 500 (tout le monospace, `.btn`)

L'URL Google d'origine demandait aussi Newsreader 400 et Hanken 600/700 : aucun
n'est utilisé.

Hanken Grotesk et JetBrains Mono sont **variables** : un seul fichier sert leurs
deux graisses. Les dédoublonner par empreinte a économisé 95 Ko.

**Total : 8 fichiers, 287 Ko.**

## Les remettre à jour

```sh
curl -A "<un UA de navigateur récent>" \
  "https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,300;1,6..72,300&family=Hanken+Grotesk:wght@400;500&family=JetBrains+Mono:wght@400;500&display=swap"
```

Puis ne garder que les blocs `latin` et `latin-ext`, télécharger les `.woff2`,
dédoublonner par empreinte, et régénérer `fonts.css`.
