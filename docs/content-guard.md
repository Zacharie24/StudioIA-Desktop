# Content Intent Guard — Garde-fou de contenu

> **PRAYER MODE = IMMERSION DANS LA PRIÈRE.**
> Toute sortie du cadre (contenu méta, référence à la génération, à l'IA, à la
> vidéo, à la chaîne, à la série, à l'audience, description du produit, appel à
> l'action…) doit être **détectée, corrigée ou rejetée avant le TTS**.

## Pipeline de validation

```
GENERATION → CONTENT INTENT CHECK → META CHECK → AUDIENCE CHECK
→ PRAYER PURITY CHECK → REWRITE IF NECESSARY → CONTENT CHECK AGAIN
→ GRAMMAR CHECK → NATURALNESS CHECK → FINAL VALIDATION → TTS
```

## Les 14 catégories détectées

| Catégorie | Exemples |
|---|---|
| `META_GENERATION` | « généré automatiquement », « produit par une IA » |
| `AI_REFERENCE` | « intelligence artificielle », « IA », « algorithme » |
| `VIDEO_REFERENCE` | « cette vidéo », « dans cette vidéo », « regarde la vidéo » |
| `CHANNEL_REFERENCE` | « notre chaîne », « abonne-toi » |
| `SERIES_REFERENCE` | « série de vidéos », « prochaine vidéo », « épisode » |
| `AUDIENCE_REFERENCE` | « des gens comme toi », « les spectateurs » |
| `PRESENTATION` | « aujourd'hui nous allons voir », « je vais te présenter » |
| `CONTENT_EXPLANATION` | « ce que nous abordons ici », « un moyen puissant de » |
| `SCRIPT_REFERENCE` | « ce script », « le texte généré » |
| `PROCESS_REFERENCE` | « application qui génère », « le processus » |
| `SELF_REFERENCE` | « je suis une IA », « moi qui te parle » |
| `PRAYER_DESCRIPTION` | « je te partage une prière », « ceci est une prière » |
| `FUTURE_EPISODE_REFERENCE` | « prochainement », « dans la prochaine vidéo » |
| `CALL_TO_ACTION` | « abonne-toi », « laisse un like », « partage » |

## Score `prayer_purity` (0–100)

100 = immersion totale. Chaque occurrence détectée déduit un poids selon la
sévérité de la catégorie (de 15 pour une présentation à 40 pour une mention de
génération automatique), avec une pénalité de répétition. Une prière est
**acceptée** si elle n'a aucune violation bloquante **et** que son score est
≥ `MIN_PRAYER_PURITY` (défaut 85).

## Tolérance aux faux positifs

Une phrase de **vie réelle** (« Seigneur, tu connais les vidéos que je
regarde ») est légitime. Elle est détectée mais marquée **incertaine**
(confiance capée) → jamais supprimée, simplement **signalée au critic**.

## Réécriture

La réécriture supprime la **structure méta** (pas seulement les mots) :
reformulation complète en prière directe, naturelle et intemporelle
(ex. « Seigneur, aujourd'hui nous te confions… »). Elle est **bornée** par
`MAX_CONTENT_REWRITE_ATTEMPTS` (défaut 2) — pas de boucle infinie ; au-delà,
le texte est accepté avec warning et le **critic tranche**.

## Validation finale LLM

Une passe LLM **unique** par vidéo (sur la prière assemblée, ~3-4 min sur
Ollama) rend une note `purete`, un verdict `ACCEPTED`/`REJECTED` et les raisons.
Elle tranche les cas que les règles déterministes ne peuvent pas qualifier.
Désactivable avec `llm_final_validation: false`.

## Logs

```
[CONTENT-GUARD] Status: REJECTED / Category: VIDEO_REFERENCE / Confidence: 0.90 / Reason: "dans cette vidéo" / Action: rewrite
[CONTENT-GUARD] Status: ACCEPTED / purete 94 / Action: proceed
```

## Configuration (`config.json` → `prayer_engine.content_guard`)

```json
"content_guard": {
  "enabled": true,
  "CONTENT_MODE": "strict",
  "META_CONTENT_ENABLED": false,
  "AI_REFERENCE_BLOCKED": true,
  "VIDEO_REFERENCE_BLOCKED": true,
  "AUDIENCE_REFERENCE_BLOCKED": true,
  "CHANNEL_REFERENCE_BLOCKED": true,
  "SERIES_REFERENCE_BLOCKED": true,
  "CALL_TO_ACTION_BLOCKED": true,
  "MAX_CONTENT_REWRITE_ATTEMPTS": 2,
  "MIN_PRAYER_PURITY": 85,
  "llm_final_validation": true
}
```

## Branchements

- **Moteur prière** : `modules/prayer/writer.py` (par chapitre), `critic.py`
  (dimension de pureté), `engine.py` (validation LLM finale pré-TTS).
- **Chemin classique** : `modules/brain/generate_script.py`.
- **Shorts** : `modules/shorts/generate_shorts.py`.

## Auto-test

```bash
python -m modules.prayer.content_guard --self-test
```
