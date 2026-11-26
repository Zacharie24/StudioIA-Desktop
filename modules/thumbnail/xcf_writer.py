# -*- coding: utf-8 -*-
"""
modules/thumbnail/xcf_writer.py — Écriture native de fichiers GIMP .xcf

Format XCF (GIMP) simplifié mais valide :
- Header XCFv001
- Calques dans l'ordre Z (BACKGROUND=0 ... EFFECTS=6)
- Chaque calque : nom, dimensions, mode (RGB/RGBA), données pixels (RLE)
- Parasites pour métadonnées (style_key, content_type, timestamp)

7 calques obligatoires (mission) :
  0. BACKGROUND  - image fond complète (opaque)
  1. PHOTO       - placeholder transparent (pour photo perso)
  2. CHARACTER   - placeholder transparent (pour personnage)
  3. TITLE       - texte titre (vectoriel/texte éditable)
  4. SUBTITLE    - texte verset/sous-titre
  5. LOGO        - logo chaîne ou placeholder transparent
  6. EFFECTS     - vignette/particules/overlays (avec alpha)
"""

import json
import struct
import zlib
from pathlib import Path
from datetime import datetime
from typing import List, Tuple, Optional

from PIL import Image

from modules.config.unified_config import get_gimp_layers, get_config


# --- Constantes XCF ---
XCF_MAGIC = b"gimp xcf "
XCF_VERSION = b"v001"

# Types de calque
LAYER_TYPE_RGB = 0
LAYER_TYPE_RGBA = 1
LAYER_TYPE_GRAY = 2
LAYER_TYPE_GRAYA = 3
LAYER_TYPE_INDEXED = 4
LAYER_TYPE_INDEXEDA = 5

# Mode de compression
COMPRESS_NONE = 0
COMPRESS_RLE = 1
COMPRESS_ZLIB = 2
COMPRESS_FRACTAL = 3  # jamais utilisé


def log(msg: str):
    print(f"[XCF_WRITER] {msg}")


