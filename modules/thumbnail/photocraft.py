# -*- coding: utf-8 -*-
"""Passerelle PhotoCraft pour les miniatures Zach Prod.

Le rendu PNG reste fiable même si PhotoCraft n'est pas installé. En parallèle,
ce module produit un paquet SVG + manifeste de calques que PhotoCraft ouvre
directement. PhotoCraft peut ensuite transformer ce paquet en PSD ou en
``.pcraft`` sans dépendre de GIMP/XCF.

Les modèles ci-dessous sont créés pour Zach Prod : aucun PSD tiers n'est
copié ni redistribué, ce qui évite de mélanger des licences inconnues dans les
exports automatiques.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


TEMPLATES: dict[str, dict[str, str]] = {
    "prayer_candle_editorial": {
        "name": "Prière — bougies éditoriales", "family": "prayer",
        "composition": "priere_editoriale", "description": "Titre monumental, lueur chaude et badges discrets.",
    },
    "prayer_midnight_arc": {
        "name": "Prière — nuit et arc", "family": "prayer",
        "composition": "arc_doux", "description": "Titre en arc doux, ambiance bleue nocturne.",
    },
    "prayer_gold_altar": {
        "name": "Prière — or et autel", "family": "prayer",
        "composition": "centre_cinema", "description": "Hiérarchie centrale et accent doré sobre.",
    },
    "prayer_emerald_peace": {
        "name": "Prière — paix émeraude", "family": "prayer",
        "composition": "bloc_bas", "description": "Image dominante, texte protégé dans le tiers inférieur.",
    },
    "story_cinematic_split": {
        "name": "Storytelling — affiche cinéma", "family": "story",
        "composition": "titre_gauche", "description": "Zone personnage à droite, texte à gauche.",
    },
    "story_mystery_quote": {
        "name": "Storytelling — citation mystérieuse", "family": "story",
        "composition": "bloc_bas", "description": "Grande image, question ou citation concise dans un bandeau bas.",
    },
    "explainer_signal": {
        "name": "Information — signal clair", "family": "explainer",
        "composition": "titre_gauche", "description": "Titre bref à gauche et repère graphique à droite.",
    },
    "testimony_velvet": {
        "name": "Témoignage — velours", "family": "testimony",
        "composition": "centre_cinema", "description": "Composition premium, calme, avec signature discrète.",
    },
    "kids_starlight": {
        "name": "Enfants — ciel étoilé", "family": "kids",
        "composition": "arc_doux", "description": "Titres doux, grand contraste et espace pour personnage.",
    },
    "minimal_editorial": {
        "name": "Minimal — éditorial", "family": "general",
        "composition": "centre_cinema", "description": "Très peu d'éléments, lisible à petite taille.",
    },
}


def list_templates() -> list[dict[str, str]]:
    """Liste sûre pour les API/UI, sans exposer le dictionnaire mutable."""
    return [{"key": key, **value} for key, value in TEMPLATES.items()]


def choose_template(data: dict[str, Any], content_type: str,
                    recent_keys: list[str] | None = None) -> str:
    requested = str(data.get("thumbnail_template") or "").strip()
    if requested in TEMPLATES:
        return requested
    content = str(data.get("type_contenu") or "").lower()
    subject = str(data.get("sujet") or "").lower()
    if any(word in f"{content} {subject}" for word in ("enfant", "kids", "conte")):
        family = ["kids_starlight"]
    elif any(word in f"{content} {subject}" for word in ("histoire", "story", "what if", "mystère")):
        family = ["story_cinematic_split", "story_mystery_quote"]
    elif "priere" in content or "prière" in subject or "prayer" in subject:
        family = (["prayer_candle_editorial", "prayer_gold_altar", "prayer_emerald_peace"]
                  if content_type == "long_video" else
                  ["prayer_midnight_arc", "prayer_gold_altar", "prayer_emerald_peace"])
    else:
        family = ["minimal_editorial", "explainer_signal", "testimony_velvet"]
    recent = set((recent_keys or [])[-2:])
    choices = [key for key in family if key not in recent] or family
    import random
    return random.choice(choices)


def _photocraft_candidates() -> list[Path]:
    project_root = Path(__file__).resolve().parents[2]
    roots = [
        # Version compilée et livrée avec Zach Prod.  Elle est prioritaire sur
        # le PATH afin que le bouton "ouvrir dans PhotoCraft" utilise toujours
        # l'éditeur graphique plutôt que le CLI sans interface.
        project_root / "tools" / "photocraft" / "photocraft.exe",
        project_root / "tools" / "photocraft" / "photocraft-cli.exe",
        Path(r"C:\Program Files\PhotoCraft\PhotoCraft.exe"),
        Path(r"C:\Program Files\ArtCraft\PhotoCraft.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "PhotoCraft" / "PhotoCraft.exe",
    ]
    return [path for path in roots if str(path) and path.is_file()]


def find_photocraft() -> str:
    """Retourne l'exécutable ou CLI PhotoCraft, vide si non installé."""
    for candidate in _photocraft_candidates():
        return str(candidate)
    return shutil.which("photocraft") or shutil.which("photocraft-cli") or ""


