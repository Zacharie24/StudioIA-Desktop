# Audit du moteur de génération de prières — StudioIA v2

> Document d'audit avant refonte (mission `update.txt` — phase « Audit uniquement »).
> Copie isolée : `C:\StudioIA-Desktop-v2` — l'original `C:\StudioIA-Desktop` n'est PAS modifié.
> Date : 2026-08-10.

---

## 1. Architecture actuelle du traitement linguistique

### 1.1 Points d'entrée (qui appelle quoi)

| Déclencheur | Fonction | Chaîne exécutée |
|---|---|---|
| Web `POST /api/automation/run` | `executer_pipeline()` (`modules/automation/pipeline.py`) | analyse → décision → **production** → video → upload |
| Web `POST /api/programmation/start` | `programmation.py` (détaché, subprocess) | shorts + longues sur la semaine |
| Web `POST /api/projets/completer` | `completer.completer_tous_projets()` | reprise des projets en panne |
| Web `/api/shorts/*` | `web_edition.generer_shorts_via_web()` | plan → scripts → audio → video shorts |
| CLI `generate_script.py <projet>` | `generate_script.main()` | plan → chapitres (longue) |
| CLI `generate_shorts.py <sujet\|projet>` | `generate_shorts.main()` | shorts interactif |

### 1.2 Chaîne textuelle d'une VIDÉO LONGUE (`generate_script.main()`)

```
project.json (sujet, langue, type_contenu, directives, meta.duree_cible)
   → calculer_nb_chapitres(duree)        # 5/8/15/20/25 selon la durée
   → calculer_mots_par_chapitre()        # ~130 mots/min × 1.2
   → providers (config: plan/chapitre = local|huggingface|online)
   → MODE LOCAL :
        generer_plan() via get_prompt_plan()   → JSON {"chapitres": [titres]}
              ↳ sauvegardé dans plan.json (reprise après coupure)
        pour chaque chapitre :
           generer_chapitre() via get_prompt_chapitre()
              ↳ web_research : si config.web_research=true et priere
                   → recherche Wikipedia « prière chrétienne {titre} bible »
                   → injectée comme « INFORMATIONS BIBLIQUES VÉRIFIÉES »
              ↳ corriger_chapitre(texte)      # spelling_corrector
           → écrit chapters/chNN.txt
   → script.txt (concaténation)
   → project.json (etapes script/chapitres = termine)
puis pipeline.phase_production() :
   → filter_text.main()   # dédoublonnage, bégaiement, mots complexes, patterns interdits
```

### 1.3 Chaîne d'un SHORT (`generate_shorts.main()` / `programmation.generer_un_short`)

```
sujet (+ contexte_commentaires YouTube si programmation)
   → generer_plan_shorts() via LLM     → JSON {"shorts": [titres]}
   → pour chaque short :
        generer_script_short() via LLM   (règles_humain + consigne_langue + style_pasteur)
           ↳ corriger_texte(script)      # spelling_corrector
        nettoyer_intro_ia(script)         # intros type « Dans ce short... »
        generer_audio_short() → wav (XTTS/Edge)
        generer_srt_for_short() → srt
        choisir_image() → image
        creer_video_short() → mp4
        generer_thumbnail_short() → png
        generer_mlt_for_short() → projet Shotcut
```

### 1.4 Programmation hebdomadaire (`programmation.py`)

- Config `programmation` : jours, shorts_par_jour, heures_publication, longs_par_semaine,
  heure_long, jour_long, source_sujets (auto/liste), type_contenu, durees, tts_voix,
  utiliser_commentaires.
- Boucle résumable (état `data/logs/programmation_state.json`) : pour chaque slot,
  `choisir_sujet()` (auto → `content_planner.suggerer_contenu()` avec audit de la chaîne ;
  liste → suivant de `liste_sujets`), génération (short → fonctions generate_shorts ;
  long → `generate_script.main` + `filter_text.main`), upload avec `publish_at`
  (`upload_video(..., publish_at)` → vidéo `private` + `publishAt`).
- `charger_contexte_commentaires()` (comment_analyzer) injecté dans les prompts de short.

### 1.5 Couche LLM (tronc commun)

- `modules/llm.py` : `appeler_llm(prompt, modele=None, temperature, max_tokens, timeout)`
  (Ollama `/api/generate`, fallback OmniRoute) et `appeler_chat_llm(...)` (Ollama `/api/chat`).
- `core/ollama.py` : `OLLAMA_BASE = http://{host}:11434`, priorité de modèles
  `["qwen2.5:7b","mistral:latest","qwen2.5-coder:3b","qwen2.5:latest"]`,
  `choisir_meilleur_modele()`.
