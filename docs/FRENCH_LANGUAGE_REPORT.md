# French Language Validation Chain — Rapport

Chaîne de validation de la langue française implémentée dans `modules/lang/`,
utilisée par le Prayer Engine (prières longues) et les Shorts.

## 1. État des correcteurs existants (audit)

| Module | Chemin | État |
|---|---|---|
| `spelling_corrector` | `modules/brain/spelling_corrector.py` | **Câblé** — fautes FR + mots anglais→FR + expressions |
| `web_research` | `modules/brain/web_research.py` | **Câblé** (recherche réelle) |
| `style_pasteur` | `modules/brain/style_pasteur.py` | **Câblé** (style prière) |
| `filter_text` | `modules/brain/filter_text.py` | **Câblé** (aval, nettoyage) |
| `grammar_check` (LanguageTool) | `modules/brain/grammar_check.py` | **Non câblé** — nécessite Java (absent sur cette machine) |
| `check_repetitions` | `modules/brain/check_repetitions.py` | **Non câblé** — remplacé par `modules/prayer/similarity.py` |
| `clean_intro` | `modules/brain/clean_intro.py` | **Non câblé** — remplacé par `naturalness._phrases_suppr_intro_ia` |
| `verify_duration` | `modules/brain/verify_duration.py` | **Non câblé** — remplacé par `critic._score_duree` |

## 2. Nouveau package `modules/lang/`

- **`protect_refs.py`** — protège les références bibliques (« Psaume 23:4 », « Jean 3:16 »)
  et les balises SSML pendant toute correction, via des jetons neutres `##P0##`
  réinjectés en fin. Un correcteur qui ajouterait des espaces autour du deux-points
  (« Psaume 23 : 4 ») ne peut plus casser une référence lue par la TTS.
- **`french_language.py`** — `FrenchLanguageEngine` :
  1. protection refs/SSML → 2. orthographe + anglais→FR (`spelling_corrector`)
     → 3. grammaire heuristique ciblée → 4. restauration.
  API : `corriger(texte) -> str`, `verifier(texte) -> {erreurs, correct, texte_corrige}`.
- **`french_critic.py`** — `FrenchGrammarCritic` : sortie JSON pour le PrayerCritic :
  `critiquer(texte) -> {note, confiance, detail, erreurs}`.

### Règles de grammaire heuristique (déterministes, sans LLM)

| Règle | Détecte | Corrige |
|---|---|---|
| A | « je te pries / je te donnes » (verbe -es après « je ») | retire le « s » |
| B | « tu me protège / tu me garde » (verbe -e après « tu ») | ajoute un « s » |
| C | « vous me protège » (verbe -e après « vous ») | termine par « ez », **avec bascule d'accent** (protège → **protégez**, jamais « protègez ») |
| D | indicatif après déclencheur de subjonctif (« afin que je peux ») | « afin que je puisse / veuille / doive / fasse » |

Zéro faux positif assumé : la règle C laisse intacts les verbes accentués inconnus
(mieux vaut ne pas corriger que corriger faux).

### LangageTool

`language_tool_python` est installé mais **nécessite un JRE** (`No java install
detected`). LanguageTool est donc **inactif** ; la confiance du critic grammatical
reste à **0.6** (heuristique) → la grammaire n'est **jamais bloquante**
(« révisions ciblées »). Si un JRE est installé un jour, passer
`prayer_engine.grammaire_languagetool: true` active LanguageTool (confiance 1.0).

## 3. Protection des références bibliques — validation

```
« Psaume 23:4, Jean 3:16 et Romains 5:3-5. <break time="500ms"/> » → 4 jetons
protégés, restaurables à l'identique. Aucune correction ne les modifie.
```

## 4. Auto-vérification (16 questions du cahier des charges, Partie B)

1. Correcteurs audités ? **Oui** (tableau §1).
2. `FrenchLanguageEngine` créé ? **Oui** (`corriger` + `verifier`).
3. LanguageTool évalué ? **Oui** — inopérant sans Java ; repli heuristique confiance 0.6.
4. `FrenchGrammarCritic` JSON ? **Oui** (`{note, confiance, detail, erreurs}`).
5. Seuils de confiance ? **Oui** — 0.6 heuristique, 1.0 LanguageTool, 0.4 non-applicable.
6. Références bibliques protégées ? **Oui** (`protect_refs`).
7. Balises SSML protégées ? **Oui** (même mécanisme).
8. Suite de tests grammaire (mots hors dictionnaire) ? **Oui** (`temp/_test_lang.py`).
9. Tests de contexte ? **Oui** (règles A–D validées sur phrases réelles).
10. Non-régression prayer ? **Oui** (`_test_writer`, `_test_critic`, `_test_pregenerate_engine`).
11. Texte propre inchangé ? **Oui** (assert « propre == propre »).
12. Fausse erreur éliminée ? **Oui** — les auto-mappings no-op (« paix »→« paix »)
    sont filtrés dans le package lang.
13. Intégration PrayerCritic ? **Oui** — `_score_grammaire` appelle `FrenchGrammarCritic`.
14. Intégration writer ? **Oui** — `writer._corriger_fr` appelle `FrenchLanguageEngine`.
15. Intégration shorts ? **Oui** — passe `FrenchLanguageEngine.corriger` si `prayer_engine.enabled`.
16. Rapport final ? **Oui** (ce document).

## 5. Fichiers créés / modifiés

- `modules/lang/__init__.py`, `protect_refs.py`, `french_language.py`, `french_critic.py` — **nouveaux**
- `modules/prayer/writer.py`, `critic.py` — utilisent désormais le package (déjà câblés)
- `modules/shorts/generate_shorts.py` — passe FrenchLanguageEngine (si activé)
- `config.json` — bloc `prayer_engine` (`grammaire_languagetool: false`)