def _esc(value: Any) -> str:
    return html.escape(" ".join(str(value or "").split()), quote=True)


def _svg_template(width: int, height: int, title: str, subtitle: str, cta: str,
                  channel: str, template: dict[str, str], has_background: bool,
                  image_layers: list[dict[str, Any]] | None = None) -> str:
    """Un SVG structuré : PhotoCraft l'ouvre comme formes vectorielles.

    Les groupes sont également documentés dans le manifeste afin que Studio IA
    puisse régénérer les textes sans manipuler un fichier propriétaire.
    """
    is_vertical = height > width
    title_size = int(min(width, height) * (0.085 if is_vertical else 0.105))
    sub_size = int(title_size * 0.34)
    cta_size = int(title_size * 0.30)
    composition = template["composition"]
    x, title_anchor = width // 2, "middle"
    title_y = int(height * (0.28 if is_vertical else 0.34))
    sub_y = int(height * .66)
    cta_y = int(height * .80)
    panel = ""
    if composition == "titre_gauche":
        x, title_anchor = int(width * .10), "start"
        title_y, sub_y, cta_y = int(height * .37), int(height * .69), int(height * .82)
    elif composition == "bloc_bas":
        title_y, sub_y, cta_y = int(height * .58), int(height * .76), int(height * .88)
        panel = f'<rect x="0" y="{int(height*.46)}" width="{width}" height="{int(height*.54)}" fill="#05090d" opacity=".58"/>'
    elif composition == "priere_editoriale":
        title_y, sub_y, cta_y = int(height * .27), int(height * .65), int(height * .81)
        panel = f'<rect x="{int(width*.10)}" y="{int(height*.15)}" width="{int(width*.80)}" height="{int(height*.72)}" rx="22" fill="#080706" opacity=".35" stroke="#e6bb73" stroke-opacity=".32"/>'
    safe_x, safe_y = int(width * .07), int(height * .07)
    accent = "#e6bb73" if template["family"] == "prayer" else "#84c5d0"
    placements = ([(.72, .47, .34, .70), (.20, .52, .24, .54), (.80, .70, .20, .48)]
                  if not is_vertical else
                  [(.75, .48, .56, .34), (.23, .63, .38, .30), (.80, .76, .30, .25)])
    image_svg = []
    for index, layer in enumerate((image_layers or [])[:3]):
        source = Path(str(layer.get("cutout") or ""))
        name = str(layer.get("package_source") or source.name or f"visual_{index+1:02d}.png")
        cx, cy, wr, opacity = placements[index]
        iw, ih = int(width * wr), int(height * .72)
        image_svg.append(
            f'<image id="AI_VISUAL_{index+1}" href="{_esc(name)}" '
            f'x="{int(width*cx-iw/2)}" y="{int(height*cy-ih/2)}" '
            f'width="{iw}" height="{ih}" opacity="{opacity}" preserveAspectRatio="xMidYMid meet"/>'
        )
    image_svg = "".join(image_svg)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <g id="BACKGROUND">{f'<image href="background.png" width="{width}" height="{height}" preserveAspectRatio="xMidYMid slice"/>' if has_background else f'<rect width="{width}" height="{height}" fill="#071019"/>'}{image_svg}{panel}</g>
  <g id="SAFE_AREA"><rect x="{safe_x}" y="{safe_y}" width="{width-safe_x*2}" height="{height-safe_y*2}" fill="none" stroke="#ffffff" stroke-opacity=".16" stroke-dasharray="9 8"/></g>
  <g id="TITLE"><text x="{x}" y="{title_y}" fill="#f4ead2" stroke="#17110b" stroke-width="4" paint-order="stroke" font-family="Impact, Arial Black, sans-serif" font-size="{title_size}" text-anchor="{title_anchor}">{_esc(title)}</text></g>
  <g id="ACCENT"><rect x="{int(width*.10) if title_anchor == 'start' else int(width*.18)}" y="{title_y+int(title_size*.26)}" width="{int(width*.46) if title_anchor == 'start' else int(width*.64)}" height="4" rx="2" fill="{accent}"/></g>
  <g id="SUBTITLE"><text x="{x}" y="{sub_y}" fill="#f3eee3" font-family="Arial, sans-serif" font-size="{sub_size}" text-anchor="{title_anchor}">{_esc(subtitle)}</text></g>
  <g id="CTA"><rect x="{int(width*.34)}" y="{cta_y-int(cta_size)}" width="{int(width*.32)}" height="{int(cta_size*1.7)}" rx="18" fill="#101a1d" stroke="{accent}" stroke-width="3"/><text x="{x}" y="{cta_y}" fill="#ffffff" font-family="Arial Black, sans-serif" font-size="{cta_size}" text-anchor="middle">{_esc(cta)}</text></g>
  <g id="CHANNEL"><text x="{width-safe_x}" y="{height-safe_y}" fill="#ffffff" opacity=".8" font-family="Arial, sans-serif" font-size="{max(18, int(width*.018))}" text-anchor="end">{_esc(channel)}</text></g>
