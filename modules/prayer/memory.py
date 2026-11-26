# -*- coding: utf-8 -*-
"""
memory.py — Mémoire des prières passées (anti-redite entre vidéos).

Une prière générée est archivée dans data/learning/prayers.json. Le planner et
le writer consultent cette mémoire pour NE PAS refaire la même chose :

    - sujets déjà traités (pour le content_planner / liste manuelle)
    - plans passés (pour le rejet par similarité du plan)
    - chapitres passés (pour le rejet par similarité d'un chapitre)
    - un bloc de contexte « ce qui a déjà été prié » injecté dans les prompts

Stockage : fichier JSON unique, verrou tolérant aux erreurs (écriture atomique).
Aucune donnée n'est partagée entre profils.
"""

import json
import os
import re
import sys
from datetime import datetime

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

MAX_MEMOIRE = 200  # on archive au plus 200 prières par profil


def _fichier_memoire(profil_id="prayer"):
    # Sous data/learning (gitignoré) pour rester cohérent avec correction_memory
    # et ne jamais versionner les prières produites.
    d = paths.chemin_data("data", "learning")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d / "prayers.json"


def _lire(profil_id="prayer"):
    f = _fichier_memoire(profil_id)
    try:
        with open(f, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data.get(profil_id, [])
        return []
    except Exception:
        return []


def _ecrire(profil_id, entries):
    f = _fichier_memoire(profil_id)
    try:
        with open(f, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    # Garder l'ordre : les plus récentes d'abord, plafonné
    entries = entries[:MAX_MEMOIRE]
    data[profil_id] = entries
    try:
        # Écriture atomique (évite un fichier corrompu si coupure)
        tmp = f.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(str(tmp), str(f))
    except Exception:
        pass


def charger_memoire(profil_id="prayer"):
    """Toutes les prières passées (les plus récentes d'abord)."""
    return _lire(profil_id)


def ajouter_priere(profil_id="prayer", sujet="", architecture="", titres=None,
                   resume="", score_global=None, duree_minutes=0):
    """
    Archive une prière générée (appelée une fois par vidéo terminée).
    Retourne True si enregistrée.
    """
    if not sujet:
        return False
    entries = _lire(profil_id)
    if isinstance(titres, (list, tuple)):
        titres = [str(t) for t in titres]
    else:
        titres = []
    entree = {
        "sujet": str(sujet)[:300],
        "architecture": architecture or "",
        "titres": titres,
        "resume": str(resume)[:600],
        "score_global": score_global,
        "duree_minutes": int(duree_minutes or 0),
        "genere_le": datetime.now().isoformat(),
    }
    # Anti-doublon : si un sujet identique existe, on le remplace en tête
    entries = [e for e in entries if str(e.get("sujet", "")).strip().lower()
               != str(sujet).strip().lower()]
    entries.insert(0, entree)
    _ecrire(profil_id, entries)
    return True


def sujet_deja_traite(profil_id="prayer", sujet="", seuil=0.82):
    """
    Un sujet a-t-il déjà été traité (similarité lexicale) ?
    Returns:
        (bool, sujet_plus_proche, score)
    """
    from .similarity import similarite_avec_liste
    if not sujet:
        return False, None, 0.0
    sujets = [e.get("sujet", "") for e in _lire(profil_id) if e.get("sujet")]
    s, i, t = similarite_avec_liste(sujet, sujets)
    return (s >= seuil, t, s)


def plans_passes(profil_id="prayer", limite=20):
    """Listes de titres des prières passées (pour rejet par similarité du plan)."""
    plans = []
    for e in _lire(profil_id)[:limite]:
        titres = e.get("titres") or []
        if titres:
            plans.append([str(t) for t in titres])
    return plans


def chapitres_passes(profil_id="prayer", limite=30):
    """Textes (résumés) des chapitres passés (pour rejet par similarité)."""
    textes = []
    for e in _lire(profil_id)[:limite]:
        r = e.get("resume") or ""
        if r:
            textes.append(r)
    return textes


def contexte_anti_redite(profil_id="prayer", nb=5):
    """
    Bloc de contexte injecté dans les prompts du planner/writer :
    « voici ce qui a déjà été prié — ne le répète pas, ne prends pas le même angle ».

    Returns:
        str ("" si aucune mémoire)
    """
    entries = _lire(profil_id)[:nb]
    if not entries:
        return ""
    lignes = ["\nPRIÈRES DÉJÀ PRODUITES POUR CE PROFIL (à NE PAS répéter, ni en sujet, "
              "ni en angle, ni en thèmes) :"]
    for e in entries:
        sujet = e.get("sujet", "")
        arch = e.get("architecture", "")
        titres = e.get("titres") or []
        l = f"- {sujet}"
        if arch:
            l += f" (architecture: {arch})"
        if titres:
            l += " — chapitres: " + "; ".join(str(t) for t in titres[:4])
        lignes.append(l)
    return "\n".join(lignes)


def statistiques(profil_id="prayer"):
    """Résumé de la mémoire (pour diagnostic / rapports)."""
    entries = _lire(profil_id)
    return {
        "total": len(entries),
        "derniere": entries[0] if entries else None,
        "architectures": {
            a: sum(1 for e in entries if e.get("architecture") == a)
            for a in sorted({e.get("architecture") for e in entries if e.get("architecture")})
        },
    }
