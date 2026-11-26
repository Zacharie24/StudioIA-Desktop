# -*- coding: utf-8 -*-
"""
modules/video/shotcut_web.py — Orchestration Shotcut .mlt + Lancement Shotcut

API publique :
- generer_projet_shotcut(project_path, auto=True) -> str (chemin .mlt)
- ouvrir_shotcut_avec_mlt(project_path) -> (success: bool, pid: int)
- lister_projets_shotcut(project_path) -> list[dict]

Utilisé par :
- web/main.py (API /api/shotcut/generate, /api/shotcut/open, /api/shotcut/list)
- generer_video_longue_via_web (après phase_video)
"""

import subprocess
import sys
import os
import shutil
from pathlib import Path
from typing import Tuple, List, Optional


def log(msg: str):
    print(f"[SHOTCUT_WEB] {msg}")


def _trouver_shotcut() -> str:
    """Trouve l'exécutable Shotcut (installé ou portable)."""
    # 1. Auto-détection : Shotcut installé (Windows)
    candidates = [
        r"C:\Program Files\Shotcut\shotcut.exe",
        r"C:\Program Files (x86)\Shotcut\shotcut.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Shotcut\shotcut.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Shotcut\shotcut.exe"),
    ]
    for c in candidates:
        if Path(c).exists():
            return c

    # 2. Via PATH
    which = shutil.which("shotcut")
    if which:
        return which

    return ""


def generer_projet_shotcut(project_path: Path, auto: bool = True) -> Optional[str]:
    """
    Génère un projet Shotcut .mlt pour une vidéo longue (16:9).

    Args:
        project_path: dossier du projet (contenant project.json)
        auto: True = options par défaut (non interactif), False = interactif

    Returns:
        Chemin du fichier .mlt généré, ou None si échec
    """
    try:
        from modules.video.gen_shotcut import generer_mlt
    except ImportError as e:
        log(f"ERREUR import gen_shotcut: {e}")
        return None

    log(f"Génération projet Shotcut pour {project_path.name}")
    try:
        mlt_path = generer_mlt(str(project_path), auto=auto)
        return mlt_path
    except Exception as e:
        log(f"ERREUR génération .mlt: {e}")
        return None


