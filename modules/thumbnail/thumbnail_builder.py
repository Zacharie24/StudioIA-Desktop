# -*- coding: utf-8 -*-
"""
modules/thumbnail/thumbnail_builder.py — Adaptateur pour vidéos longues (16:9).

DÉLÈGUE AU GÉNÉRATEUR UNIFIÉ (unified_thumbnail.py).
Conserve l'API historique pour compatibilité.
"""

import json
import os
import sys
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

# Import du générateur unifié
from modules.thumbnail.unified_thumbnail import creer_thumbnail as _creer_thumbnail_unifie


def log(msg):
    print(f"[THUMB_BUILDER] {msg}")


def lire_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def ecrire_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def creer_thumbnail(project_path, data, style_key="14"):
    """
    API historique pour vidéos longues (16:9) — délègue à unified_thumbnail.
    """
    log(f"Délégation à unified_thumbnail pour long_video (style {style_key})")
    result = _creer_thumbnail_unifie(
        Path(project_path), data, content_type="long_video", style_key=style_key
    )
    return str(result["png"])


def choisir_style():
    import sys
    sys.path.insert(0, str(paths.MODULES_DIR / "utils"))
    from timeout_input import choisir_avec_timeout

    # Styles depuis config unifiée
    from modules.config.unified_config import get_config
    cfg = get_config()
    styles = {k: v["nom"] for k, v in cfg.thumbnail.styles.items()}

    print("\n[THUMB] Style thumbnail :")
    for k, v in styles.items():
        print(f"  [{k}] {v}")
    return choisir_avec_timeout(styles, "14", 10, "Style thumbnail")


def main():
    project_path = sys.argv[1]
    pjson = os.path.join(project_path, "project.json")
    data = lire_json(pjson)
    style_key = sys.argv[2] if len(sys.argv) > 2 else choisir_style()
    creer_thumbnail(project_path, data, style_key)
    data["etapes"]["thumbnail"] = "termine"
    ecrire_json(pjson, data)
    log("THUMBNAIL TERMINEE !")


if __name__ == "__main__":
    main()
