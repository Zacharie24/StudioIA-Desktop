# Prayer Generation Engine — Rapport d'implémentation

Moteur de génération de prières longues, créé en **copie isolée**
(`C:\StudioIA-Desktop-v2`), sans toucher à l'application d'origine.

## 1. Architecture

```
generate_script.py ──(type_contenu="priere" + prayer_engine.enabled)──▶ engine.generer_priere()
                                                                          │
  1. planner.construire_plan        → plan JSON (architecture 15 + sections + recherche)
  2. writer.generer_chapitre        → un chapitre par section (révisions ciblées)
  3. critic.ameliorer_priere        → boucle de réécriture au niveau PRIÈRE entière
  4. pregenerate.verifier_pre_publication → on ne publie que du PROPRIÉTAIRE
  5. memory.ajouter_priere          → archive anti-redite
          │
          ▼  ok=True → chapitres/ + script.txt + project.json (moteur=prayer_engine)
             ok=False → FALLBACK silencieux sur le chemin classique (aucune perte)
```

Tout échec LLM (Ollama éteint, modèle manquant, timeout) → `{"ok": False}` →
l'ancien chemin `generer_plan + generer_chapitre` reprend la main.

## 2. Modules créés (`modules/prayer/`)

| Module | Rôle |
|---|---|
| `architectures.py` | 15 architectures de prière (adoration…célébration), choix déterministe par sujet |
| `similarity.py` | similarité lexicale (Jaccard 0.6 + SequenceMatcher 0.4), seuils de rejet |
| `memory.py` | mémoire anti-redite (`data/learning/prayers.json`), archivage, statistiques |
| `naturalness.py` | NaturalnessEngine : phrases génériques IA, dates, score de naturalité, suppression d'intro IA |
| `prosody.py` | analyse + score prosodique (variabilité, phrases courtes/longues, ponctuation) |
| `planner.py` | PrayerPlanner : plan JSON, recherche réelle Wikipedia, rejet par similarité du plan |
| `writer.py` | Writer : prompt riche, ouverture/clôture variées, réécriture ciblée par chapitre |
| `critic.py` | PrayerCritic : 7 dimensions notées 0..1 + confiance, verdict, boucle ciblée |
| `pregenerate.py` | vérifications pré-publication + `scores_globaux()` |
| `engine.py` | façade `generer_priere()` + CLI (`--test-prayer`, `--dry-run`, `--duree`) |

## 3. « Révisions ciblées » (décision utilisateur)

Une réécriture n'est déclenchée que sur un **seuil critique** :

| Dimension | Seuil critique | Régénère ? |
|---|---|---|
| orthographe | note < 0.80 | **oui** |
| naturel (phrases génériques/dates) | note < 0.60 | **oui** |
| répétitions internes | note < 0.50 | **oui** |
| respect du profil (mot interdit) | 1 violation | **oui** |
| répétition croisée (chapitre ~ chapitre) | similarité ≥ 0.55 | **oui** (2e chapitre) |
| grammaire | note < 0.60 (conf ≥ 0.6) | non (signalé) |
| prosodie / durée | note < seuil | non (signalé) |

Économie CPU (Ollama ~2 mots/s) : on ne relance l'IA que si nécessaire.

## 4. Faux positifs corrigés (leçons)

- **Patterns du profil appliqués par PHRASE** : « je .* je .* je » à l'échelle d'un
  chapitre déclenchait à tort « revoir » sur tout texte naturel. Désormais par phrase.
- **Mots à éviter avec espace final** (« saint ») : `.strip()` avant match.
- **Auto-mappings no-op** (« paix »→« paix ») : filtrés dans le package lang.
- **Doublons de paragraphes** : `verifier_doublons_paragraphes()` dans pregenerate.

## 5. Configuration (`config.json` → `prayer_engine`)

```json
"prayer_engine": {
  "enabled": true,
  "planner_model": "", "writer_model": "", "critic_model": "",
  "recherche": null, "max_revisions": 3, "memoire_contexte": 5,
  "grammaire_languagetool": false,
  "bornes": {"chapitres_min": 2, "chapitres_max": 12},
  "seuils": {"orthographe": 0.80, "naturel": 0.60, "repetition": 0.50, "similarite_intra": 0.72,
             "similarite_croisee_critique": 0.55, "similarite_croisee_signal": 0.45,
             "titre_vs_titre": 0.80, "plan_contre_plan": 0.55,
             "chapitre_contre_chapitre": 0.45, "chapitre_contre_passe": 0.40}
}
```
`planner_model` / `writer_model` vides → modèle LLM global (`fournisseur_llm_modele`).
`recherche: null` → selon `web_research` (true ici → recherche Wikipedia injectée).

## 6. CLI

```
python -m modules.prayer.engine --test-prayer "La protection" --duree 3
python -m modules.prayer.engine --dry-run "La protection" --duree 5
python -m modules.prayer.engine "La confiance en Dieu" --duree 4 --directives "familiale"
```

## 7. Tests (dans `temp/`, gitignorés)

`_test_writer`, `_test_critic`, `_test_pregenerate_engine`, `_test_lang`, `_test_cablage`
— tous verts. Le test de câblage mocke le LLM et exécute réellement
`generate_script.main()` sur un projet prière : 3 chapitres écrits, script.txt,
project.json `moteur=prayer_engine`.

## 8. Auto-vérification (16 questions, Partie A)

1. Audit préalable ? **Oui** → `docs/PRAYER_ENGINE_AUDIT.md`.
2. PrayerPlanner + plan JSON ? **Oui**.
3. 15 architectures ? **Oui** (`architectures.choisir_architecture`, déterministe).
4. Recherche réelle ? **Oui** (Wikipedia via `planner.rechercher_theme`, tolérante).
5. NaturalnessEngine ? **Oui** (`naturalness`).
6. Détecteur phrases génériques ? **Oui** (FR + EN + dates).
7. Mémoire de prières ? **Oui** (`memory`, anti-redite, `data/learning/prayers.json`).
8. Détection similarité + rejet réel ? **Oui** (plan, chapitre, titre, passé).
9. Prayer Critic ? **Oui** (`critic`, 7 dimensions + confiance).
10. Boucle de réécriture ciblée ? **Oui** (`ameliorer_priere`, MAX_REVISIONS=3).
11. Scores globaux ? **Oui** (`pregenerate.scores_globaux`).
12. Ouverture/clôture variées ? **Oui** (`writer._ouvrir_par_style/_clore_par_style`).
13. Moteur prosodie ? **Oui** (`prosody`).
14. Vérifications pré-publication ? **Oui** (`pregenerate.verifier_pre_publication`).
15. Mode test + débogage ? **Oui** (`--test-prayer`, `--dry-run`).
16. Modèles PLANNER/WRITER/CRITIC configurables ? **Oui** (config `prayer_engine`).
    + économie de ressources (`max_revisions`, révisions ciblées), gestion d'erreurs
    (fallback `ok=False`), aucune fausse validation (chaque contrôle est explicite).
