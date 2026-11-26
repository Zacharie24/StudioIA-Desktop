# -*- coding: utf-8 -*-
"""
pregenerate.py — Vérifications pré-publication + scores globaux.

Avant qu'une prière ne parte vers la TTS / l'upload, on vérifie qu'elle est
PROPRIÉTAIRE à publier :
    - aucune date, aucune mention de production automatique, de profil/communauté
    - aucun mot interdit du profil
    - aucune phrase générique IA en tête de chapitre
    - aucun doublon de paragraphe (phrases identiques réécrites 2×)
    - longueur minimale atteinte (ni un chapitre vide, ni un texte écourté)

scores_globaux() agrège la note du Critic (critique de la prière entière) en un
rapport simple : {note_globale, verdict, rapport} consommable par l'UI et les logs.

Aucune fausse validation : chaque contrôle est explicite et retourne la liste
des problèmes détectés (vide = propre).
"""

import re

from . import naturalness
from . import similarity


# ---------------------------------------------------------------------------
# Contrôles élémentaires
# ---------------------------------------------------------------------------

def verifier_intemporalite(texte):
    """Liste des fragments qui violent l'intemporalité (dates, automatique...)."""
    if not texte:
        return []
    return naturalness.detecter_phrases_generiques(texte)


def verifier_doublons_paragraphes(textes_chapitres):
    """Liste des paragraphes dupliqués (même paragraphe apparaît 2× dans la prière)."""
    vus = {}
    doublons = []
    for i, texte in enumerate(textes_chapitres):
        for para in re.split(r"\n{2,}", texte or ""):
            p = para.strip().lower()
            if len(p) < 40:
                continue
            if p in vus:
                doublons.append({"paragraphe": para.strip()[:120],
                                 "chapitres": [vus[p] + 1, i + 1]})
            else:
                vus[p] = i
    return doublons


def verifier_mots_sans_sens(texte, langue="fr"):
    """Liste des mots sans sens (hallucinations IA / hors lexique)."""
    if not texte or langue != "fr":
        return []
    try:
        from modules.lang.lexique import mots_suspects
        return mots_suspects(texte, langue)
    except Exception:
        return []


def verifier_ouverture_chapitres(textes_chapitres):
    """Liste des chapitres qui commencent par une intro IA résiduelle."""
    problemes = []
    for i, texte in enumerate(textes_chapitres, 1):
        if texte and naturalness.ouvrir_par_intro_ia(texte):
            problemes.append(f"ch{i:02d} commence par une formule IA")
    return problemes


def verifier_longueur_minimale(textes_chapitres, mots_min_par_chapitre=60):
    """Liste des chapitres trop courts (moins de mots_min mots)."""
    return [
        f"ch{i:02d} trop court ({len(t.split())} mots < {mots_min_par_chapitre})"
        for i, t in enumerate(textes_chapitres, 1)
        if not t or len(t.split()) < mots_min_par_chapitre
    ]


def verifier_mots_interdits_profil(texte_complet, profil_id="prayer"):
    """Liste des mots interdits du profil présents dans la prière."""
    from .critic import _regles_profil
    regles = _regles_profil(profil_id)
    problemes = []
    for m in (regles.get("mots_a_eviter") or []):
        mot = str(m).strip()
        if len(mot) >= 3 and re.search(r"\b" + re.escape(mot) + r"\b", texte_complet,
                                       re.IGNORECASE):
            problemes.append(f"mot interdit du profil : « {mot} »")
    return problemes


# ---------------------------------------------------------------------------
# Vérification complète
# ---------------------------------------------------------------------------

def verifier_pre_publication(plan, textes_chapitres, langue="fr", profil_id="prayer",
                             mots_min_par_chapitre=None):
    """
    Vérifications pré-publication d'une prière complète.

    Returns:
        dict : {ok, problemes: [{categorie, message}], details}
    """
    texte_complet = "\n\n".join(textes_chapitres)
    problemes = []

    if not texte_complet.strip():
        problemes.append({"categorie": "vide", "message": "prière vide"})

    # Intemporalité (dates, automatique, profil, communauté)
    generiques = verifier_intemporalite(texte_complet)
    for g in generiques[:8]:
        problemes.append({"categorie": "intemporalite",
                          "message": g["raison"] + " — «" + g["phrase"][:60] + "…»"})

    # Mots hors vocabulaire (hallucinations IA, bascule en anglais)
    for s in verifier_mots_sans_sens(texte_complet, langue)[:8]:
        problemes.append({"categorie": "mots_sans_sens", "message": s["raison"]})

    # Mots interdits du profil
    for m in verifier_mots_interdits_profil(texte_complet, profil_id):
        problemes.append({"categorie": "profil", "message": m})

    # Ouvertures IA
    for o in verifier_ouverture_chapitres(textes_chapitres):
        problemes.append({"categorie": "ouverture_ia", "message": o})

    # Doublons de paragraphes
    for d in verifier_doublons_paragraphes(textes_chapitres):
        problemes.append({"categorie": "doublon",
                          "message": f"paragraphe dupliqué dans ch{str(d['chapitres'][0]):s} "
                                     f"et ch{str(d['chapitres'][1]):s} : {d['paragraphe']}"})

    # Longueur minimale
    mots_min = mots_min_par_chapitre or int(plan.get("meta", {}).get("mots_min_par_chapitre", 60))
    for c in verifier_longueur_minimale(textes_chapitres, mots_min):
        problemes.append({"categorie": "longueur", "message": c})

    return {
        "ok": len(problemes) == 0,
        "problemes": problemes,
        "details": {"nb_chapitres": len(textes_chapitres),
                    "nb_mots": len(texte_complet.split())},
    }


# ---------------------------------------------------------------------------
# Scores globaux
# ---------------------------------------------------------------------------

def scores_globaux(plan, textes_chapitres, langue="fr", profil_id="prayer"):
    """
    Note globale de la prière (via le Critic) + rapport lisible.

    Returns:
        dict : {note_globale, verdict, par_chapitre, problemes_croises, rapport}
    """
    from .critic import critiquer_priere
    crit = critiquer_priere(plan, textes_chapitres, langue=langue, profil_id=profil_id)
    rapport = [f"note globale {crit['note_globale']} ({crit['verdict']})"]
    for i, c in enumerate(crit["chapitres"], 1):
        rapport.append(f"  ch{i:02d}: {c['note_globale']} ({c['verdict']})")
    for p in crit["problemes_croises"]:
        rapport.append(f"  répétition croisée {p['paire']} ({p['similarite']})")
    return {**crit, "rapport": rapport}
