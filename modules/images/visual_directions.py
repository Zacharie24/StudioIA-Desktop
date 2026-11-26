"""Directions visuelles déterministes pour éviter les images HF uniformes."""

from __future__ import annotations

import hashlib


_DIRECTIONS = (
    {
        "look": "photorealistic cinematic night photography",
        "palette": "deep navy shadows, warm amber candlelight and subtle gold highlights",
        "composition": "wide establishing composition with negative space",
    },
    {
        "look": "high-detail realistic dawn landscape photography",
        "palette": "misty sage green, soft ivory fog and muted sunrise gold",
        "composition": "layered depth with a distant focal point",
    },
    {
        "look": "intimate documentary-style interior photograph",
        "palette": "walnut brown, flame orange, charcoal black and gentle cream light",
        "composition": "close environmental detail, not a centered portrait",
    },
    {
        "look": "realistic atmospheric forest and rain photography",
        "palette": "emerald green, cool graphite, wet stone and restrained silver light",
        "composition": "a calm diagonal leading line through the scene",
    },
    {
        "look": "cinematic blue-hour ocean or mountain photography",
        "palette": "slate blue, soft indigo, silver reflections and a single warm accent",
        "composition": "open horizon with a quiet symbolic detail",
    },
)


def visual_direction(seed: str, variation: int = 0) -> dict[str, str]:
    """Retourne une direction distincte et stable pour une scène donnée."""
    digest = hashlib.sha256(f"{seed}|{variation}".encode("utf-8")).hexdigest()
    item = _DIRECTIONS[int(digest[:8], 16) % len(_DIRECTIONS)]
    return dict(item)
