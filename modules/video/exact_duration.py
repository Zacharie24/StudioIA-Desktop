"""Measured, bounded retiming. Never cut speech to satisfy a duration target."""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import tempfile


def project_timing_error(data):
    if data.get("duration_mode") == "exact" and data.get("duration_report", {}).get("within_one_second") is not True:
        return "Durée exacte non validée : termine ou reprends le montage avant de programmer l'upload."
    return ""


def timing_plan(actual, target, intro=0):
    actual, target, intro = float(actual), float(target), float(intro)
    if not all(math.isfinite(n) for n in (actual, target, intro)):
        raise ValueError("Durée non finie.")
    if actual <= 0 or target <= 0 or intro < 0 or intro >= min(actual, target):
        raise ValueError("La durée demandée doit dépasser celle de l'introduction.")
    speed = (actual - intro) / (target - intro)
    if not 0.80 <= speed <= 1.20:
        raise ValueError(
            f"Durée exacte impossible sans dénaturer la voix : {actual/60:.2f} min mesurées, "
            f"{target/60:.2f} min demandées (intro : {intro:.1f}s). "
            "Adapte le texte ou la durée ; aucune parole n'a été coupée et l'upload est bloqué.")
    return {"speed": speed, "intro_seconds": intro, "requested_seconds": target,
            "source_seconds": actual, "body_target_seconds": target-intro}


def retime_srt(text, plan):
    def replace(match):
        h, m, s, ms = map(int, match.groups())
        t = h * 3600 + m * 60 + s + ms / 1000
        intro = plan["intro_seconds"]
        t = t if t <= intro else intro + (t-intro) / plan["speed"]
        value = round(min(t, plan["requested_seconds"]) * 1000)
        seconds, millis = divmod(value, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"
    return re.sub(r"(\d+):(\d{2}):(\d{2})[,.](\d{3})", replace, text)


def probe_duration(path, ffprobe):
    result = subprocess.run([str(ffprobe), "-v", "error", "-show_entries", "format=duration",
                             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                            capture_output=True, text=True, timeout=30, check=True)
    duration = float(result.stdout.strip())
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Durée du média invalide.")
    return duration


def fit_duration(path, target, *, intro=0, ffmpeg, ffprobe, run, job_id=None, subtitle=None):
    """Retimes burned-in captions with pictures; also updates the external SRT.

    The recorded introduction is copied in time, never sped up. Encoding is
    limited to two threads. A failed encode leaves the source untouched.
    """
    path = Path(path)
    measured = probe_duration(path, ffprobe)
    plan = timing_plan(measured, target, intro)
    if abs(measured - target) <= 0.08:
        return {**plan, "actual_seconds": measured, "adjusted": False, "within_one_second": True}
    speed, boundary = plan["speed"], plan["intro_seconds"]
    body = (f"[vb]setpts=(PTS-STARTPTS)/{speed:.12f},fps=30,tpad=stop_mode=clone:stop_duration=0.1[vbody];"
            f"[ab]asetpts=PTS-STARTPTS,atempo={speed:.12f},apad=pad_dur=0.1[abody]")
    if boundary:
        graph = (f"[0:v]split[vi][vx];[0:a]asplit[ai][ax];"
                 f"[vi]trim=end={boundary:.9f},setpts=PTS-STARTPTS,fps=30[vintro];"
                 f"[ai]atrim=end={boundary:.9f},asetpts=PTS-STARTPTS[aintro];"
                 f"[vx]trim=start={boundary:.9f}[vb];[ax]atrim=start={boundary:.9f}[ab];"
                 + body + ";[vintro][aintro][vbody][abody]concat=n=2:v=1:a=1[v][a]")
    else:
        graph = "[0:v]null[vb];[0:a]anull[ab];" + body + ";[vbody]null[v];[abody]anull[a]"
    fd, name = tempfile.mkstemp(prefix="duration_", suffix=".mp4", dir=path.parent)
    os.close(fd)
    temp = Path(name)
    original_text, srt = None, None
    try:
        command = [str(ffmpeg), "-y", "-i", str(path), "-filter_complex_threads", "1",
                   "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", str(target),
                   "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-threads", "2",
                   "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temp)]
        result = run(command, timeout=max(7200, int(target * 12)), job_id=job_id)
        if result is None or result.returncode:
            raise RuntimeError("Échec de l'ajustement de durée ; export original conservé.")
        actual = probe_duration(temp, ffprobe)
        if abs(actual-target) > 0.10:
            raise RuntimeError(f"Durée exacte non validée : {actual:.3f}s au lieu de {target:.3f}s.")
        srt = Path(subtitle) if subtitle else None
        original_text = srt.read_text(encoding="utf-8-sig") if srt and srt.is_file() else None
        if original_text is not None:
            srt.with_suffix(".before_duration.srt").write_text(original_text, encoding="utf-8")
            srt.write_text(retime_srt(original_text, plan), encoding="utf-8")
        try:
            os.replace(temp, path)
        except OSError:
            # If Windows refuses replacement of an open MP4, keep its original
            # subtitle timing too. The pipeline reports failure, never success.
            if original_text is not None:
                srt.write_text(original_text, encoding="utf-8")
            raise
        return {**plan, "actual_seconds": actual, "adjusted": True, "within_one_second": True}
    finally:
        temp.unlink(missing_ok=True)
