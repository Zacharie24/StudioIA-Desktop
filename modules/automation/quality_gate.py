# -*- coding: utf-8 -*-
"""Contrôle qualité non destructif avant publication.

Le contrôle produit un rapport par projet. Il ne remplace jamais une vidéo ni
un audio automatiquement : un score faible rend le job récupérable et donne
des actions précises, au lieu de cacher un défaut sous un statut « terminé ».
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from modules.automation.job_state import atomic_write_json


def _silences(path: Path) -> list[dict]:
    """Repère seulement les silences anormalement longs (> 3 s)."""
    command = ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "silencedetect=n=-45dB:d=3", "-f", "null", "NUL"]
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return []
    starts, result = [], []
    for line in process.stderr.splitlines():
        start = re.search(r"silence_start: ([0-9.]+)", line)
        end = re.search(r"silence_end: ([0-9.]+).*silence_duration: ([0-9.]+)", line)
        if start:
            starts.append(float(start.group(1)))
        elif end:
            duration = float(end.group(2))
            if duration >= 3:
                result.append({"start": starts.pop(0) if starts else None, "end": float(end.group(1)), "duration": duration})
    return result


def _srt_valid(path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, "SRT absent"
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return False, "SRT illisible"
    entries = re.findall(r"(?m)^\d+\s*\r?\n(\d\d:\d\d:\d\d,\d\d\d)\s+-->\s+(\d\d:\d\d:\d\d,\d\d\d)", text)
    return (bool(entries), "OK" if entries else "SRT sans entrées valides")


def score(checks: dict) -> tuple[int, list[dict]]:
    """Score stable et explicable ; facilement testable sans FFmpeg."""
    value, issues = 100, []
    if not checks.get("video_valid"):
        value -= 60
        issues.append({"severity": "blocking", "code": "VIDEO_INVALID", "message": "Vidéo finale invalide ou sans piste audio/vidéo."})
    if not checks.get("srt_valid"):
        value -= 15
        issues.append({"severity": "warning", "code": "SRT_INVALID", "message": checks.get("srt_message", "Sous-titres invalides.")})
    mean = checks.get("mean_volume")
    if mean is not None and mean < -32:
        value -= 15
        issues.append({"severity": "warning", "code": "VOICE_LOW", "message": f"Niveau audio moyen faible ({mean} dB)."})
    if checks.get("max_volume") is not None and checks["max_volume"] >= -0.1:
        value -= 10
        issues.append({"severity": "warning", "code": "CLIPPING_RISK", "message": "Pic audio proche de 0 dB : risque de saturation."})
    silences = checks.get("long_silences", [])
    if silences:
        value -= min(20, 5 * len(silences))
        issues.append({"severity": "warning", "code": "LONG_SILENCE", "message": f"{len(silences)} silence(s) de plus de 3 secondes détecté(s)."})
    return max(0, value), issues


def audit_project(project_dir: str | Path, video_path: str | Path, srt_path: str | Path | None = None) -> dict:
    root, video = Path(project_dir), Path(video_path)
    from modules.video.media_validator import MediaValidator, ValidationStatus
    media = MediaValidator().validate(str(video))
    final_srt = root / "subtitles" / "subtitles_global.srt"
    srt = Path(srt_path) if srt_path else (final_srt if final_srt.is_file() else next(iter(sorted((root / "srt").glob("*.srt"))), root / "srt" / "subtitles.srt"))
    srt_ok, srt_message = _srt_valid(srt)
    try:
        from modules.audio.audio_cleanup import analyser_niveaux_db
        levels = analyser_niveaux_db(str(video))
    except Exception:
        levels = {}
    checks = {
        "video_valid": media.status in (ValidationStatus.VALID, ValidationStatus.WARNING) and media.has_audio and media.has_video,
        "srt_valid": srt_ok,
        "srt_message": srt_message,
        "mean_volume": levels.get("mean_volume"),
        "max_volume": levels.get("max_volume"),
        "long_silences": _silences(video),
    }
    quality_score, issues = score(checks)
    report = {"checked_at": datetime.now().isoformat(), "video": str(video), "srt": str(srt), "score": quality_score, "checks": checks, "issues": issues, "publish_recommended": quality_score >= 70 and not any(x["severity"] == "blocking" for x in issues)}
    atomic_write_json(root / "quality_report.json", report)
    return report