class XCFWriter:
    """Écriture bas-niveau d'un fichier .xcf"""

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.layers = []  # liste de dicts layer
        self.parasites = []  # liste de (nom, data)
        self._fp = None

    def add_layer(self, name: str, img: Image.Image, mode: str = "RGBA",
                  visible: bool = True, opacity: int = 255,
                  offsets: Tuple[int, int] = (0, 0)):
        """Ajoute un calque à partir d'une image PIL."""
        if img.mode != mode:
            img = img.convert(mode)

        layer_type = LAYER_TYPE_RGBA if mode == "RGBA" else LAYER_TYPE_RGB
        layer = {
            "name": name,
            "width": self.width,
            "height": self.height,
            "type": layer_type,
            "visible": visible,
            "opacity": opacity,
            "offsets": offsets,
            "data": img.tobytes(),
            "mode": mode,
        }
        self.layers.append(layer)

    def add_parasite(self, name: str, data: bytes):
        """Ajoute un parasite (métadonnées)."""
        self.parasites.append((name, data))

    def _write_uint32(self, val: int):
        self._fp.write(struct.pack(">I", val))

    def _write_int32(self, val: int):
        self._fp.write(struct.pack(">i", val))

    def _write_string(self, s: str):
        b = s.encode("utf-8")
        self._write_uint32(len(b))
        self._fp.write(b)

    def _write_layer_tiles(self, layer_data: bytes, layer_type: int):
        """Écrit les tuiles d'un calque (une seule tuile = image complète)."""
        # Dans XCF simple, on écrit toute l'image comme une tuile
        # Largeur/Hauteur de la tuile = dimensions calque
        self._write_uint32(self.width)   # tile width
        self._write_uint32(self.height)  # tile height

        # Offset vers les données de la tuile (on écrit juste après)
        # Dans format simple : on écrit les données immédiatement
        # Format : [nb_channels * uint32 offsets] puis données
        channels = 4 if layer_type == LAYER_TYPE_RGBA else 3

        # Offsets des canaux (relatif au début des données de tuile)
        # On écrira les données RLE pour chaque canal
        data_offset = self._fp.tell() + channels * 4
        for _ in range(channels):
            self._write_uint32(data_offset)

        # Maintenant écrire les données RLE par canal
        # layer_data est en ordre RGBA ou RGB interleaved
        # On doit séparer par canal
        if layer_type == LAYER_TYPE_RGBA:
            channels_data = [
                layer_data[0::4],  # R
                layer_data[1::4],  # G
                layer_data[2::4],  # B
                layer_data[3::4],  # A
            ]
        else:
            channels_data = [
                layer_data[0::3],  # R
                layer_data[1::3],  # G
                layer_data[2::3],  # B
            ]

        for ch_data in channels_data:
            rle = self._rle_compress(ch_data)
            self._write_uint32(len(rle))
            self._fp.write(rle)

    def _rle_compress(self, data: bytes) -> bytes:
        """Compression RLE simple (format GIMP)."""
        if not data:
            return b""

        out = bytearray()
        i = 0
        n = len(data)

        while i < n:
            # Chercher une séquence répétée (min 3 octets)
            if i + 2 < n and data[i] == data[i+1] == data[i+2]:
                # Run length
                val = data[i]
                run_len = 3
                while i + run_len < n and data[i + run_len] == val and run_len < 127:
                    run_len += 1
                out.append(128 + run_len - 1)  # 129-255 = run de 2-128
                out.append(val)
                i += run_len
            else:
                # Données littérales
                start = i
                while i < n:
                    # Vérifier si prochaine séquence est un run
                    if i + 2 < n and data[i] == data[i+1] == data[i+2]:
                        break
                    i += 1
                    if i - start >= 127:
                        break
                length = i - start
                out.append(length - 1)  # 0-126 = 1-127 littéraux
                out.extend(data[start:i])

        return bytes(out)

    def save(self, filepath: Path):
        """Sauvegarde le fichier .xcf complet."""
        self._fp = open(filepath, "wb")

        try:
            # --- Header ---
            self._fp.write(XCF_MAGIC)
            self._fp.write(XCF_VERSION)
            self._write_uint32(self.width)
            self._write_uint32(self.height)
            self._write_uint32(LAYER_TYPE_RGB)  # type de base de l'image
            self._write_uint32(0)  # précision (0=non utilisé)
            self._write_string("GIMP 2.10")  # nom de l'application créatrice

            # --- Calques (dans l'ordre Z : 0=BACKGROUND en bas) ---
            # XCF attend les calques du HAUT vers le BAS dans le fichier
            # Mais on les a dans l'ordre Z (0=bas). On écrit dans l'ordre inverse.
            layer_count = len(self.layers)
            self._write_uint32(layer_count)

            # Écrire les headers de calques (offsets vers données)
            layer_offsets = []
            for layer in reversed(self.layers):  # haut vers bas
                layer_offsets.append(self._fp.tell())
                self._write_layer_header(layer)

            # Maintenant écrire les données de chaque calque
            for layer in reversed(self.layers):
                self._write_layer_tiles(layer["data"], layer["type"])

            # --- Parasites (métadonnées globales) ---
            parasite_count = len(self.parasites)
            self._write_uint32(parasite_count)
            for name, data in self.parasites:
                self._write_string(name)
                self._write_uint32(len(data))
                self._fp.write(data)

            # --- Fin de fichier ---
            self._write_uint32(0)  # fin (magic end marker)

        finally:
            self._fp.close()

    def _write_layer_header(self, layer: dict):
        """Écrit l'en-tête d'un calque."""
        # Nom
        self._write_string(layer["name"])

        # Dimensions & position
        self._write_int32(layer["offsets"][0])  # x offset
        self._write_int32(layer["offsets"][1])  # y offset
        self._write_uint32(layer["width"])
        self._write_uint32(layer["height"])

        # Type & propriétés
        self._write_uint32(layer["type"])  # 0=RGB, 1=RGBA, etc.
        self._write_uint32(1 if layer["visible"] else 0)  # visible
        self._write_uint32(layer["opacity"])  # 0-255
        self._write_uint32(0)  # mode fusion (0=normal)
        self._write_uint32(0)  # masque (0=pas de masque)
        self._write_uint32(0)  # masque appliqué
        self._write_uint32(0)  # masque visible
        self._write_uint32(0)  # décalage masque
        self._write_uint32(0)  # verrouillé
        self._write_uint32(0)  # verrouillé contenu
        self._write_uint32(0)  # verrouillé position
        self._write_uint32(0)  # verrouillé alpha

        # Parasites du calque (vide pour l'instant)
        self._write_uint32(0)

        # Données hiérarchie (pour groupes) - vide
        self._write_uint32(0)
        self._write_uint32(0)
        self._write_uint32(0)
        self._write_uint32(0)