</svg>'''


def create_project(project_path: Path, *, width: int, height: int, title: str,
                   subtitle: str, cta: str, channel: str, template_key: str,
                   background: Path | None, preview: Path, metadata: dict[str, Any],
                   image_layers: list[dict[str, Any]] | None = None) -> dict[str, Path | str]:
    """Écrit un paquet PhotoCraft éditable à côté du PNG exporté."""
    template_key = template_key if template_key in TEMPLATES else "minimal_editorial"
    template = TEMPLATES[template_key]
    out_dir = Path(project_path) / "thumbnail" / "photocraft"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Le fond est copié dans le paquet : il reste lié au bon projet même si
    # le dossier d'images source est ensuite réorganisé.
    local_background = out_dir / "background.png"
    if background and Path(background).is_file():
        shutil.copy2(background, local_background)
    packaged_layers = []
    if image_layers:
        from modules.thumbnail.ai_assets import copy_assets_to_package
        packaged_layers = copy_assets_to_package(image_layers, out_dir)
    svg_path = out_dir / "thumbnail_template.svg"
    svg_path.write_text(
        _svg_template(width, height, title, subtitle, cta, channel, template,
                      local_background.is_file(), packaged_layers),
        encoding="utf-8",
    )

    manifest = {
        "format": "zach-prod-photocraft-template/v1",
        "created_at": datetime.now().isoformat(),
        "photocraft": {"required": "PhotoCraft desktop or photocraft-cli", "editable_source": svg_path.name},
        "template": {"key": template_key, **template},
        "canvas": {"width": width, "height": height},
        "layers": [
            {"name": "BACKGROUND", "source": local_background.name if local_background.is_file() else None},
            *[{"name": f"AI_VISUAL_{index}", "source": layer["package_source"],
               "keywords": layer.get("keywords", []), "editable": True}
              for index, layer in enumerate(packaged_layers, 1)],
            {"name": "TITLE", "text": title, "editable": True},
            {"name": "ACCENT", "editable": True},
            {"name": "SUBTITLE", "text": subtitle, "editable": True},
            {"name": "CTA", "text": cta, "editable": True},
            {"name": "CHANNEL", "text": channel, "editable": True},
        ],
        "preview": str(preview),
        "metadata": metadata,
    }
    manifest_path = out_dir / "thumbnail.photocraft.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"directory": out_dir, "svg": svg_path, "manifest": manifest_path, "template_key": template_key}


def open_project(project_path: Path) -> tuple[bool, int, str]:
    """Lance PhotoCraft sur le SVG modifiable, sans bloquer le serveur."""
    executable = find_photocraft()
    svg = Path(project_path) / "thumbnail" / "photocraft" / "thumbnail_template.svg"
    if not svg.is_file():
        return False, 0, "Projet PhotoCraft introuvable. Régénère d'abord la miniature."
    if not executable:
        return False, 0, "PhotoCraft n'est pas installé ou son exécutable n'est pas détecté."
    try:
        process = subprocess.Popen(
            [executable, str(svg)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        return True, process.pid, "PhotoCraft lancé avec le modèle éditable."
    except OSError as exc:
        return False, 0, f"Impossible de lancer PhotoCraft : {exc}"
