# -*- coding: utf-8 -*-
"""
prosody.py — Moteur de prosodie : le RYTHME d'une prière orale.

Une prière n'est pas lue à l'écran, elle est ÉCOUTÉE. Sa force dépend du
rythme : alternance de phrases longues (qui déroulent) et de phrases courtes
(qui frappent), variations de ponctuation, ruptures qui donnent le temps de
respirer.

Ce module fournit :
    analyser_prosodie(texte)  -> dict de mesures
    score_prosodie(texte)     -> 0..1 (1 = rythme idéal pour l'oral)
    suggestions_prosodie(texte) -> [message]

Utilisé par le Critic : un score faible déclenche une réécriture ciblée
« varie le rythme », pas une correction automatique (on ne réécrit pas à la
place de l'IA sans la guider).
"""

import re


def _phrases(texte):
    return [p.strip() for p in re.split(r"(?<=[.!?…])\s+|\n+", texte) if p.strip()]


def analyser_prosodie(texte):
    """Mesures de rythme sur un texte."""
    if not texte:
        return {"nb_phrases": 0, "longueur_moyenne": 0.0, "taux_courtes": 0.0,
                "taux_longues": 0.0, "variabilite": 0.0, "ponctuation_variee": False}
    phrases = _phrases(texte)
    nb = len(phrases)
    if nb == 0:
        return {"nb_phrases": 0, "longueur_moyenne": 0.0, "taux_courtes": 0.0,
                "taux_longues": 0.0, "variabilite": 0.0, "ponctuation_variee": False}

    longueurs = [len(p.split()) for p in phrases]
    moyenne = sum(longueurs) / nb
    courtes = sum(1 for l in longueurs if l <= 12)
    longues = sum(1 for l in longueurs if l >= 45)

    # Variabilité = écart-type relatif (0 = toutes identiques, 1 = très varié)
    if moyenne > 0:
        variance = sum((l - moyenne) ** 2 for l in longueurs) / nb
        ecart = variance ** 0.5
        variabilite = min(1.0, ecart / max(1.0, moyenne))
    else:
        variabilite = 0.0

    # Ponctuation : présence de '!' '?' '...' (ruptures orales)
    ponct = set(re.findall(r"[!?…]", texte))
    ponctuation_variee = bool({"!", "?", "…"} & ponct)

    return {
        "nb_phrases": nb,
        "longueur_moyenne": round(moyenne, 1),
        "taux_courtes": round(courtes / nb, 3),
        "taux_longues": round(longues / nb, 3),
        "variabilite": round(variabilite, 3),
        "ponctuation_variee": ponctuation_variee,
    }


def score_prosodie(texte):
    """
    Score 0..1 du rythme oral idéal :
      - bonus variabilité (0.5)
      - bonus présence de phrases courtes (0.25) — essentielles à l'oral
      - bonus ponctuation variée (0.25)
      - pénalité si TOUT est long (>50% phrases longues)
    """
    m = analyser_prosodie(texte)
    if m["nb_phrases"] == 0:
        return 0.0
    score = 0.0
    score += 0.5 * m["variabilite"]
    score += 0.25 if m["taux_courtes"] >= 0.15 else 0.0
    if m["ponctuation_variee"]:
        score += 0.25
    if m["taux_longues"] > 0.5:
        score -= 0.20
    return round(max(0.0, min(1.0, score)), 4)


def suggestions_prosodie(texte):
    """Messages de conseil (pour le rapport / les réécritures ciblées)."""
    m = analyser_prosodie(texte)
    sugg = []
    if m["nb_phrases"] == 0:
        sugg.append("Texte vide — impossible d'analyser le rythme.")
        return sugg
    if m["taux_courtes"] < 0.15:
        sugg.append("Trop peu de phrases courtes : ajoute 1-2 phrases brèves et "
                    "percutantes par paragraphe pour donner le rythme à l'oral.")
    if m["taux_longues"] > 0.5:
        sugg.append("Trop de phrases très longues : coupe certaines phrases en deux "
                    "pour laisser respirer celui qui écoute.")
    if not m["ponctuation_variee"]:
        sugg.append("Variation de ponctuation faible : utilise des exclamations, "
                    "des questions et des points de suspension pour créer des ruptures.")
    if m["variabilite"] < 0.3:
        sugg.append("Phrases trop uniformes en longueur : varie le rythme.")
    if not sugg:
        sugg.append("Rythme équilibré.")
    return sugg
