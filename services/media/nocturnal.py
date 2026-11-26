"""Opt-in nocturnal prayer style; small CPU-only visual checks, no paid AI.

Sampling is a brightness heuristic, not recognition of religious objects or
clothing. Existing source/metadata safety filters remain mandatory.
"""
import hashlib
import json
import subprocess
from pathlib import Path

STYLE = "prayer_nocturnal"
QUERIES = (
    "candle flame dark background still close up",
    "bible wooden table candlelight dark room",
    "open bible candle dark background",
)


def validate_style(value):
    value = str(value or "default")
    if value not in {"default", STYLE}:
        raise ValueError("Style visuel inconnu")
    return value


def cache_theme(query):
    return "nocturnal_" + hashlib.sha256(query.encode()).hexdigest()[:12]


def assess_frames(frames):
    """Reject unreadable black, bright scenes and large brightness jumps."""
    if len(frames) != 3 or any(len(f) != 2304 for f in frames):
        return False
    means = [sum(f) / len(f) for f in frames]
    return (all(7 <= m <= 105 for m in means)
            and max(means) - min(means) <= 35
            and all(sum(p > 210 for p in f) / len(f) < .20 for f in frames))


def verify_clip(filename):
    from core import paths
    try:
        clip = Path(filename)
        stat = clip.stat()
        fingerprint = [stat.st_size, stat.st_mtime_ns, 2]
        report = clip.with_suffix(".nocturnal.json")
        if report.exists():
            cached = json.loads(report.read_text(encoding="utf-8"))
            if cached.get("fingerprint") == fingerprint:
                return cached.get("accepted") is True
        probe = subprocess.run([str(paths.FFPROBE), "-v", "error", "-show_entries",
            "format=duration", "-of", "csv=p=0", str(clip)], capture_output=True,
            text=True, timeout=15, check=True)
        duration = min(30, float(probe.stdout.strip()))
        if duration < 3:
            return False
        frames = []
        for fraction in (.15, .5, .85):
            frame = subprocess.run([str(paths.FFMPEG), "-v", "error", "-threads", "1",
                "-ss", str(duration * fraction), "-i", str(clip), "-frames:v", "1",
                "-vf", "scale=64:36,format=gray", "-f", "rawvideo", "pipe:1"],
                capture_output=True, timeout=20, check=True)
            frames.append(frame.stdout)
        # Exclude still frames packaged as video. This light check cannot
        # certify slow motion; it only detects a completely static source.
        movement = any(sum(abs(a-b) for a,b in zip(frames[0], frame)) > 230
                       for frame in frames[1:])
        accepted = assess_frames(frames) and movement
        report.write_text(json.dumps({"fingerprint": fingerprint, "accepted": accepted,
            "method": "three_frame_luminance_not_semantic_recognition"}), encoding="utf-8")
        return accepted
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def prepare_loop(filename, ffmpeg, duration, runner, job_id=None):
    """Bake a short silent loop once, crossfading tail into head.

    Cutting the doubled xfade at [fade, duration] makes both ends meet at
    the same source instant. Never reverse a flame, never loop stock audio.
    """
    source = Path(filename)
    duration = min(30.0, float(duration))
    if duration < 3:
        raise ValueError("Clip nocturne trop court (minimum 3 secondes)")
    key = hashlib.sha256(f"{source.resolve()}:{source.stat().st_mtime_ns}:{source.stat().st_size}:v1".encode()).hexdigest()[:20]
    target = source.parent / "loops" / (key + ".mp4")
    if target.exists() and target.stat().st_size > 1024:
        return str(target)
    target.parent.mkdir(exist_ok=True)
    temporary = target.with_suffix(".partial.mp4")
    fade = min(1.5, duration / 4)
    graph = (f"[0:v]trim=duration={duration},setpts=PTS-STARTPTS,fps=25,"
             "scale=1280:720:force_original_aspect_ratio=decrease,"
             "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,split[a][b];"
             f"[a][b]xfade=transition=fade:duration={fade}:offset={duration-fade},"
             f"trim=start={fade}:end={duration},setpts=PTS-STARTPTS[v]")
    try:
        result = runner([str(ffmpeg), "-y", "-i", str(source), "-filter_complex_threads", "1",
            "-filter_complex", graph, "-map", "[v]", "-an", "-c:v", "libx264",
            "-preset", "fast", "-crf", "20", "-threads", "2", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(temporary)], timeout=600, job_id=job_id)
        if result is None or result.returncode != 0 or not temporary.exists():
            raise RuntimeError("Impossible de préparer la boucle nocturne")
        temporary.replace(target)
        return str(target)
    finally:
        temporary.unlink(missing_ok=True)
