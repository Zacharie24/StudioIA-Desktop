# Modèles PhotoCraft — Zach Prod

Les modèles automatiques de Studio IA sont originaux et sont générés dans
`modules/thumbnail/photocraft.py`. Ils peuvent être utilisés commercialement
dans les vidéos Zach Prod : aucune maquette PSD tierce n'est intégrée au dépôt.

Chaque nouvelle miniature crée :

- `thumbnail.png` : image prête pour YouTube ;
- `thumbnail/photocraft/thumbnail_template.svg` : source vectorielle ouvrable
  dans PhotoCraft ;
- `thumbnail/photocraft/thumbnail.photocraft.json` : texte, zones et calques
  documentés.

## Sources externes à utiliser avec prudence

- [SketchValley](https://sketchvalley.com/free-templates/youtube-thumbnail/)
  annonce ses modèles comme libres pour un usage personnel et commercial. Ils
  sont surtout utiles comme inspiration ou comme SVG à importer manuellement.
- Les modèles PSD Envato, Creative Fabrica, Freepik, Behance et autres ne sont
  pas automatiquement inclus : leurs licences, images et polices diffèrent
  selon chaque élément. Conserver la preuve de licence avant de les employer.

PhotoCraft ouvre des PSD/PSB et SVG, et possède un CLI/une interface de
commandes. Avant d'automatiser un modèle externe, le tester manuellement dans
PhotoCraft puis l'ajouter avec sa licence et ses polices dans ce dossier.

## Installation locale

Sur cet ordinateur, PhotoCraft est compilé depuis son dépôt source officiel et
installé localement dans `tools/photocraft/`. Ce dossier est volontairement
ignoré par Git : les exécutables sont des artefacts de construction, pas du
code du projet. Studio IA détecte d'abord cette copie locale, puis une
installation système éventuelle de PhotoCraft.
