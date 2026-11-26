# -*- coding: utf-8 -*-
"""
similarity.py — Détection de similarité avec REJET réel.

But : ne jamais produire deux prières qui se ressemblent, ni deux chapitres
d'une même prière qui rabâchent. Trois niveaux de similarité :

    similarite_lexicale(a, b)      -> 0..1  (Jaccard + SequenceMatcher)
    similarite_avec_liste(a, liste) -> (max, seuil_depasse)
    titre_trop_proche(titre, plan)  -> bool (rejet d'un titre dupliqué)

Seuils par défaut (règlables via config prayer_engine.similarite_seuils) :
    plan_contre_plan   : 0.55 — un plan rejeté s'il est trop proche d'un plan passé
    chapitre_contre_chapitre : 0.45 — un chapitre rejeté s'il répète un chapitre
    titre_vs_titre     : 0.80 — deux titres quasi identiques dans un plan
    chapitre_contre_passe : 0.40 — un chapitre rejeté s'il répète une prière passée

Ces seuils sont DES REJETS : on régénère, on n'accepte pas silencieusement.
"""

import re
from difflib import SequenceMatcher


def _mots(texte):
    """Tokens normalisés (minuscules, sans ponctuation ni mots vides ultra-communs)."""
    if not texte:
        return set()
    texte = texte.lower()
    texte = re.sub(r"[^\wÀ-ÿ'-]+", " ", texte, flags=re.UNICODE)
    tokens = texte.split()
    vides = {
        "le", "la", "les", "un", "une", "des", "de", "du", "au", "aux", "et",
        "ou", "il", "elle", "ils", "elles", "je", "tu", "nous", "vous", "on",
        "dans", "pour", "par", "sur", "avec", "que", "qui", "quoi", "dont",
        "est", "sont", "a", "avait", "ont", "pas", "ne", "plus", "mais", "car",
        "the", "and", "of", "to", "in", "is", "are", "for", "a", "an",
    }
    return {t for t in tokens if t not in vides and len(t) > 1}


def similarite_lexicale(a, b):
    """
    Similarité 0..1 entre deux textes = moyenne de :
      - Jaccard sur les ensembles de mots (contenu)
      - SequenceMatcher sur le texte normalisé (ordre)
    """
    if not a or not b:
        return 0.0
    ma, mb = _mots(a), _mots(b)
    if not ma and not mb:
        return 0.0
    if not ma or not mb:
        return 0.0
    inter = len(ma & mb)
    jaccard = inter / max(1, len(ma | mb))
    seq = SequenceMatcher(None, a.lower(), b.lower()).ratio()
    return round(0.6 * jaccard + 0.4 * seq, 4)


def similarite_avec_liste(texte, liste_textes):
    """
    Similarité maximale de `texte` avec chaque élément de `liste_textes`.

    Returns:
        (similarite_max, index, texte_plus_proche)
    """
    if not liste_textes:
        return 0.0, -1, None
    meilleur = (0.0, -1, None)
    for i, t in enumerate(liste_textes):
        if not t:
            continue
        s = similarite_lexicale(texte, t)
        if s > meilleur[0]:
            meilleur = (s, i, t)
    return meilleur


def titre_trop_proche(titre, titres_existants, seuil=0.80):
    """
    Rejette un titre si un titre déjà présent (dans le plan ou une prière
    passée) est trop proche.

    Returns:
        (bool, titre_plus_proche, score)
    """
    if not titres_existants:
        return False, None, 0.0
    s, _, t = similarite_avec_liste(titre, titres_existants)
    return (s >= seuil, t, s)


def plan_trop_proche(plan_titres, plans_passes, seuil=0.55):
    """
    Un plan (liste de titres de chapitres) est-il trop proche d'un plan passé ?
    On compare les titres entre eux (match maximal) et la moyenne globale.

    Returns:
        (bool, plan_passe, score)
    """
    if not plan_titres or not plans_passes:
        return False, None, 0.0
    meilleur_score = 0.0
    meilleur_plan = None
    for plan_passe in plans_passes:
        # similarité max titre-à-titre
        scores = []
        for t in plan_titres:
            s, _, _ = similarite_avec_liste(t, plan_passe)
            scores.append(s)
        if scores:
            score = sum(scores) / len(scores)
        else:
            score = 0.0
        if score > meilleur_score:
            meilleur_score = score
            meilleur_plan = plan_passe
    return (meilleur_score >= seuil, meilleur_plan, round(meilleur_score, 4))


def normaliser_paragraphes(texte):
    """Découpe un texte en « unités de comparaison » (phrases ou paragraphes)."""
    if not texte:
        return []
    return [p.strip() for p in re.split(r"(?<=[.!?…])\s+|\n{2,}", texte) if p.strip()]
