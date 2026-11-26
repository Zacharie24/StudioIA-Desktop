"""HyperFrames bridge for Studio IA.

HyperFrames is intentionally an optional finishing renderer.  Studio IA first
creates a valid local FFmpeg video; HyperFrames may then dress a short video
with an HTML/CSS motion package.  A missing Node/Chrome render, a timeout, or
an invalid output never invalidates the original export.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


PRESETS: dict[str, dict[str, Any]] = {
    "prayer-gold": {"label": "Prière lumineuse", "accent": "#d7b46a", "accent2": "#fff1bd", "ink": "#10131d", "caption": "serif"},
    "prayer-midnight": {"label": "Veillée de prière", "accent": "#9bb7ff", "accent2": "#e9efff", "ink": "#080b18", "caption": "serif"},
    "prayer-candle": {"label": "Prière du soir", "accent": "#e6a86a", "accent2": "#fff0d6", "ink": "#160d0a", "caption": "serif"},
    "prayer-emerald": {"label": "Paix & espérance", "accent": "#62d7b5", "accent2": "#e7fff7", "ink": "#071511", "caption": "serif"},
    "story-cinematic": {"label": "Une histoire à découvrir", "accent": "#a88cff", "accent2": "#f2ecff", "ink": "#100b1c", "caption": "sans"},
    "story-warm": {"label": "Un récit pour réfléchir", "accent": "#f19b72", "accent2": "#fff0e9", "ink": "#1b0d09", "caption": "sans"},
    "kids-storybook": {"label": "Il était une fois", "accent": "#ffbc57", "accent2": "#fff5d8", "ink": "#24180a", "caption": "rounded"},
    "kids-starlight": {"label": "Une aventure merveilleuse", "accent": "#77b7ff", "accent2": "#e8f3ff", "ink": "#081326", "caption": "rounded"},
    "explainer-electric": {"label": "À savoir", "accent": "#66d7ff", "accent2": "#e4faff", "ink": "#06141c", "caption": "sans"},
    "explainer-signal": {"label": "Idée essentielle", "accent": "#91f0a6", "accent2": "#ecffef", "ink": "#07170d", "caption": "sans"},
    "testimony-velvet": {"label": "Une parole qui relève", "accent": "#e28ebe", "accent2": "#ffe7f3", "ink": "#210813", "caption": "serif"},
    "minimal-editorial": {"label": "À retenir", "accent": "#b7c5e9", "accent2": "#f4f7ff", "ink": "#0c101b", "caption": "sans"},
}


def _normalise(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def choose_preset(project: dict[str, Any], *, is_short: bool | None = None) -> dict[str, Any]:
    """Choose a stable, relevant visual preset without asking the creator."""
    content_type = _normalise(project.get("type_contenu"))
    subject = _normalise(project.get("sujet") or project.get("nom_lisible") or project.get("titre"))
    style = _normalise(project.get("visual_style"))
    if is_short is None:
        is_short = bool(project.get("short") or project.get("format") == "short")

    if "nocturnal" in style or any(word in subject for word in ("nuit", "soir", "dormir", "night", "sleep")):
        pool = ("prayer-midnight", "prayer-candle")
    elif any(word in content_type + " " + subject for word in ("enfant", "kids", "child", "conte", "histoire enfant")):
        pool = ("kids-storybook", "kids-starlight")
    elif any(word in content_type + " " + subject for word in ("story", "histoire", "récit", "recit", "what if")):
        pool = ("story-cinematic", "story-warm")
    elif any(word in content_type + " " + subject for word in ("fait", "fact", "savoir", "explication", "information")):
        pool = ("explainer-electric", "explainer-signal")
    elif any(word in content_type + " " + subject for word in ("temoign", "témoign")):
        pool = ("testimony-velvet",)
    elif "priere" in content_type or "prière" in content_type or any(word in subject for word in ("prière", "priere", "psaume", "jesus", "jésus")):
        pool = ("prayer-gold", "prayer-emerald", "prayer-candle")
    else:
        pool = ("minimal-editorial", "explainer-electric", "story-cinematic") if is_short else ("minimal-editorial", "story-cinematic")

    key = f"{content_type}|{subject}|{style}|{is_short}".encode("utf-8")
    preset_id = pool[int(hashlib.sha256(key).hexdigest(), 16) % len(pool)]
    return {"id": preset_id, **PRESETS[preset_id], "is_short": bool(is_short)}


def apply_ffmpeg_preset(config: dict[str, Any], project: dict[str, Any], *, is_short: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return safe FFmpeg-side defaults so every video benefits immediately."""
    preset = choose_preset(project, is_short=is_short)
    enriched = dict(config or {})
    enriched["scene_fades"] = True
    enriched["subtitle_max_chars"] = min(int(enriched.get("subtitle_max_chars", 26) or 26), 24 if is_short else 28)
    enriched["subtitle_margin"] = max(float(enriched.get("subtitle_margin", 72) or 72), 92 if is_short else 72)
    enriched["hyperframes_preset"] = preset["id"]
    return enriched, preset


