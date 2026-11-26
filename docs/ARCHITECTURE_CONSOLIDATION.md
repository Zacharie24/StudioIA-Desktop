# Consolidation contrôlée — StudioIA

Ce document évite de réintroduire des outils parallèles lors de futurs ajouts.

## Chemins canoniques

| Besoin | Composant à utiliser |
|---|---|
| Pipeline vidéo | `modules.automation.pipeline.PipelineAutomation` |
| Entrées web manuelles | `modules.edition.web_edition` |
| Miniatures Shorts et longues | `modules.thumbnail.unified_thumbnail.creer_thumbnail` |
| Ancien appel miniature longue | `thumbnail_builder` est uniquement un adaptateur vers `unified_thumbnail` |
| Contrat éditorial (prière, récit, faits) | `modules.content.intent_guard` |
| Pureté et contraintes propres aux prières | `modules.prayer.content_guard` |
| Audit YouTube / bibliothèque | `modules.youtube_analyzer.channel_audit` / `youtube_library` |
| Planification | `modules.automation.scheduler` |

## Compatibilité conservée

`modules.brain.intent_guard` est désormais une façade vers
`modules.content.intent_guard`; il ne contient plus de règles divergentes.

## Éléments hérités non branchés

Les fichiers suivants ne doivent pas être utilisés dans les nouveaux flux :

- `modules/thumbnail/thumbnail_standalone.py`
- `modules/thumbnail/thumbnail_standalone_gui.py`
- `modules/thumbnail/thumbnail_editor.py`
- `modules/thumbnail/gimp_export.py`
- `modules/brain/grammar_check.py`
- `modules/automation/pipeline_factory.py`

Ils sont conservés temporairement pour récupération. Leur retrait physique ne
doit intervenir qu'après un test de génération Short et longue, reprise,
miniature, programmation et upload sur une copie de projet.
