# -*- coding: utf-8 -*-
"""
critic.py — PrayerCritic : évalue une prière (JSON + seuils de confiance) et
déclenche des réécritures CIBLÉES sur les seuls seuils critiques.

Le Critic note chaque dimension sur 0..1 et produit un JSON exploitable :
    {
      "orthographe": {"note": 0.92, "confiance": 1.0, "detail": "2 erreurs"},
      "grammaire":   {...},
      "naturel":     {...},
      "repetitions": {...},
      "prosodie":    {...},
      "respect_profil": {...},
      "duree":       {...},
      "note_globale": 0.88,
      "verdict": "pass" | "revoir",
      "problemes": [ {categorie, message, severite} ]
    }

Règles de décision (décision utilisateur : « révisions ciblées ») :
  - une réécriture n'est déclenchée que si un SEUIL CRITIQUE est franchi :
      orthographe < 0.80  OU  naturel < 0.60  OU  repetition interne > 0.5
      OU  mot interdit du profil présent  OU  phrase générique/dates présentes
  - prosodie / duree / grammaire non bloquantes → signalées, jamais régénérées
    (économie CPU sur Ollama).

Confiance : chaque note porte une confiance 0..1. Un correcteur grammatical
réel (LanguageTool) absent → note.grammaire avec confiance faible (0.4) : le
verdict ne s'appuie jamais sur une dimension à faible confiance.
"""

import os
import re
import sys

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

from . import naturalness
from . import prosody
from . import similarity


# ---------------------------------------------------------------------------
# Règles du profil (mots à éviter, patterns interdits)
# ---------------------------------------------------------------------------

def _regles_profil(profil_id="prayer"):
    """Retourne {mots_a_eviter, phrases_interdites_patterns, regles_generales}."""
    try:
        from core.profiles.profile_manager import get_manager
        profil = get_manager().charger(profil_id) or get_manager().charger_profil_actif()
        if not profil:
            return {"mots_a_eviter": [], "phrases_interdites_patterns": [], "regles_generales": []}
        rules = profil.get("rules", {}) or {}
        return {
            "mots_a_eviter": rules.get("mots_a_eviter", []) or [],
            "phrases_interdites_patterns": rules.get("phrases_interdites_patterns", []) or [],
            "regles_generales": rules.get("regles_generales", []) or [],
        }
    except Exception:
        return {"mots_a_eviter": [], "phrases_interdites_patterns": [], "regles_generales": []}


# ---------------------------------------------------------------------------
# Scores individuels
# ---------------------------------------------------------------------------

def _score_orthographe(texte, langue="fr"):
    """0..1 — corrections nécessaires (spelling_corrector) + mots hors lexique."""
    if langue != "fr" or not texte:
        return {"note": 1.0, "confiance": 0.4, "detail": "non applicable"}
    try:
        sys.path.insert(0, str(paths.MODULES_DIR / "brain"))
        from spelling_corrector import verifier_chapitre
        res = verifier_chapitre(texte)
        erreurs = res.get("erreurs", []) or []
        # Mots hors vocabulaire (hallucinations IA, bascule en anglais) :
        # un SEUL mot sans sens compte comme 5 fautes connues, pour qu'une
        # hallucination fasse tomber la note sous 0.80 et déclenche la
        # réécriture ciblée (voir critiquer_chapitre).
        mots_sans_sens = []
        try:
            from modules.lang.lexique import mots_suspects
            mots_sans_sens = mots_suspects(texte, langue)
        except Exception:
            pass
        poids = len(erreurs) + 5 * len(mots_sans_sens)
        note = max(0.0, 1.0 - min(1.0, poids / 20.0))
        return {"note": round(note, 3), "confiance": 1.0,
                "detail": f"{len(erreurs)} erreur(s) + {len(mots_sans_sens)} mot(s) sans sens",
                "mots_sans_sens": mots_sans_sens}
    except Exception as e:
        return {"note": 0.5, "confiance": 0.3, "detail": f"correcteur indisponible ({e})"}


