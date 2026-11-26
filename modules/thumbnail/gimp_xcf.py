# -*- coding: utf-8 -*-
"""
modules/thumbnail/gimp_xcf.py — Orchestration XCF + Lancement GIMP

API publique :
- creer_thumbnail_xcf(project_path, data, content_type, style_key) -> dict chemins
- ouvrir_gimp_avec_xcf(project_path) -> (success: bool, pid: int)

Utilisé par :
- unified_thumbnail.py (après génération PNG)
- web_edition.py (API /api/thumbnail/open-gimp)
- edition.html (bouton "Ouvrir dans GIMP")
"""

import subprocess
import sys
import shutil
from pathlib import Path
from typing import Tuple

from modules.config.unified_config import get_config


def log(msg: str):
    print(f"[GIMP_XCF] {msg}")


def _trouver_gimp() -> str:
    """Trouve l'exécutable GIMP (installé ou portable)."""
    cfg = get_config()
    gimp_cfg = cfg.gimp

    # 1. Chemin personnalisé config
    if gimp_cfg.custom_path and Path(gimp_cfg.custom_path).exists():
        return gimp_cfg.custom_path

    # 2. Auto-détection : GIMP installé (Windows)
    if gimp_cfg.auto_detect:
        # Chemins typiques Windows
        candidates = [
            r"C:\Program Files\GIMP 3\bin\gimp-3.exe",
            r"C:\Program Files\GIMP 3\bin\gimp-3.0.exe",
            r"C:\Program Files\GIMP 2\bin\gimp-2.10.exe",
            r"C:\Program Files\GIMP 2\bin\gimp.exe",
            r"C:\Program Files (x86)\GIMP 2\bin\gimp-2.10.exe",
            r"C:\Program Files (x86)\GIMP 2\bin\gimp.exe",
        ]
        for c in candidates:
            if Path(c).exists():
                return c

        # Via PATH
        which = shutil.which("gimp")
        if which:
            return which
        which = shutil.which("gimp-3")
        if which:
            return which
        which = shutil.which("gimp-2.10")
        if which:
            return which

    # 3. Portable généré (si enabled)
    if gimp_cfg.generate_portable:
        portable = Path(sys.executable).parent.parent / "tools" / "gimp-portable" / "gimp.exe"
        if portable.exists():
            return str(portable)

    return ""


def creer_thumbnail_xcf(
    project_path: Path,
    data: dict,
    content_type: str = "long_video",
    style_key: str = "6"
) -> dict:
    """
    Orchestre la génération complète : PNG + XCF + JSONs.

    Args:
        project_path: dossier projet
        data: dict projet (sujet, langue, images_data, logo_path...)
        content_type: "short" | "long_video"
        style_key: clé style 1-14

    Returns:
        {
            "png": Path, "xcf": Path, "project_json": Path, "meta_json": Path,
            "dimensions": (W,H), "style_key": str, "style_nom": str
        }
    """
    from modules.thumbnail.unified_thumbnail import creer_thumbnail as creer_thumb

    log(f"Orchestration thumbnail+XCF pour {project_path.name} ({content_type})")
    return creer_thumb(project_path, data, content_type, style_key)


def ouvrir_gimp_avec_xcf(project_path: Path) -> Tuple[bool, int]:
    """
    Lance GIMP avec le fichier .xcf du projet.

    Args:
        project_path: dossier du projet (contenant thumbnail/thumbnail.xcf)

    Returns:
        (True, PID) si succès, (False, 0) si échec
    """
    xcf_path = Path(project_path) / "thumbnail" / "thumbnail.xcf"

    if not xcf_path.exists():
        log(f"ERREUR: Fichier XCF introuvable: {xcf_path}")
        return False, 0

    gimp_exe = _trouver_gimp()
    if not gimp_exe:
        log("ERREUR: GIMP non trouvé (ni installé, ni portable, ni dans PATH)")
        return False, 0

    log(f"Lancement GIMP: {gimp_exe} {xcf_path}")

    try:
        # Windows: CREATE_NEW_PROCESS_GROUP pour détacher
        # On utilise Popen sans attendre
        proc = subprocess.Popen(
            [gimp_exe, str(xcf_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32"
        )
        log(f"GIMP lancé avec PID {proc.pid}")
        return True, proc.pid
    except Exception as e:
        log(f"ERREUR lancement GIMP: {e}")
        return False, 0


def _nettoyer_anciens_calques(project_path: Path):
    """Supprime l'ancien dossier thumbnail/calques/ s'il existe (rétrocompat)."""
    calques_dir = Path(project_path) / "thumbnail" / "calques"
    if calques_dir.exists():
        try:
            shutil.rmtree(calques_dir)
            log(f"Ancien dossier calques/ supprimé: {calques_dir}")
        except Exception as e:
            log(f"Impossible de supprimer calques/: {e}")


if __name__ == "__main__":
    import tempfile
    tp = Path(tempfile.mkdtemp()) / "test_proj"
    tp.mkdir(parents=True)

    # Test sans GIMP
    ok, pid = ouvrir_gimp_avec_xcf(tp)
    print(f"Test sans XCF: ok={ok}, pid={pid}")

    # Test trouver GIMP
    gimp = _trouver_gimp()
    print(f"GIMP trouvé: {gimp or 'NON'}")