def ouvrir_shotcut_avec_mlt(project_path: Path) -> Tuple[bool, int]:
    """
    Lance Shotcut avec le fichier .mlt du projet.

    Args:
        project_path: dossier du projet

    Returns:
        (True, PID) si succès, (False, 0) si échec
    """
    # Détecter le type de projet pour trouver le bon .mlt
    from modules.video.gen_shotcut import detect_project_type
    proj_type = detect_project_type(str(project_path))

    if proj_type == "video":
        # Projet vidéo longue : .mlt dans export/video/ ou à la racine
        pjson = project_path / "project.json"
        if pjson.exists():
            import json
            data = json.loads(pjson.read_text(encoding="utf-8"))
            projet_id = data.get("id", project_path.name)
            mlt_path = project_path / "export" / "video" / f"{projet_id}_shotcut.mlt"
            if not mlt_path.exists():
                mlt_path = project_path / f"{projet_id}.shotcut.mlt"
    elif proj_type == "shorts":
        # Projet shorts : chercher le dernier .mlt dans export/shorts/
        shorts_dir = project_path / "export" / "shorts"
        if shorts_dir.exists():
            mlts = sorted(shorts_dir.glob("*_shotcut.mlt"))
            if mlts:
                mlt_path = mlts[-1]
            else:
                mlt_path = None
        else:
            mlt_path = None
    else:
        # Fallback : chercher tout .mlt dans le projet
        mlts = list(project_path.glob("*.shotcut.mlt"))
        if mlts:
            mlt_path = mlts[0]
        else:
            mlts = list(project_path.rglob("*_shotcut.mlt"))
            mlt_path = mlts[0] if mlts else None

    if not mlt_path or not mlt_path.exists():
        log(f"ERREUR: Fichier .mlt introuvable pour {project_path}")
        return False, 0

    shotcut_exe = _trouver_shotcut()
    if not shotcut_exe:
        log("ERREUR: Shotcut non trouvé (ni installé, ni dans PATH)")
        return False, 0

    log(f"Lancement Shotcut: {shotcut_exe} {mlt_path}")

    try:
        # Windows: CREATE_NEW_PROCESS_GROUP pour détacher
        proc = subprocess.Popen(
            [shotcut_exe, str(mlt_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32"
        )
        log(f"Shotcut lancé avec PID {proc.pid}")
        return True, proc.pid
    except Exception as e:
        log(f"ERREUR lancement Shotcut: {e}")
        return False, 0


def lister_projets_shotcut(project_path: Path) -> List[dict]:
    """
    Liste les fichiers .mlt disponibles pour un projet.

    Args:
        project_path: dossier du projet

    Returns:
        Liste de dicts avec infos sur chaque .mlt
    """
    from modules.video.gen_shotcut import detect_project_type
    proj_type = detect_project_type(str(project_path))

    resultats = []

    if proj_type == "video":
        # Projet vidéo longue
        pjson = project_path / "project.json"
        if pjson.exists():
            import json
            data = json.loads(pjson.read_text(encoding="utf-8"))
            projet_id = data.get("id", project_path.name)

            # Dans export/video/
            export_dir = project_path / "export" / "video"
            if export_dir.exists():
                for mlt in sorted(export_dir.glob("*_shotcut.mlt")):
                    stat = mlt.stat()
                    resultats.append({
                        "chemin": str(mlt),
                        "nom": mlt.name,
                        "taille": stat.st_size,
                        "modifie": stat.st_mtime,
                        "type": "video_longue"
                    })

            # À la racine (copie portable)
            mlt_racine = project_path / f"{projet_id}.shotcut.mlt"
            if mlt_racine.exists():
                stat = mlt_racine.stat()
                resultats.append({
                    "chemin": str(mlt_racine),
                    "nom": mlt_racine.name,
                    "taille": stat.st_size,
                    "modifie": stat.st_mtime,
                    "type": "video_longue_portable"
                })

    elif proj_type == "shorts":
        # Projet shorts
        shorts_dir = project_path / "export" / "shorts"
        if shorts_dir.exists():
            for mlt in sorted(shorts_dir.glob("*_shotcut.mlt")):
                stat = mlt.stat()
                resultats.append({
                    "chemin": str(mlt),
                    "nom": mlt.name,
                    "taille": stat.st_size,
                    "modifie": stat.st_mtime,
                    "type": "short"
                })

            # Copies portables à la racine
            for mlt in sorted(project_path.glob("short_*.shotcut.mlt")):
                stat = mlt.stat()
                resultats.append({
                    "chemin": str(mlt),
                    "nom": mlt.name,
                    "taille": stat.st_size,
                    "modifie": stat.st_mtime,
                    "type": "short_portable"
                })

    else:
        # Fallback : tous les .mlt
        for mlt in sorted(project_path.rglob("*.shotcut.mlt")):
            stat = mlt.stat()
            resultats.append({
                "chemin": str(mlt),
                "nom": mlt.name,
                "taille": stat.st_size,
                "modifie": stat.st_mtime,
                "type": "inconnu"
            })

    return resultats


if __name__ == "__main__":
    import tempfile
    import os

    # Test sans Shotcut
    tp = Path(tempfile.mkdtemp()) / "test_proj"
    tp.mkdir(parents=True)

    # Test trouver Shotcut
    shotcut = _trouver_shotcut()
    print(f"Shotcut trouvé: {shotcut or 'NON'}")

    # Test lister (devrait être vide)
    mlts = lister_projets_shotcut(tp)
    print(f"Projets Shotcut listés: {mlts}")