- Config effective (v2) : `fournisseur_llm=ollama`, `fournisseur_llm_modele=mistral`,
  `ia_model=qwen2`, `web_research=true`, `verification_enabled=true`.

---

## 2. Corrections linguistiques DÉJÀ présentes (inventaire)

| Module | État | Ce qu'il fait | Où il est branché |
|---|---|---|---|
| `modules/brain/spelling_corrector.py` | **branché** | `supprimer_balises_ia()` (dates, « généré automatiquement », profil/communauté), `CORRECTIONS` (fautes FR), `MOTS_ANGLAIS_EN_FR` (anglais religieux → FR), `CORRECTIONS_EXPRESSIONS` (multi-mots avant mots isolés) | `generate_script.py` (corriger_chapitre après chaque chapitre), `generate_shorts.py` (corriger_texte) |
| `modules/brain/web_research.py` | **branché** | recherche Wikipedia/Google, fallback local si pas d'internet, `enrichir_prompt_avec_recherche` | `generate_script.py` (plan + chapitres si `web_research=true`) |
| `modules/brain/filter_text.py` | **branché** | dédoublonnage de phrases (>0.7 similarité), bégaiement (`Dieu Dieu`), paragraphes dupliqués, mots complexes (`mots_a_eviter`+`mots_de_remplacement`), patterns interdits, interdits des directives | `pipeline.py`, `programmation.py`, `web_edition.py`, `completer.py` |
| `modules/brain/style_pasteur.py` | **branché** | posture de pasteur, intro immersive, répétition guidée, outro de bénédiction ; tirage déterministe par graine (sujet) | `generate_script.py` (bloc_style_pasteur_long), `generate_shorts.py` (bloc_style_pasteur) |
| `modules/brain/grammar_check.py` | **NON branché** | correction grammaticale via LanguageTool (language-tool-python, ~200 Mo) | — |
| `modules/brain/check_repetitions.py` | **NON branché** | détection de répétitions internes (≥0.6) et entre chapitres (≥0.4) | — |
| `modules/brain/clean_intro.py` | **NON branché** | retire « Voici le chapitre N sur N », « Ce chapitre... », `[...]` | — |
| `modules/brain/verify_duration.py` | **NON branché** | vérifie les mots/chapitre vs cible, complète les chapitres trop courts via LLM | — |
| `modules/learning/correction_memory.py` | **partiel** | enregistre les corrections (original vs corrigé) ; **lecture seule** pour stats | stats affichées (web + diagnostic) ; jamais relu pour générer |
| `modules/learning/learning_engine.py` | **partiel** | analyse LLM des corrections pour proposer des règles | rapport d'apprentissage affiché ; propositions jamais appliquées |

> Le champ `verification_enabled` de config.json n'agit QUE sur l'audio
> (vérification de similarité de voix dans `audio_cleanup.py`) et sur `build_video.py` —
> AUCUN lien avec la qualité du texte.

---

## 3. Interactions entre les modules

```
LLM (modules/llm.py)
 ├── generate_script.py ── style_pasteur_long ── spelling_corrector (corriger_chapitre)
 │        └─ web_research (Wikipedia) ── filter_text (après, via pipeline)
 └── generate_shorts.py ── style_pasteur ── spelling_corrector (corriger_texte)
         └─ nettoyer_intro_ia (local au short)
```

- **Ordre de correction** : `corriger_chapitre` (dictionnaire FR + balises IA) est appliqué
  juste après la génération de chaque chapitre ; `filter_text` (dédoublonnage etc.) est
  appliqué en aval par le pipeline/programmation/completer.
- **Le correcteur grammatical réel (LanguageTool) n'est jamais invoqué** : seuls des
  correcteurs « dictionnaire » (listes finies) tournent en production.

---

## 4. Conflits potentiels

