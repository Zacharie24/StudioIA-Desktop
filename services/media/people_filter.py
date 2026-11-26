# -*- coding: utf-8 -*-
"""
people_filter.py — Filtrage des médias SANS personnes (ou prière uniquement).

Décision utilisateur : éviter les images/vidéos montrant des personnes (surtout
des femmes) SAUF si la personne prie ou est à genoux ; prioriser les paysages
et les médias sans personne.

Le filtre s'applique au texte descriptif renvoyé par les API :
    - Pexels Photo : champ `alt` de chaque photo ;
    - Pexels Video : slug présent dans l'URL de la vidéo ;
    - Pixabay Video : champ `tags` de chaque hit ;
    - Unsplash : champs `alt_description` / `description`.

Un média SANS texte descriptif n'est pas filtré (on suppose un paysage plutôt
que de le rejeter — aucun faux positif).

Logique par candidat :
    sans_personne : aucun terme de personne            -> PRÉFÉRÉ (paysage)
    priere        : personne + prière/genoux/méditation -> AUTORISÉ
    personne      : personne seule                     -> ÉVITÉ (dernier recours)

API publique :
    classer(texte_desc)          -> "sans_personne" | "priere" | "personne"
    choisir_candidat(liste, get) -> candidat préféré (jamais None si liste non vide)
"""

import random
import re

# Termes de PERSONNE (anglais, comme renvoyés par les descriptions d'API).
# Mots surlignés : le matching se fait par MOT COMPLET (frontières de mots),
# donc « man » dans « mangrove » ne déclenche pas.
_TERMES_PERSONNES = frozenset({
    "woman", "women", "girl", "girls", "lady", "ladies", "female",
    "man", "men", "guy", "guys", "male", "boy", "boys",
    "person", "people", "portrait", "smile", "smiling", "selfie",
    "child", "children", "baby", "babies", "toddler", "kid", "kids",
    "family", "families", "couple", "mother", "father", "mom", "dad",
    "parent", "parents", "son", "daughter", "brother", "sister",
    "grandmother", "grandfather", "grandma", "grandpa",
    "adult", "adults", "teenager", "teen", "teens", "bride", "groom",
})

# Contexte qui rend une personne ACCEPTABLE : prière / genoux / méditation.
_TERMES_PRIERE = frozenset({
    "pray", "prays", "praying", "prayer", "prayers",
    "worship", "worshipping", "worshiping",
    "kneel", "kneels", "kneeling", "kneeled",
    "folded hands", "hands folded", "hands together",
    "meditat", "meditation", "supplication", "devot", "devotion",
})


def _normaliser(texte):
    """Minuscule + suppression des accents (pour tags éventuellement français)."""
    import unicodedata
    norm = unicodedata.normalize("NFD", texte.lower())
    return "".join(c for c in norm if unicodedata.category(c) != "Mn")


def _contient_terme(texte, termes):
    """Vrai si un terme (mot complet) apparaît dans le texte normalisé."""
    for terme in termes:
        if re.search(r"(?<![a-z])" + re.escape(terme) + r"(?![a-z])", texte):
            return True
    return False


def classer(texte_desc):
    """Classe un texte descriptif : sans_personne / priere / personne."""
    if not texte_desc:
        return "sans_personne"  # pas d'info -> non filtré (supposé paysage)
    t = _normaliser(texte_desc)
    if not _contient_terme(t, _TERMES_PERSONNES):
        return "sans_personne"
    if _contient_terme(t, _TERMES_PRIERE):
        return "priere"
    return "personne"


def choisir_candidat(candidats, getter_texte):
    """
    Choisit parmi des candidats bruts en PRIVILÉGIANT les médias sans personne.

    Args:
        candidats: liste de candidats (photos / vidéos / hits)
        getter_texte: callable candidat -> texte descriptif (alt, slug, tags)

    Returns:
        le candidat choisi, ou None si `candidats` est vide. Ordre de
        préférence : sans personne -> prière -> n'importe quel candidat
        (dernier recours pour ne jamais bloquer un téléchargement).
    """
    if not candidats:
        return None
    from services.media.christian_safety import tenue_metadata_acceptee
    candidats = [c for c in candidats if getter_texte(c) and tenue_metadata_acceptee(getter_texte(c))]
    if not candidats:
        return None
    sans = [c for c in candidats if classer(getter_texte(c)) == "sans_personne"]
    if sans:
        return random.choice(sans)
    priere = [c for c in candidats if classer(getter_texte(c)) == "priere"]
    if priere:
        return random.choice(priere)
    return None