def _score_grammaire(texte, langue="fr"):
    """
    0..1 — FrenchGrammarCritic si disponible (task lang), sinon heuristique basse
    confiance. Jamais bloquant : confiance faible si aucun vrai correcteur.
    """
    if langue != "fr" or not texte:
        return {"note": 1.0, "confiance": 0.4, "detail": "non applicable"}
    try:
        from modules.lang.french_critic import FrenchGrammarCritic
        c = FrenchGrammarCritic()
        r = c.critiquer(texte)
        return {"note": r.get("note", 0.5), "confiance": r.get("confiance", 1.0),
                "detail": r.get("detail", ""), "erreurs": r.get("erreurs", [])}
    except Exception:
        return {"note": 0.7, "confiance": 0.4,
                "detail": "correcteur grammatical réel indisponible (heuristique)"}


def _score_naturel(texte):
    if not texte:
        return {"note": 0.0, "confiance": 1.0, "detail": "texte vide"}
    note = naturalness.score_naturalite(texte)
    generiques = naturalness.detecter_phrases_generiques(texte)
    return {"note": note, "confiance": 1.0,
            "detail": f"{len(generiques)} phrase(s) générique(s)" if generiques else "aucun signal IA"}


def _score_repetitions_internes(texte):
    """0..1 — répétitions internes (phrases trop similaires entre elles)."""
    if not texte:
        return {"note": 0.0, "confiance": 1.0, "detail": "texte vide"}
    phrases = [p for p in naturalness._phrases(texte) if len(p.split()) > 3]
    paires = 0
    redondantes = 0
    for i in range(len(phrases)):
        for j in range(i + 1, min(i + 6, len(phrases))):  # fenêtre de 6 phrases
            paires += 1
            s = similarity.similarite_lexicale(phrases[i], phrases[j])
            if s >= 0.72:
                redondantes += 1
    note = 1.0 - (redondantes / max(1, paires))
    return {"note": round(note, 3), "confiance": 1.0,
            "detail": f"{redondantes} paire(s) redondante(s) / {paires}"}


def _score_prosodie(texte):
    m = prosody.analyser_prosodie(texte)
    note = prosody.score_prosodie(texte)
    return {"note": note, "confiance": 1.0,
            "detail": f"{m['nb_phrases']} phrases, moyenne {m['longueur_moyenne']} mots"}


def _score_respect_profil(texte, regles):
    """
    0..1 — respect des règles du profil (mots à éviter, patterns interdits).

    Attention aux faux positifs : une prière dit naturellement « je » très
    souvent. Les patterns interdits du profil (« je .* je .* je ») sont donc
    appliqués PHRASE par PHRASE — une répétition dans une même phrase est un
    vrai défaut ; à l'échelle d'un chapitre entier, c'est normal.
    """
    problemes = []
    mots = regles.get("mots_a_eviter", []) or []
    patterns = regles.get("phrases_interdites_patterns", []) or []

    for m in mots:
        if not m:
            continue
        mot = m.strip()  # certains mots du profil finissent par un espace (« saint »)
        if len(mot) < 3:
            continue
        if re.search(r"\b" + re.escape(mot) + r"\b", texte, re.IGNORECASE):
            problemes.append(f"mot interdit du profil : « {mot} »")

    phrases = [p.strip() for p in re.split(r"(?<=[.!?…])\s+|\n+", texte) if p.strip()]
    for pat in patterns:
        try:
            re.compile(pat, re.IGNORECASE)
        except Exception:
            continue
        for ph in phrases:
            try:
                if re.search(pat, ph, re.IGNORECASE):
                    problemes.append(f"pattern interdit du profil : {pat}")
                    break
            except Exception:
                continue

    note = max(0.0, 1.0 - 0.4 * len(problemes))
    return {"note": round(note, 3), "confiance": 1.0,
            "detail": "; ".join(problemes) if problemes else "profil respecté",
            "problemes": problemes}


def _score_purete(texte, langue="fr"):
    """
    0..1 — Content Intent Guard : immersion dans la prière (prayer_purity).

    Une violation BLOQUANTE (contenu méta : IA, vidéo, chaîne, série, audience,
    description du produit...) est critique (déclenche « revoir »). Une pureté
    faible SANS violation est signalée en non-critique (le guard a déjà réécrit
    pendant la génération ; ici on rapporte la note sans régénérer).
    """
    if not texte:
        return {"note": 0.0, "confiance": 1.0, "detail": "texte vide", "purete": 0,
                "violations": []}
    try:
        from modules.prayer.content_guard import verifier_texte
        res = verifier_texte(texte, langue)
        purete = int(res.get("purete", 100))
        violations = res.get("violations", [])
        detail = "; ".join(
            f"{v['categorie']} ({v['confiance']:.2f})" for v in violations[:5]
        ) if violations else f"purete {purete}/100"
        return {"note": round(purete / 100.0, 3), "confiance": 1.0,
                "detail": detail, "purete": purete, "violations": violations}
    except Exception as e:
        return {"note": 1.0, "confiance": 0.3,
                "detail": f"guard indisponible ({e})", "purete": 100, "violations": []}


