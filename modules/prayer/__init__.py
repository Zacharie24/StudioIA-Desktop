# -*- coding: utf-8 -*-
"""
modules/prayer — Prayer Generation Engine.

Moteur de génération de prières en couches :
    planner        → PrayerPlanner (plan structuré + 15 architectures + recherche)
    writer         → génération chapitre (naturalness + mémoire + rejet similarité)
    critic         → PrayerCritic (scores JSON + boucle de réécriture ciblée)
    memory         → mémoire des prières passées (anti-redite)
    similarity     → détection de similarité avec rejet réel
    naturalness    → détecteur de phrases génériques IA
    prosody        → moteur de rythme oral
    pregenerate    → vérifications pré-publication + scores globaux
    engine         → façade generer_priere() orchestrant le tout

Aucun code existant n'est modifié par ce package : il est appelé en option
par generate_script/generate_shorts, avec repli automatique sur l'ancien chemin.
"""

from . import architectures
from . import similarity
from . import memory
from . import naturalness
from . import prosody

__all__ = ["architectures", "similarity", "memory", "naturalness", "prosody"]
