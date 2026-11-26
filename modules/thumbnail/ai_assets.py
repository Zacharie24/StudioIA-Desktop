# -*- coding: utf-8 -*-
"""Éléments visuels HF pour les miniatures, avec détourage et repli sûr."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageFilter, ImageChops, ImageEnhance


def _slug(value: str, limit: int = 44) -> str:
    import unicodedata
    value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-zA-Z0-9]+", "_", value).strip("_").lower()
    return (value or "visuel")[:limit]


def prompt_for_element(subject: str, context: str, content_type: str, index: int) -> tuple[str, list[str]]:
    """Construit deux directions visuelles distinctes, sans texte dans l'image."""
    text = f"{subject} {context}".lower()
    is_prayer = any(word in text for word in ("prière", "priere", "prayer", "psaume", "dieu")) or content_type == "priere"
    is_kids = any(word in text for word in ("enfant", "kids", "conte", "child")) or content_type == "kids"
    palettes = ("deep midnight blue with a small warm amber light", "dark forest green with muted bronze highlights")
    palette = palettes[(index - 1) % len(palettes)]
    if is_kids:
        object_desc = ("a curious small fox carrying a glowing star, friendly storybook character" if index == 1
                       else "a moonlit paper boat floating among tiny fireflies, whimsical children's illustration")
        keywords = ["children story", "gentle character", "moonlight", "illustration"]
        style = "high quality cinematic children's book illustration, appealing expressive character, polished details"
    elif is_prayer:
        object_desc = ("a single realistic candle with a visible gentle flame in an aged brass holder" if index == 1
                       else "a closed well-worn Bible on a dark wooden table beside a small olive branch")
        keywords = ["prayer", "candlelight", "quiet", "devotional still life"]
        style = "photorealistic cinematic devotional still life, natural materials, soft chiaroscuro, calm and respectful"
    elif any(word in text for word in ("story", "histoire", "what if", "mystère", "mystery")):
        object_desc = ("one young traveler seen from behind at the edge of a misty forest path" if index == 1
                       else "an old brass compass resting beside a torn map under moody window light")
        keywords = ["storytelling", "cinematic", "mystery", "dramatic scene"]
        style = "cinematic realistic storytelling still, specific narrative detail, natural light, rich depth"
    else:
        object_desc = ("a dramatic close-up of a meaningful object related to the subject" if index == 1
                       else "a contrasting contextual detail related to the subject")
        keywords = ["editorial", "cinematic", "subject detail"]
        style = "photorealistic cinematic editorial still, believable detail, refined lighting"
    # Magenta matte is removed locally. Keep the object inside the central area
    # with generous margins so feathering/compositing never clips its silhouette.
    prompt = (
        f"Isolated foreground element for a video thumbnail about: {subject}. Context: {context[:360]}. "
        f"Show only {object_desc}. {style}. Palette: {palette}. "
        "Single subject, centered, full object visible, clean silhouette, crisp detail. "
        "Background must be a perfectly flat uniform pure chroma key magenta (#FF00FF), "
        "no shadows on background, no gradients, no text, no letters, no watermark, no collage."
    )
    return prompt, keywords


def _remove_magenta(image: Image.Image) -> Image.Image:
    """Convert a flat magenta matte to alpha; preserve native alpha when present."""
    original_alpha = image.getchannel("A").getextrema() if "A" in image.getbands() else None
    rgba = image.convert("RGBA")
    pixels = rgba.load()
    width, height = rgba.size
    matte = Image.new("L", rgba.size, 0)
    mp = matte.load()
    detected = 0
    for y in range(height):
        for x in range(width):
            r, g, b, old_a = pixels[x, y]
            # Soft threshold protects anti-aliased edges while rejecting the
            # saturated magenta background. Existing transparent models pass through.
            magenta = min(r, b) - g
            alpha = max(0, min(255, int((105 - magenta) * 2.2)))
            if r > 150 and b > 145 and g < 115:
                detected += 1
                pixels[x, y] = (r, g, b, min(old_a, alpha))
                mp[x, y] = min(old_a, alpha)
            else:
                mp[x, y] = old_a
    if detected < width * height * 0.01 and original_alpha in (None, (255, 255)):
        # No matte and no alpha: do not pretend this is a cutout.
        return Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    # Slight feather keeps the object integrated with photographic backgrounds.
    feather = matte.filter(ImageFilter.GaussianBlur(max(0.6, min(width, height) / 700)))
    rgba.putalpha(ImageChops.darker(rgba.getchannel("A"), feather))
    bbox = rgba.getbbox()
    return rgba.crop(bbox) if bbox else rgba


def prepare_element(source: str | Path, dest: str | Path) -> bool:
    """Normalize an HF image to a transparent PNG; return false if no usable cutout."""
    try:
        with Image.open(source) as opened:
            rgba = _remove_magenta(opened.copy())
        if rgba.getchannel("A").getextrema() == (0, 0):
            return False
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        rgba.save(dest, "PNG", optimize=True)
        return True
    except Exception:
        return False