def _score_duree(texte, mots_cible):
    """0..1 — proche de la cible de mots (ni trop court, ni trop long)."""
    if not mots_cible:
        return {"note": 1.0, "confiance": 0.5, "detail": "pas de cible"}
    nb = len(texte.split())
    if nb == 0:
        return {"note": 0.0, "confiance": 1.0, "detail": "texte vide"}
    ratio = nb / mots_cible
    if 0.8 <= ratio <= 1.2:
        note = 1.0
    elif ratio < 0.8:
        note = max(0.0, ratio / 0.8)
    else:
        note = max(0.0, 1.2 / ratio)
    return {"note": round(note, 3), "confiance": 1.0,
            "detail": f"{nb} mots (cible {mots_cible})"}


# ---------------------------------------------------------------------------
# Critiques
# ---------------------------------------------------------------------------

def critiquer_chapitre(texte, chapitre=None, langue="fr", profil_id="prayer",
                       mots_cible=None):
    """
    Critique UN chapitre. Returns dict JSON (cf. docstring).
    """
    regles = _regles_profil(profil_id)
    s_ortho = _score_orthographe(texte, langue)
    s_gram = _score_grammaire(texte, langue)
    s_nat = _score_naturel(texte)
    s_rep = _score_repetitions_internes(texte)
    s_pro = _score_prosodie(texte)
    s_resp = _score_respect_profil(texte, regles)
    s_dur = _score_duree(texte, mots_cible)
    s_pur = _score_purete(texte, langue)

    problemes = []
    if s_ortho["note"] < 0.80:
        problemes.append({"categorie": "orthographe", "severite": "critique",
                          "message": s_ortho["detail"]})
    for s in (s_ortho.get("mots_sans_sens") or [])[:5]:
        problemes.append({"categorie": "mots_sans_sens", "severite": "critique",
                          "message": s["raison"]})
    if s_nat["note"] < 0.60:
        problemes.append({"categorie": "naturel", "severite": "critique",
                          "message": s_nat["detail"]})
    if s_rep["note"] < 0.50:
        problemes.append({"categorie": "repetition", "severite": "critique",
                          "message": s_rep["detail"]})
    if s_resp["note"] < 1.0:
        for p in (s_resp.get("problemes") or []):
            problemes.append({"categorie": "respect_profil", "severite": "critique",
                              "message": p})
    if s_gram["note"] < 0.60 and s_gram["confiance"] >= 0.6:
        problemes.append({"categorie": "grammaire", "severite": "non_critique",
                          "message": s_gram["detail"]})
    if s_pro["note"] < 0.4:
        problemes.append({"categorie": "prosodie", "severite": "non_critique",
                          "message": s_pro["detail"]})
    if s_dur["note"] < 0.6:
        problemes.append({"categorie": "duree", "severite": "non_critique",
                          "message": s_dur["detail"]})
    # Content Intent Guard : une violation bloquante est critique (« revoir ») ;
    # une pureté faible SANS violation est simplement signalée (le writer a déjà
    # réécrit pendant la génération — pas de régénération en boucle ici).
    if s_pur.get("violations"):
        problemes.append({"categorie": "contenu_meta", "severite": "critique",
                          "message": s_pur["detail"]})
    elif s_pur.get("purete", 100) < 85:
        problemes.append({"categorie": "purete", "severite": "non_critique",
                          "message": s_pur["detail"]})

    poids = {"orthographe": 0.20, "naturel": 0.20, "repetitions": 0.10,
             "respect_profil": 0.10, "grammaire": 0.10, "prosodie": 0.05, "duree": 0.05,
             "purete": 0.20}
    note_globale = (
        s_ortho["note"] * poids["orthographe"]
        + s_nat["note"] * poids["naturel"]
        + s_rep["note"] * poids["repetitions"]
        + s_resp["note"] * poids["respect_profil"]
        + s_gram["note"] * poids["grammaire"]
        + s_pro["note"] * poids["prosodie"]
        + s_dur["note"] * poids["duree"]
        + s_pur["note"] * poids["purete"]
    )

    critiques = any(p["severite"] == "critique" for p in problemes)
    return {
        "orthographe": s_ortho, "grammaire": s_gram, "naturel": s_nat,
        "repetitions": s_rep, "prosodie": s_pro, "respect_profil": s_resp,
        "duree": s_dur, "purete": s_pur,
        "note_globale": round(note_globale, 3),
        "verdict": "revoir" if critiques else "pass",
        "problemes": problemes,
    }


