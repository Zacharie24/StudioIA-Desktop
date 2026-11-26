# -*- coding: utf-8 -*-
"""Contrat d'entrée des médias provenant du réseau.

Un fichier Pexels/Pixabay n'est jamais considéré utilisable parce qu'il a été
téléchargé. Avant de rejoindre le cache local, il doit être décodable et
converti dans un format connu de StudioIA : MP4/H.264, pixels carrés, 25 fps,
sans audio source. Cette étape élimine codecs, pistes audio, SAR, FPS et
timestamps hétérogènes qui rendent un montage imprévisible.
"""

import json
import os
import subprocess
from pathlib import Path

try:
    from core import paths
    FFMPEG = str(paths.FFMPEG)
    FFPROBE = str(paths.FFPROBE)
except Exception:
    FFMPEG, FFPROBE = "ffmpeg", "ffprobe"


def _probe(path: Path) -> dict | None:
    try:
        result = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries",
             "format=duration:stream=codec_name,codec_type,width,height,pix_fmt,sample_aspect_ratio,r_frame_rate",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode:
            return None
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def video_valide(path: str | Path) -> bool:
    """Contrôle léger : vidéo décodable, durée positive, image présente."""
    info = _probe(Path(path))
    if not info:
        return False
    try:
        duration = float(info.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return False
    return duration > 0.3 and any(
        stream.get("codec_type") == "video" and stream.get("width", 0) > 0 and stream.get("height", 0) > 0
        for stream in info.get("streams", [])
    )


def normaliser_video(path: str | Path) -> bool:
    """Canonicalise une vidéo cache sans audio ni paramètres ambigus.

    La conversion est atomique : en cas d'échec, l'original reste disponible
    pour le retry/fallback et aucun fichier partiel ne devient sélectionnable.
    """
    source = Path(path)
    if not source.is_file() or not video_valide(source):
        return False
    info = _probe(source) or {}
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    deja_canonique = (
        video.get("codec_name") == "h264"
        and video.get("pix_fmt") == "yuv420p"
        and video.get("sample_aspect_ratio") in ("1:1", "N/A", None)
        and video.get("r_frame_rate") == "25/1"
        and not has_audio
    )
    if deja_canonique:
        return True

    temporaire = source.with_name(source.stem + ".normalizing.mp4")
    try:
        if temporaire.exists():
            temporaire.unlink()
        # Aucun upscale : le montage final fait son scale vers la résolution
        # choisie. Ici on stabilise seulement le codec, SAR, format et FPS.
        filtre = "scale='min(1920,iw)':-2:force_original_aspect_ratio=decrease,setsar=1/1,format=yuv420p,fps=25"
        command = [
            FFMPEG, "-y", "-v", "error", "-i", str(source),
            "-map", "0:v:0", "-an", "-map_metadata", "-1", "-vf", filtre,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-movflags", "+faststart", str(temporaire),
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=1800)
        if result.returncode or not video_valide(temporaire):
            return False
        final_info = _probe(temporaire) or {}
        final_video = next((s for s in final_info.get("streams", []) if s.get("codec_type") == "video"), {})
        if final_video.get("codec_name") != "h264" or final_video.get("pix_fmt") != "yuv420p":
            return False
        os.replace(temporaire, source)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            if temporaire.exists():
                temporaire.unlink()
        except OSError:
            pass
