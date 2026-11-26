"""Preparation non destructive des exports video pour les plateformes web.

Le fichier source n'est jamais remplace.  Le fichier optimise est valide par
ffprobe avant d'etre propose a l'upload; si l'encodage ne reduit pas la taille,
le fichier original reste le meilleur choix.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from modules.video.media_validator import MediaValidator


def nettoyer_copies_intermediaires(master_path):
    """Supprime les copies MP4 temporaires d'un master validé.

    Cette opération ne touche ni au master, ni aux scripts, audio, miniatures
    ou projets Shotcut. Elle s'exécute seulement après validation FFprobe du
    fichier final, ce qui évite de perdre la seule version regardable.
    """
    master = Path(master_path).expanduser().resolve()
    if not master.is_file():
        return {"ok": False, "erreur": "master introuvable", "removed": []}
    try:
        report = MediaValidator().validate(str(master))
        if not report.is_valid_for_video_output:
            return {"ok": False, "erreur": "master non valide", "removed": []}
    except Exception as exc:
        return {"ok": False, "erreur": f"contrôle master impossible: {exc}", "removed": []}
    candidates = (
        master.with_name(f"{master.stem}_upload.mp4"),
        master.with_name(f"{master.stem}.ffmpeg-source.mp4"),
    )
    removed = []
    for candidate in candidates:
        if candidate.is_file() and candidate.resolve() != master:
            try:
                candidate.unlink()
                removed.append(str(candidate))
            except OSError:
                pass
    # HyperFrames conserve parfois le média d'entrée et son rendu de travail
    # dans un dossier partagé du projet. Le MP4 final est déjà à son emplacement
    # définitif; ces deux fichiers ne sont plus nécessaires à sa lecture.
    project_root = next((parent for parent in master.parents if (parent / "project.json").is_file()), None)
    if project_root:
        for candidate in (project_root / "hyperframes" / "render.mp4", project_root / "hyperframes" / "assets" / "source.mp4"):
            if candidate.is_file() and candidate.resolve() != master:
                try:
                    candidate.unlink()
                    removed.append(str(candidate))
                except OSError:
                    pass
    return {"ok": True, "removed": removed}


def optimiser_pour_upload(video_path, output_path=None, *, crf=20, preset="medium",
                          timeout=21600):
    """Cree une version H.264/AAC compacte, visuellement haute qualite.

    CRF 20 est volontairement conservateur: il diminue fortement le debit de
    certains exports sans reduire la resolution ni le framerate.  Une egalite
    mathematique de qualite est impossible apres reencodage, d'ou la validation
    et la conservation systematique du master source.
    """
    source = Path(video_path).expanduser().resolve()
    if not source.is_file() or source.stat().st_size == 0:
        return {"ok": False, "erreur": f"Vidéo introuvable ou vide : {source}"}
    if source.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm"}:
        return {"ok": False, "erreur": "Format vidéo non pris en charge pour l'optimisation."}

    target = (Path(output_path).resolve() if output_path else
              source.with_name(f"{source.stem}_upload.mp4"))
    if target == source:
        return {"ok": False, "erreur": "La version optimisée doit avoir un nom différent du master."}
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        validator = MediaValidator()
        before = validator.validate(str(source))
        if not before.is_valid_for_video_output:
            return {"ok": False, "erreur": "Le master n'est pas une vidéo audio/vidéo valide.",
                    "validation": before.to_dict()}
    except Exception as exc:
        return {"ok": False, "erreur": f"Contrôle FFprobe impossible : {exc}"}

    # L'extension .mp4 doit rester finale afin que FFmpeg choisisse le muxer.
    partial = target.with_name(f"{target.stem}.part{target.suffix}")
    try:
        partial.unlink(missing_ok=True)
        # scale=-2 ne touche pas aux dimensions: la qualite spatiale est
        # preservee; yuv420p + faststart assurent une lecture YouTube fiable.
        command = [
            "ffmpeg", "-y", "-i", str(source),
            "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0",
            "-c:v", "libx264", "-preset", str(preset), "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", str(partial),
        ]
        run = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        if run.returncode != 0:
            partial.unlink(missing_ok=True)
            return {"ok": False, "erreur": f"FFmpeg a échoué : {run.stderr[-500:]}"}
        partial.replace(target)
        after = validator.validate(str(target))
        if not after.is_valid_for_video_output:
            target.unlink(missing_ok=True)
            return {"ok": False, "erreur": "La vidéo optimisée n'a pas passé le contrôle FFprobe.",
                    "validation": after.to_dict()}
        if before.duration and after.duration and abs(before.duration - after.duration) > 1.0:
            target.unlink(missing_ok=True)
            return {"ok": False, "erreur": "Durée modifiée pendant la compression; master conservé."}
        source_size, target_size = source.stat().st_size, target.stat().st_size
        if target_size >= source_size:
            target.unlink(missing_ok=True)
            return {"ok": True, "utiliser_source": True, "chemin": str(source),
                    "taille_source": source_size, "taille_upload": source_size,
                    "gain_octets": 0, "message": "Le master est déjà plus compact; aucune copie inutile créée."}
        return {"ok": True, "utiliser_source": False, "chemin": str(target),
                "master": str(source), "taille_source": source_size,
                "taille_upload": target_size, "gain_octets": source_size - target_size,
                "gain_pct": round((1 - target_size / source_size) * 100, 1),
                "message": "Version optimisée validée pour l'upload."}
    except subprocess.TimeoutExpired:
        partial.unlink(missing_ok=True)
        return {"ok": False, "erreur": "Compression interrompue par délai dépassé; master conservé."}
    except Exception as exc:
        partial.unlink(missing_ok=True)
        return {"ok": False, "erreur": f"Compression impossible : {type(exc).__name__}: {exc}"}