def _safe_filename(value: str) -> str:
    value = re.sub(r"[^\w.-]+", "_", value, flags=re.UNICODE).strip("._")
    return value[:80] or "studioia"


def _link_or_copy(source: Path, destination: Path) -> None:
    if destination.exists():
        destination.unlink()
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _composition_html(source_name: str, duration: float, title: str, preset: dict[str, Any], width: int, height: int) -> str:
    """A seek-safe single-scene HyperFrames composition.

    Captions remain generated by Studio IA/FFmpeg; this layer only adds a
    tasteful opening card, grade and safe top/bottom framing.
    That prevents duplicate subtitles and protects faces in the centre.
    """
    title = html.escape(title[:160] or "")
    label = html.escape(preset["label"])
    hero_end = min(2.8, max(1.6, duration / 6))
    outro_start = max(0.0, duration - min(2.2, duration / 5))
    return f'''<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width={width}, height={height}">
<style>
*{{box-sizing:border-box}}html,body,#root{{margin:0;width:{width}px;height:{height}px;overflow:hidden;background:{preset["ink"]};font-family:Inter,Arial,sans-serif}}
.clip{{position:absolute;inset:0}}.base{{width:100%;height:100%;object-fit:cover}}.veil{{background:linear-gradient(180deg,rgba(0,0,0,.32),transparent 25%,transparent 68%,rgba(0,0,0,.48));mix-blend-mode:multiply;pointer-events:none}}
.grain{{opacity:.12;background-image:radial-gradient(rgba(255,255,255,.8) .55px,transparent .7px);background-size:4px 4px;mix-blend-mode:soft-light}}
.glitch{{opacity:0;mix-blend-mode:screen;background:repeating-linear-gradient(0deg,rgba(255,255,255,.10) 0 1px,transparent 1px 5px);animation:glitch .16s steps(2) 5 .25s both;pointer-events:none}}
.hero{{display:flex;align-items:flex-start;padding:{int(height*.12)}px {int(width*.07)}px {int(height*.075)}px;color:{preset["accent2"]};background:linear-gradient(180deg,rgba(0,0,0,.64),transparent 78%);animation:hero {hero_end}s ease both}}
.hero-card{{max-width:{int(width*.78)}px;border-left:8px solid {preset["accent"]};padding-left:30px;text-shadow:0 3px 18px rgba(0,0,0,.8)}}.eyebrow{{color:{preset["accent"]};font-size:{max(25,int(width*.029))}px;font-weight:800;letter-spacing:.12em;text-transform:uppercase;margin-bottom:16px}}.title{{font-size:{max(42,int(width*.062))}px;line-height:1.03;font-weight:850;letter-spacing:-.035em}}
.signature{{display:flex;align-items:center;justify-content:center;padding:{int(height*.06)}px;color:{preset["accent2"]};font-size:{max(22,int(width*.026))}px;font-weight:750;letter-spacing:.08em;text-transform:uppercase;background:linear-gradient(0deg,rgba(0,0,0,.75),transparent);animation:signature 2.2s ease both}}
@keyframes hero{{0%{{opacity:0;transform:translateY(34px)}}18%{{opacity:1;transform:none}}78%{{opacity:1}}100%{{opacity:0}}}}@keyframes signature{{0%{{opacity:0}}28%{{opacity:1}}100%{{opacity:1}}}}@keyframes glitch{{0%{{opacity:0;transform:translateX(0)}}35%{{opacity:.55;transform:translateX(-10px)}}60%{{opacity:.26;transform:translateX(8px)}}100%{{opacity:0;transform:none}}}}
</style></head><body><main id="root" data-composition-id="studioia" data-start="0" data-duration="{duration:.3f}" data-width="{width}" data-height="{height}">
<video class="clip base" data-start="0" data-duration="{duration:.3f}" data-track-index="0" src="assets/{source_name}" playsinline></video><div class="clip veil" data-start="0" data-duration="{duration:.3f}" data-track-index="1"></div><div class="clip grain" data-start="0" data-duration="{duration:.3f}" data-track-index="2"></div><div class="clip glitch" data-start="0" data-duration="1.2" data-track-index="3"></div>
<section class="clip hero" data-start="0" data-duration="{hero_end:.3f}" data-track-index="3"><div class="hero-card"><div class="eyebrow">{label}</div><div class="title">{title}</div></div></section>
</main><script>window.__timelines=window.__timelines||{{}};window.__timelines.studioia={{seek:()=>{{}}}};</script></body></html>'''


