# -*- coding: utf-8 -*-
"""
api_keys.py — Clés API des services d'images (Pexels, Unsplash).

Les clés vivent dans api_keys.json. En mode installé, la version migrée ou
saisie par l'utilisateur est lue depuis DATA_DIR (isolée du dossier d'app,
conservée pendant les MAJ) ; sinon on retombe sur celle embarquée.
"""

import json
from pathlib import Path

try:
    from core import paths
except ImportError:
    import sys as _sys
    _rac = Path(__file__).resolve().parent.parent
    _sys.path.insert(0, str(_rac))
    from core import paths


def get_api_keys():
    """Charge les clés API depuis api_keys.json.

    Priorité : DATA_DIR/api_keys.json (installé, migré) puis api_keys.json
    embarqué (racine app). Retourne {} si aucun fichier lisible.
    """
    for base in (paths.chemin_data("api_keys.json"), paths.chemin_app("api_keys.json")):
        p = Path(base)
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                continue
    return {}


def _config():
    """Config effective (fusion config embarquée + local + utilisateur)."""
    try:
        return paths.lire_config() or {}
    except Exception:
        return {}


def get_key(name: str) -> str:
    """Résout une clé au moment de son utilisation.

    Une configuration relue dynamiquement évite qu'un serveur déjà ouvert
    continue à employer une ancienne clé (ou une valeur vide) après Enregistrer.
    """
    aliases = {
        "pexels": ("pexels_key", "pexels_api_key"),
        "unsplash": ("unsplash_key", "unsplash_api_key"),
        "pixabay": ("pixabay_key", "pixabay_api_key"),
    }
    file_key, config_key = aliases[name]
    keys, config = get_api_keys(), _config()
    return str(keys.get(file_key) or config.get(config_key) or "").strip()


def get_pexels_key() -> str:
    return get_key("pexels")


def get_unsplash_key() -> str:
    return get_key("unsplash")


def get_pixabay_key() -> str:
    return get_key("pixabay")


# Compatibilité pour les modules non encore migrés. Le pipeline actuel emploie
# les fonctions ci-dessus et voit donc les changements sans redémarrage.
PEXELS_KEY = get_pexels_key()
UNSPLASH_KEY = get_unsplash_key()
PIXABAY_KEY = get_pixabay_key()