1. **`spelling_corrector` vs `filter_text`** : les deux touchent le texte. `spelling_corrector`
   réécrit des mots ; `filter_text` supprime des phrases. Un ordre changeant (selon le chemin
   d'appel) peut donner des résultats différents pour le même chapitre.
2. **`check_repetitions` vs `filter_text`** : `filter_text.supprimer_phrases_dupliquees` ne
   compare que phrase-à-phrase adjacente (seuil 0.7) ; `check_repetitions` (inutilisé) détecte
   les répétitions globales (seuil 0.4-0.6). Les deux n'ont pas la même définition de « répétition ».
3. **`clean_intro` vs `supprimer_balises_ia`** : chevauchement — les deux retirent des intros IA.
   `clean_intro` (inutilisé) n'a pas les protections des références bibliques que possède
   `supprimer_balises_ia` (dates avec année exigée, etc.).
4. **`verify_duration` (inutilisé) vs `generate_script`** : `generate_script` utilise
   `130 mots/min × 1.2` ; `verify_duration` utilise `130 × 1.1`. Deux facteurs différents pour
   le même objectif → résultats incohérents s'ils étaient tous deux activés.
5. **`grammar_check` (LanguageTool) vs `spelling_corrector`** : LanguageTool réécrit sans
   connaître les règles du profil ni les références bibliques ; s'il était branché naïvement,
   il pourrait casser `Psaume 23:4` ou réintroduire un mot autorisé par le profil.
6. **Ordre plan.json vs web_research** : le plan réutilisé depuis `plan.json` (reprise) ne
   re-joue pas la recherche web ; les chapitres générés peuvent donc diverger du run interrompu.

---

## 5. Fonctionnalités MANQUANTES (vs update.txt)

### Moteur de prières (29 phases)
- ❌ `PrayerPlanner` structuré (plan JSON riche : architecture, versets, sections) — actuellement
  le plan est juste une liste de titres.
- ❌ 15 architectures de prière — aucune notion d'architecture.
- ❌ Recherche internet RÉELLE — actuellement snippets Wikipedia bruts.
- ❌ `NaturalnessEngine` / détecteur de phrases génériques en runtime.
- ❌ Mémoire des prières passées (anti-redite entre vidéos) — `correction_memory` est
  lecture seule pour stats.
- ❌ Détection de similarité avec REJET réel — pas de garde-fou sur plan.json/chapitres
  comparés aux vidéos déjà produites.
- ❌ `Prayer Critic` + boucle de réécriture (`MAX_REVISIONS`).
- ❌ Scores de qualité globaux (durée, répétitions, naturel, orthographe).
- ❌ Variation des ouvertures/clôtures (partiel : style_pasteur varie, mais pas de
  variation des phrases d'ouverture/clôture dédiée).
- ❌ Moteur de prosodie (rythme des phrases).
- ❌ Vérifications pré-publication (before upload).
- ❌ Mode `--test-prayer`, mode debug.
- ❌ Config `PLANNER_MODEL` / `WRITER_MODEL` / `CRITIC_MODEL` — un seul modèle
  (`mistral`) pour tout.
- ❌ Économie de ressources / erreurs « sans fausse validation ».
- ❌ Auto-évaluation des 16 questions.

### Chaîne de validation linguistique française (31 sections)
- ❌ `FrenchLanguageEngine` (moteur unifié de langue française).
- ❌ Évaluation de l'intégration LanguageTool (grammar_check existe mais inutilisé, aucune
  évaluation).
- ❌ `FrenchGrammarCritic` avec sortie JSON + seuils de confiance.
- ❌ Protection des références bibliques / balises SSML dans la correction grammaticale
  (seul `spelling_corrector` protège partiellement).
- ❌ Suite de tests de grammaire avec mots inconnus, tests de contexte, non-régression.
- ❌ Rapport final détaillé.

---

## 6. Solution proposée

**Approche : créer un nouveau moteur « Prayer Generation Engine » en couches, branché sur
l'existant sans rien casser, dans la copie v2 uniquement.**

```
[Planner]          PrayerPlanner : plan JSON riche (architecture, sections, versets, durée)
   │                 · 15 architectures de prière (louange, confession, intercession, ...)
   │                 · choix du modèle via PLANNER_MODEL
[Research]         Injection de recherche réelle (Wikipedia + fallback local + sources fiables)
[Writer]           génération chapitre par chapitre (WRITER_MODEL)
   │                 · NaturalnessEngine : détecte les phrases génériques IA
   │                 · Mémoire des prières passées (anti-redite) via data/learning
   │                 · Similarité → REJET + régénération (max MAX_REVISIONS)
[Critic]           PrayerCritic : score JSON (orthographe, grammaire, naturel, répétitions,
   │                 respect profil) + seuils de confiance
[Final]            Vérifications pré-publication + scores globaux + variation ouverture/clôture

[Langue FR]        FrenchLanguageEngine :
   │                 · moteur unifié (spelling_corrector existant enrichi + règles profil)
   │                 · FrenchGrammarCritic (LanguageTool évalué + seuils)
   │                 · protection références bibliques & SSML avant correction
   │                 · suite de tests (inconnus, contexte, non-régression)
[Tests]            --test-prayer, mode debug, --dry-run, suite de tests grammaire
```

**Règles d'implémentation**
1. Ne rien casser : l'existant (pipeline, programmation, generate_script, generate_shorts)
   reste l'épine dorsale ; le nouveau moteur est appelé à la place de la génération de plan
   et de chapitre, avec **repli automatique** sur l'ancien chemin si le nouveau échoue.
2. Modèles configurables : `PLANNER_MODEL`, `WRITER_MODEL`, `CRITIC_MODEL` (défaut `mistral`).
3. Chaque nouvelle brique est indépendante et testable (`--test-prayer`, suite pytest).
4. Rien n'est publié : pas de push git depuis ce PC (contrainte utilisateur).
5. Le correcteur français protège les références bibliques (`Psaume 23:4`) et les balises
   SSML avant toute réécriture.

---

## 7. Fichiers à MODIFIER

| Fichier (v2) | Modification |
|---|---|
| `modules/brain/generate_script.py` | intégrer PrayerPlanner + Writer + Critic ; appeler le moteur au lieu de `generer_plan`/`generer_chapitre` ; garder le repli |
| `modules/brain/generate_shorts.py` | brancher NaturalnessEngine + Critic sur les scripts de short |
| `modules/brain/spelling_corrector.py` | enrichir (mots inconnus, contexte, protection SSML/réfs bibliques) |
| `config.json` / `config.local.json` | bloc `prayer_engine` (PLANNER_MODEL, WRITER_MODEL, CRITIC_MODEL, MAX_REVISIONS, architectures, seuils) |
| `modules/automation/programmation.py` | utiliser le nouveau moteur pour les longues ; rapporter les scores |
| `core/profiles/*` (profil prayer) | nouvelles règles/structures d'architecture dans le profil |
| `requirements.txt` | optionnel : ajouter libs de test (si non présentes) |
| `.gitignore` | rien (déjà ok) |

---

## 8. Fichiers à CRÉER

| Fichier (v2) | Rôle |
|---|---|
| `modules/prayer/planner.py` | PrayerPlanner : plan JSON riche + 15 architectures |
| `modules/prayer/architectures.py` | les 15 architectures de prière (définitions + prompts) |
| `modules/prayer/writer.py` | génération de chapitre avec NaturalnessEngine + mémoire + similarité/rejet |
| `modules/prayer/naturalness.py` | détecteur de phrases génériques IA |
| `modules/prayer/critic.py` | PrayerCritic : scores JSON + seuils de confiance + boucle de réécriture |
| `modules/prayer/memory.py` | mémoire des prières passées (lecture/écriture `data/learning/prayers.json`) |
| `modules/prayer/similarity.py` | similarité sémantique/lexicale entre textes (plan, chapitres, prières passées) |
| `modules/prayer/prosody.py` | moteur de prosodie (rythme, longueur de phrases) |
| `modules/prayer/engine.py` | façade `generer_priere(...)` orchestrant planner→writer→critic→final |
| `modules/prayer/pregenerate.py` | vérifications pré-publication + scores globaux |
| `modules/lang/french_language.py` | FrenchLanguageEngine (moteur unifié) |
| `modules/lang/french_critic.py` | FrenchGrammarCritic (LanguageTool évalué + seuils JSON) |
| `modules/lang/protect_refs.py` | protection références bibliques & SSML |
| `docs/PRAYER_ENGINE_AUDIT.md` | ce document |
| `docs/FRENCH_LANGUAGE_REPORT.md` | rapport final de la chaîne FR (évaluation LanguageTool) |
| `tests/test_prayer_engine.py` | suite de tests moteur (--test-prayer) |
| `tests/test_french_language.py` | suite de tests grammaire FR (mots inconnus, contexte, non-régression) |

---

## 9. Dépendances nécessaires

| Dépendance | État actuel | Usage | Risque |
|---|---|---|---|
| `language-tool-python` | déjà dans `requirements.txt` | FrenchGrammarCritic (évaluation) | ~200 Mo au 1er usage + Java ; à garder OPTIONNEL |
| Ollama + `mistral` | présent | PLANNER/WRITER/CRITIC (fallback) | CPU lent (~2 mots/s) — critic/rewrite à limiter |
| `difflib` / similarité | stdlib | similarity.py (rejet) | aucune |
| `rapidfuzz` (option) | absent | similarité rapide (optionnelle) | léger ; à ajouter seulement si utile |
| `pytest` | ? | tests | à ajouter si absent |
| Internet (Wikipedia) | dispo | research.py réelle | fallback local déjà prévu |
| XTTS / Edge | présent | TTS (inchangé) | — |

---

## Verdict

Le système existant est **fonctionnel et robuste** (reprise après coupure, replis multiples,
touches humaines), mais sa qualité linguistique repose sur des **correcteurs dictionnaire
finis** et **aucun garde-fou de similarité/mémoire** : chaque prière est générée sans
conscience des précédentes, sans critique ni réécriture, avec un seul modèle et des
règles de profil appliquées uniquement par prompt. Les briques `grammar_check`,
`check_repetitions`, `clean_intro`, `verify_duration` existent mais ne sont **jamais
appelées** (code mort qui peut être réactivé ou remplacé par le nouveau moteur).