def critiquer_priere(plan, textes_chapitres, langue="fr", profil_id="prayer"):
    """
    Critique une prière complète (tous les chapitres) + détecte les répétitions
    ENTRE chapitres (croisées).

    Returns:
        dict : {note_globale, verdict, chapitres: [critique...], problemes_croises}
    """
    mots_par_ch = None
    chapitres = plan.get("chapitres", [])
    critiques = []
    for i, texte in enumerate(textes_chapitres):
        mots_cible = None
        if plan.get("meta", {}).get("mots_cible"):
            mots_cible = plan["meta"]["mots_cible"]
        crit = critiquer_chapitre(texte, chapitre=(chapitres[i] if i < len(chapitres) else None),
                                  langue=langue, profil_id=profil_id, mots_cible=mots_cible)
        critiques.append(crit)

    # Répétitions croisées (chapitre vs chapitre)
    problemes_croises = []
    for i in range(len(textes_chapitres)):
        for j in range(i + 1, len(textes_chapitres)):
            s = similarity.similarite_lexicale(textes_chapitres[i], textes_chapitres[j])
            if s >= 0.45:
                problemes_croises.append({
                    "paire": f"ch{i+1:02d} ~ ch{j+1:02d}",
                    "similarite": round(s, 3),
                    "severite": "critique" if s >= 0.55 else "non_critique",
                })

    notes = [c["note_globale"] for c in critiques if c]
    note_globale = sum(notes) / len(notes) if notes else 0.0
    verdict = "revoir" if (any(c["verdict"] == "revoir" for c in critiques)
                           or any(p["severite"] == "critique" for p in problemes_croises)) else "pass"

    return {
        "note_globale": round(note_globale, 3),
        "verdict": verdict,
        "chapitres": critiques,
        "problemes_croises": problemes_croises,
    }


# ---------------------------------------------------------------------------
# Boucle de réécriture ciblée au niveau prière
# ---------------------------------------------------------------------------

def ameliorer_priere(plan, textes_chapitres, generer_callback, langue="fr",
                     profil_id="prayer", max_revisions=3):
    """
    Boucle de réécriture CIBLÉE au niveau de la prière entière :
      - critique la prière complète
      - pour chaque chapitre « revoir », régénère CE chapitre via generer_callback
        (au plus max_revisions passes ; on s'arrête dès que plus aucun critique)
      - les répétitions croisées critiques déclenchent la régénération du 2e chapitre

    Args:
        generer_callback(numero, texte_precedent) -> str  (régénère UN chapitre)

    Returns:
        dict : {textes, note_globale, verdict, revisions, rapport}
    """
    textes = list(textes_chapitres)
    revisions = 0
    rapport = []

    for _pass in range(max(1, max_revisions)):
        critique = critiquer_priere(plan, textes, langue, profil_id)
        revoir = [i for i, c in enumerate(critique["chapitres"])
                  if c.get("verdict") == "revoir"]
        # Ajouter les 2e éléments des paires croisées critiques
        for p in critique["problemes_croises"]:
            if p["severite"] == "critique":
                _, idx = p["paire"].split("~")
                i = int(idx.strip()[2:]) - 1
                if i not in revoir:
                    revoir.append(i)

        if not revoir:
            break

        for i in sorted(set(revoir)):
            precedent = textes[i - 1] if i > 0 else None
            nouveau = generer_callback(i + 1, precedent)
            if nouveau and nouveau.strip():
                textes[i] = nouveau
                revisions += 1
                rapport.append(f"réécriture ch{i+1:02d} (passe {_pass + 1})")

    final = critiquer_priere(plan, textes, langue, profil_id)
    return {
        "textes": textes,
        "note_globale": final["note_globale"],
        "verdict": final["verdict"],
        "revisions": revisions,
        "rapport": rapport,
        "critique_finale": final,
    }