def render_finish(
    video_path: str | Path,
    project_path: str | Path,
    project: dict[str, Any],
    *,
    duration_seconds: float,
    config: dict[str, Any],
    log=lambda message: None,
) -> dict[str, Any]:
    """Render a HyperFrames finishing pass when it is safe; never break export."""
    settings = dict((config or {}).get("hyperframes") or {})
    enabled = settings.get("enabled", "auto")
    max_seconds = float(settings.get("max_render_seconds", 90) or 90)
    if enabled is False or str(enabled).lower() in {"off", "false", "0"}:
        return {"status": "disabled"}
    if duration_seconds <= 0:
        return {"status": "skipped", "reason": "durée inconnue"}
    if enabled != "force" and duration_seconds > max_seconds:
        return {"status": "skipped", "reason": f"durée {duration_seconds:.0f}s > limite automatique {max_seconds:.0f}s"}

    source = Path(video_path)
    root = Path(project_path) / "hyperframes"
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    preset = choose_preset(project, is_short=duration_seconds <= 180)
    title = str(project.get("nom_lisible") or project.get("titre") or project.get("sujet") or "Studio IA")
    portrait = int(config.get("video_resolution", "1920x1080").split("x")[0]) < int(config.get("video_resolution", "1920x1080").split("x")[1])
    width, height = (1080, 1920) if portrait else (1920, 1080)
    source_asset = assets / "source.mp4"
    candidate = root / "render.mp4"
    metadata = {"preset": preset, "source": str(source), "duration_seconds": duration_seconds, "renderer": "hyperframes"}
    try:
        _link_or_copy(source, source_asset)
        (root / "hyperframes.json").write_text(json.dumps({"$schema": "https://hyperframes.heygen.com/schema/hyperframes.json", "paths": {"assets": "assets"}}, indent=2), encoding="utf-8")
        (root / "preset.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "index.html").write_text(_composition_html("source.mp4", duration_seconds, title, preset, width, height), encoding="utf-8")
        timeout = int(settings.get("timeout_seconds", 900) or 900)
        workers = str(settings.get("workers", 1) or 1)
        # On Windows, npm exposes npx as a .cmd file. subprocess cannot
        # execute the extensionless shell shim directly, hence this explicit
        # choice instead of the usual POSIX ``npx`` name.
        npx = "npx.cmd" if os.name == "nt" else "npx"
        cmd = [npx, "--yes", "hyperframes", "render", ".", "--output", str(candidate), "--quality", settings.get("quality", "standard"), "--workers", workers, "--no-browser-gpu", "--low-memory-mode", "--quiet"]
        log(f"HyperFrames : preset {preset['id']} · finition HTML/CSS…")
        env = os.environ.copy()
        env["HYPERFRAMES_SKIP_SKILLS"] = "1"
        result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
        if result.returncode != 0 or not candidate.is_file() or candidate.stat().st_size < 1024:
            return {"status": "fallback", "preset": preset["id"], "reason": (result.stderr or result.stdout or "rendu non produit")[-500:]}
        # Le rendu final remplace directement le master.  Les anciennes
        # versions conservaient ``.ffmpeg-source.mp4`` et ``render.mp4`` :
        # cela triplait inutilement l'espace utilisé pour un seul Short.
        # Le candidat a déjà été validé ci-dessus, il n'est donc pas utile de
        # conserver une copie vidéo intermédiaire.
        shutil.copy2(candidate, source)
        candidate.unlink(missing_ok=True)
        source_asset.unlink(missing_ok=True)
        return {"status": "rendered", "preset": preset["id"], "composition": str(root / "index.html")}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"status": "fallback", "preset": preset["id"], "reason": str(exc)}