def composite_elements(base: Image.Image, assets: list[dict], content_type: str) -> Image.Image:
    """Blend isolated PNGs into the scene with feathered scale, grade and shadow."""
    if not assets:
        return base
    result = base.convert("RGBA")
    width, height = result.size
    # Keep clear text-safe space; positions are echoed in the PhotoCraft SVG.
    placements = [
        (0.72, 0.47, 0.34, 0.70),
        (0.20, 0.52, 0.24, 0.54),
        (0.80, 0.70, 0.20, 0.48),
    ]
    if content_type == "short":
        placements = [(0.75, 0.48, 0.56, 0.34), (0.23, 0.63, 0.38, 0.30), (0.80, 0.76, 0.30, 0.25)]
    for index, asset in enumerate(assets[:3]):
        path = Path(str(asset.get("cutout") or ""))
        if not path.is_file():
            continue
        try:
            element = Image.open(path).convert("RGBA")
            cx, cy, width_ratio, opacity = placements[index]
            max_w, max_h = int(width * width_ratio), int(height * 0.72)
            element.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            # Gentle tint harmonizes separate generations with the chosen scene.
            rgb = ImageEnhance.Color(element.convert("RGB")).enhance(0.82)
            rgb = ImageEnhance.Contrast(rgb).enhance(0.96)
            rgb.putalpha(element.getchannel("A"))
            element = rgb
            alpha = element.getchannel("A").point(lambda value: int(value * opacity))
            element.putalpha(alpha)
            x, y = int(width * cx - element.width / 2), int(height * cy - element.height / 2)
            # Soft shadow is painted separately and follows the alpha silhouette.
            shadow_alpha = alpha.filter(ImageFilter.GaussianBlur(max(5, width // 120))).point(lambda v: int(v * .48))
            shadow = Image.new("RGBA", element.size, (0, 0, 0, 0))
            shadow.putalpha(shadow_alpha)
            result.alpha_composite(shadow, (x + max(3, width // 180), y + max(4, height // 100)))
            result.alpha_composite(element, (x, y))
        except Exception:
            continue
    return result


def generate_thumbnail_assets(project_path: Path, *, subject: str, context: str,
                              content_type: str, language: str, max_assets: int = 2) -> list[dict]:
    """Generate bounded HF image elements; failures return [] and never fail video."""
    from core import paths
    config = paths.lire_config() or {}
    hf = dict(config.get("huggingface") or {})
    model = str(hf.get("image_model") or "").strip()
    route = str(hf.get("image_route") or "public_then_paid").lower()
    public_ready = bool(hf.get("public_image_space_url")) and route in {"public", "public_then_paid"}
    paid_ready = bool(model) and route in {"paid", "public_then_paid"}
    if not (public_ready or paid_ready) or hf.get("thumbnail_ai_assets_enabled", True) is False:
        return []
    try:
        from modules.hf_direct import get_hf_api
        client = get_hf_api()
        if paid_ready and not client.api_key and not public_ready:
            return []
    except Exception:
        return []

    out_dir = Path(project_path) / "thumbnail" / "ai_assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    assets: list[dict] = []
    for index in range(1, max(1, min(3, int(max_assets))) + 1):
        prompt, keywords = prompt_for_element(subject, context, content_type, index)
        stem = f"{index:02d}_{_slug(subject)}_{_slug(keywords[0])}"
        source = out_dir / f"{stem}_source.png"
        cutout = out_dir / f"{stem}.png"
        try:
            if not cutout.is_file():
                payload = client.generate_image(prompt, width=768, height=768)
                source.write_bytes(payload)
                if not prepare_element(source, cutout):
                    source.unlink(missing_ok=True)
                    continue
            asset = {"source": str(source), "cutout": str(cutout), "keywords": keywords,
                     "prompt": prompt, "provider": "Hugging Face Inference"}
            assets.append(asset)
            try:
                from modules.images.visual_library import register_image
                register_image(cutout, keywords=keywords + [subject], provider="huggingface-thumbnail",
                               prompt=prompt, project_id=Path(project_path).name, scene=index)
            except Exception:
                pass
        except Exception:
            # A missing provider, exhausted quota, or failed generation is
            # non-fatal: the existing background remains a valid thumbnail.
            continue
    manifest = {"version": 1, "created_at": datetime.now().isoformat(),
                "provider": "Hugging Face Inference", "subject": subject,
                "keywords": list(dict.fromkeys([subject] + [kw for asset in assets for kw in asset["keywords"]])),
                "assets": assets}
    try:
        (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return assets


def copy_assets_to_package(assets: list[dict], package_dir: Path) -> list[dict]:
    """Copy independent PNG layers into the portable PhotoCraft package."""
    package_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for index, asset in enumerate(assets, 1):
        source = Path(str(asset.get("cutout") or ""))
        if not source.is_file():
            continue
        target = package_dir / f"visual_{index:02d}.png"
        if source.resolve() != target.resolve():
            shutil.copy2(source, target)
        copied.append({**asset, "cutout": str(target), "package_source": target.name})
    return copied