def creer_xcf(png_path: Path, project_json: Path, output_xcf: Path,
              content_type: str, style_key: str = "6") -> Path:
    """
    Crée un fichier .xcf GIMP valide avec 7 calques nommés.

    Args:
        png_path: image finale thumbnail.png (BACKGROUND)
        project_json: thumbnail_project.json (métadonnées éléments)
        output_xcf: chemin de sortie .xcf
        content_type: "short" ou "long_video"
        style_key: clé de style utilisée

    Returns:
        Path du fichier .xcf créé
    """
    cfg = get_config()
    layers_config = cfg.thumbnail.gimp_layers
    W, H = cfg.thumbnail.short_width, cfg.thumbnail.short_height
    if content_type == "long_video":
        W, H = cfg.thumbnail.long_width, cfg.thumbnail.long_height

    log(f"Création XCF {W}x{H} pour {content_type}")

    # Charger image PNG (sera calque BACKGROUND)
    bg_img = Image.open(png_path).convert("RGBA")
    if bg_img.size != (W, H):
        bg_img = bg_img.resize((W, H), Image.LANCZOS)

    # Charger métadonnées projet pour textes
    with open(project_json, "r", encoding="utf-8") as f:
        proj = json.load(f)

    # Charger style depuis meta_json (généré par unified_thumbnail avec bon format)
    meta_json_path = project_json.parent / "thumbnail_meta.json"
    style_data = {}
    if meta_json_path.exists():
        with open(meta_json_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
            style_data = {
                "titre": meta.get("style_titre", (255, 255, 255)),
                "sous": meta.get("style_sous", (200, 200, 200)),
                "accent": meta.get("style_accent", (100, 200, 255)),
            }

    # Fallback : utiliser config unifiée (format différent : couleur_titre, couleur_verset, couleur_cta)
    if not style_data:
        cfg_style = cfg.thumbnail.styles.get(style_key, cfg.thumbnail.styles["6"])
        style_data = {
            "titre": cfg_style.get("couleur_titre", (255, 255, 255)),
            "sous": cfg_style.get("couleur_verset", (200, 200, 200)),
            "accent": cfg_style.get("couleur_cta", (100, 200, 255)),
        }

    writer = XCFWriter(W, H)

    # 0. BACKGROUND - image fond complète (opaque)
    writer.add_layer("BACKGROUND", bg_img.convert("RGB"), mode="RGB", opacity=255)

    # 1. PHOTO - placeholder transparent
    photo_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    writer.add_layer("PHOTO", photo_layer, mode="RGBA", opacity=255)

    # 2. CHARACTER - placeholder transparent
    char_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    writer.add_layer("CHARACTER", char_layer, mode="RGBA", opacity=255)

    # 3. TITLE - texte titre (on dessine le texte sur fond transparent)
    title_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _dessiner_texte_sur_calque(title_img, proj, "Titre Principal", style_data["titre"], W, H)
    writer.add_layer("TITLE", title_img, mode="RGBA", opacity=255)

    # 4. SUBTITLE - texte verset
    subtitle_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _dessiner_texte_sur_calque(subtitle_img, proj, "Verset/Bandeau", style_data["sous"], W, H)
    writer.add_layer("SUBTITLE", subtitle_img, mode="RGBA", opacity=255)

    # 5. LOGO - logo ou placeholder
    logo_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    logo_elem = next((e for e in proj.get("elements", []) if e.get("nom") == "Nom chaine"), None)
    if logo_elem and logo_elem.get("contenu"):
        # Placeholder pour logo (texte nom chaîne)
        _dessiner_texte_sur_calque(logo_img, proj, "Nom chaine", (255, 255, 255), W, H)
    writer.add_layer("LOGO", logo_img, mode="RGBA", opacity=255)

    # 6. EFFECTS - vignette/particules (calque avec alpha)
    effects_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _ajouter_effets_sur_calque(effects_img, W, H)
    writer.add_layer("EFFECTS", effects_img, mode="RGBA", opacity=180)

    # Parasites globaux (métadonnées)
    import json as _json
    meta = {
        "style_key": style_key,
        "style_nom": cfg.thumbnail.styles.get(style_key, cfg.thumbnail.styles["6"]).get("nom", "Inconnu"),
        "content_type": content_type,
        "dimensions": {"width": W, "height": H},
        "timestamp": datetime.now().isoformat(),
        "gimp_layers": layers_config
    }
    writer.add_parasite("studioia-meta", _json.dumps(meta, ensure_ascii=False).encode("utf-8"))

    writer.save(output_xcf)
    log(f"XCF créé : {output_xcf}")
    return output_xcf


def _dessiner_texte_sur_calque(img: Image.Image, proj: dict, nom_element: str, couleur, W: int, H: int):
    """Dessine un élément texte sur un calque transparent."""
    from PIL import ImageDraw, ImageFont

    elem = next((e for e in proj.get("elements", []) if e.get("nom") == nom_element), None)
    if not elem or not elem.get("contenu"):
        return

    draw = ImageDraw.Draw(img)
    texte = elem["contenu"]
    pos = elem.get("position", {"x": W//2, "y": H//2})
    x, y = pos.get("x", W//2), pos.get("y", H//2)
    taille = elem.get("taille", 48)
    align = elem.get("alignement", "centre")

    font = _charger_police(taille, gras="Bold" in elem.get("police", ""))

    # Ombre
    for dx, dy in [(-2, 2), (2, 2), (0, 3)]:
        if align == "centre":
            tw = draw.textbbox((0, 0), texte, font=font)[2]
            tx = x - tw//2 + dx
        elif align == "droite":
            tw = draw.textbbox((0, 0), texte, font=font)[2]
            tx = x - tw + dx
        else:
            tx = x + dx
        draw.text((tx, y + dy), texte, font=font, fill=(0, 0, 0, 180))

    if align == "centre":
        tw = draw.textbbox((0, 0), texte, font=font)[2]
        tx = x - tw//2
    elif align == "droite":
        tw = draw.textbbox((0, 0), texte, font=font)[2]
        tx = x - tw
    else:
        tx = x

    # Couleur avec alpha
    if isinstance(couleur, (list, tuple)) and len(couleur) >= 3:
        if len(couleur) == 4:
            fill = tuple(couleur)
        else:
            fill = tuple(couleur) + (255,)
    else:
        fill = (255, 255, 255, 255)

    draw.text((tx, y), texte, font=font, fill=fill)


def _ajouter_effets_sur_calque(img: Image.Image, W: int, H: int):
    """Ajoute vignette/particules sur calque EFFECTS."""
    from PIL import ImageDraw
    draw = ImageDraw.Draw(img)

    # Vignette subtile
    steps = min(W, H) // 8
    for i in range(steps):
        a = int(60 * (1 - i / steps))
        draw.rectangle([i, i, W - i, H - i], outline=(0, 0, 0, a))

    # Particules légères (quelques points)
    import random
    for _ in range(20):
        px = random.randint(0, W-1)
        py = random.randint(0, H-1)
        draw.ellipse([px-2, py-2, px+2, py+2], fill=(255, 255, 255, 80))


def _charger_police(taille: int, gras: bool = True):
    fonts = [
        "C:\\Windows\\Fonts\\arialbd.ttf" if gras else "C:\\Windows\\Fonts\\arial.ttf",
        "C:\\Windows\\Fonts\\calibrib.ttf" if gras else "C:\\Windows\\Fonts\\calibri.ttf",
        "C:\\Windows\\Fonts\\verdanab.ttf" if gras else "C:\\Windows\\Fonts\\verdana.ttf",
    ]
    for f in fonts:
        try:
            from PIL import ImageFont
            return ImageFont.truetype(f, taille)
        except Exception:
            continue
    from PIL import ImageFont
    return ImageFont.load_default()


if __name__ == "__main__":
    import tempfile
    import json
    tp = Path(tempfile.mkdtemp())
    # Créer PNG test
    img = Image.new("RGB", (1280, 720), (50, 50, 100))
    png_path = tp / "thumbnail.png"
    img.save(png_path)

    # Créer project.json test
    proj = {
        "elements": [
            {"nom": "Titre Principal", "contenu": "TEST TITRE", "position": {"x": 640, "y": 100}, "taille": 90, "police": "Arial Bold", "alignement": "centre"},
            {"nom": "Verset/Bandeau", "contenu": "Psaume 23:1", "position": {"x": 640, "y": 300}, "taille": 26, "police": "Arial", "alignement": "centre"},
            {"nom": "Nom chaine", "contenu": "Test Channel", "position": {"x": 1000, "y": 680}, "taille": 20, "police": "Arial", "alignement": "droite"},
        ]
    }
    proj_path = tp / "thumbnail_project.json"
    with open(proj_path, "w", encoding="utf-8") as f:
        json.dump(proj, f)

    xcf_path = tp / "test.xcf"
    creer_xcf(png_path, proj_path, xcf_path, "long_video", "6")
    print("XCF créé:", xcf_path.exists(), xcf_path.stat().st_size, "octets")