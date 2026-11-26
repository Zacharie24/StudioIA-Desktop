# -*- coding: utf-8 -*-
"""
modules/thumbnail/unified_thumbnail.py — Générateur unifié de vignettes.

REMPLACE thumbnail_builder.py (vidéos longues) + généré_short (shorts) :
une seule fonction creer_thumbnail() pour les deux types de contenu :
  - content_type="short"     → 1080×1920 (9:16)
  - content_type="long_video" → 1280×720  (16:9)

Produit :
  - thumbnail.png            (image finale)
  - thumbnail/photocraft/    (modèle SVG et manifeste PhotoCraft éditables)
  - thumbnail_project.json   (descripteur historique, conservé par compatibilité)
  - thumbnail_meta.json      (métadonnées style/type/timestamp)

Le dessin est ici UNIQUEMENT — les autres modules délèguent.
"""

import json
import os
import sys
import random
from pathlib import Path
from datetime import datetime
from typing import Literal, Optional

from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageOps, ImageFilter

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

from modules.config.unified_config import (
    get_config, get_thumbnail_dimensions, get_thumbnail_style, ContentType
)

ContentType = Literal["short", "long_video"]

# --- Styles locaux (couleurs dégradé + texte) -------------------------------
# NOTE: style 14 = aléatoire (choisi à l'exécution parmi 1-13)
STYLES = {
    "1":  {"nom": "Or divin",         "gradient": [(20,10,0),(80,40,0)],      "titre": (255,215,0),   "sous": (255,220,150), "accent": (255,180,0)},
    "2":  {"nom": "Ciel nocturne",    "gradient": [(5,5,40),(20,20,80)],      "titre": (255,255,255), "sous": (150,200,255), "accent": (100,150,255)},
    "3":  {"nom": "Feu sacre",        "gradient": [(40,0,0),(100,30,0)],      "titre": (255,120,0),   "sous": (255,200,100), "accent": (255,80,0)},
    "4":  {"nom": "Paix eternelle",   "gradient": [(0,30,20),(0,60,40)],      "titre": (100,255,150), "sous": (200,255,220), "accent": (50,200,100)},
    "5":  {"nom": "Lumiere pure",     "gradient": [(20,20,50),(60,40,100)],   "titre": (220,180,255), "sous": (255,255,255), "accent": (180,130,255)},
    "6":  {"nom": "Coucher de soleil","gradient": [(80,20,0),(150,60,0)],     "titre": (255,200,50),  "sous": (255,230,150), "accent": (255,150,0)},
    "7":  {"nom": "Ocean profond",    "gradient": [(0,10,40),(0,30,80)],      "titre": (0,200,255),   "sous": (150,230,255), "accent": (0,150,200)},
    "8":  {"nom": "Foret sacree",     "gradient": [(0,20,10),(10,50,20)],     "titre": (150,255,100), "sous": (200,255,180), "accent": (80,200,50)},
    "9":  {"nom": "Gloire royale",    "gradient": [(30,0,50),(70,0,100)],     "titre": (255,215,0),   "sous": (220,180,255), "accent": (200,100,255)},
    "10": {"nom": "Aube nouvelle",    "gradient": [(50,20,20),(100,50,30)],   "titre": (255,240,200), "sous": (255,220,150), "accent": (255,180,80)},
    "11": {"nom": "Eclat celeste",    "gradient": [(10,5,40),(50,30,120)],    "titre": (255,255,255), "sous": (200,220,255), "accent": (100,200,255)},
    "12": {"nom": "Eclat celeste 2",  "gradient": [(15,10,60),(80,60,150)],   "titre": (255,255,200), "sous": (220,240,255), "accent": (150,220,255)},
    "13": {"nom": "Eclat celeste 3",  "gradient": [(20,20,80),(100,80,180)],  "titre": (255,250,220), "sous": (230,245,255), "accent": (180,230,255)},
}

# Compositions disponibles en mode automatique. Elles restent volontairement
# peu nombreuses et cohérentes : la variété ne doit pas casser l'identité de
# la chaîne.
# ``priere_editoriale`` reprend la hiérarchie de la référence fournie : titre
# massif, repère lumineux, message apaisant, doubles CTA encadrés et signature
# basse. Les textes restent documentés et modifiables dans le paquet PhotoCraft.
COMPOSITIONS = ("centre_cinema", "arc_doux", "titre_gauche", "bloc_bas", "priere_editoriale")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
CANDLE_KEYWORDS = (
    "bougie", "bougies", "candle", "candles", "flamme", "flames",
    "veilleuse", "priere_soir", "prayer_soir", "nuit", "night", "etoile",
    "étoile", "spirituelle", "spiruelle",
)


def log(msg: str):
    print(f"[THUMB_UNIFIED] {msg}")


def _ollama(prompt: str) -> str:
    """Appelle le fournisseur LLM Hugging Face configuré pour le projet."""
    try:
        from modules.hf_direct import get_hf_api
        return get_hf_api().generate_text(prompt, max_tokens=160, temperature=0.45, timeout=90).strip()
    except Exception:
        return ""


def _normaliser_titre_priere_fr(sujet: str) -> str:
    """Transforme un sujet de prière en titre français fidèle et lisible.

    Le titre reste volontairement proche du sujet saisi : une miniature ne
    doit ni changer le sens ("reconnaître" au lieu de "reconnaissance"), ni
    inventer une promesse différente de la vidéo.
    """
    import re

    titre = " ".join(str(sujet or "").split()).strip()
    if not titre:
        return "Prière puissante"
    titre = re.sub(r"(?i)^priere\b", "Prière", titre)
    titre = re.sub(r"(?i)\bpriere puissant\b", "Prière puissante", titre)
    titre = re.sub(r"(?i)\bpuissant priere\b", "Prière puissante", titre)
    titre = re.sub(r"(?i)\bpuissant de\b", "puissante de", titre)
    return titre[0].upper() + titre[1:]


def _titre_miniature_valide(titre: str, sujet: str, langue: str) -> bool:
    """Écarte les titres déformés ou hors sujet produits par un modèle."""
    import re

    value = " ".join(str(titre or "").split())
    if not value or len(value) > 100 or any(char in value for char in ('"', '«', '»', '(', ')')):
        return False
    if langue != "fr":
        return True
    norm = lambda text: re.sub(r"[^a-z0-9]+", " ", __import__("unicodedata").normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()).split()
    subject_words = set(norm(sujet))
    title_words = set(norm(value))
    # Les mots qui portent réellement le sujet doivent être conservés. Cela
    # empêche "reconnaissance" de devenir "reconnaître" ou de disparaître.
    meaningful = {word for word in subject_words if len(word) >= 5 and word not in {"priere", "puissant", "puissante"}}
    return ("priere" in title_words and not (meaningful - title_words))


def _verset_miniature_valide(verset: str, langue: str) -> bool:
    """Refuse les pseudo-citations tronquées, mal ponctuées ou inventées."""
    value = " ".join(str(verset or "").split())
    if not value or len(value) > 100:
        return False
    if value.count('"') % 2 or value.count('«') != value.count('»'):
        return False
    if any(token in value.lower() for token in ("jesuitséro", "undefined", "null")):
        return False
    return True


def generer_contenu_thumb(sujet: str, langue: str, type_contenu: str, titre_fixe: str = ""):
    """Génère titre/verset/CTA via IA avec fallback."""
    langue_nom = "francais" if langue == "fr" else "anglais"

    if titre_fixe:
        titre = " ".join(str(titre_fixe).split())[:120]
    else:
        try:
            titre = _ollama(f"""Sujet video YouTube : "{sujet}"
Langue : {langue_nom}
Genere un titre court et percutant pour miniature YouTube.
Maximum 4 mots en {langue_nom.upper()}.
Pas de guillemets ni ponctuation. UNIQUEMENT le titre.""").upper()[:45]
        except Exception:
            titre = ""

    try:
        if type_contenu == "priere":
            verset = _ollama(f"""Pour une video de priere sur "{sujet}" en {langue_nom},
donne un court verset biblique inspire (max 10 mots en {langue_nom}).
Format : "Verset - Livre Chapitre:verset"
UNIQUEMENT le verset, rien d autre.""")[:80]
        else:
            verset = _ollama(f"""Pour une video sur "{sujet}" en {langue_nom},
donne une courte phrase inspirante (max 8 mots en {langue_nom}).
UNIQUEMENT la phrase, rien d autre.""")[:80]
    except Exception:
        verset = ""

    if langue == "fr":
        cta = random.choice(["Regardez maintenant", "Ecoutez et priez", "Abonnez-vous", "Ne manquez pas ca"])
    else:
        cta = random.choice(["Watch Now", "Subscribe", "Don't Miss This", "Listen & Pray"])

    # Fallback si IA a échoué
    if not titre_fixe and not _titre_miniature_valide(titre, sujet, langue):
        titre = _normaliser_titre_priere_fr(sujet) if langue == "fr" and type_contenu == "priere" else (sujet[:80] or "VIDEO INSPIRANTE")
    if not _verset_miniature_valide(verset, langue):
        verset = "Psaume 23:1 - L'Eternel est mon berger" if langue == "fr" else "Psalm 23:1 - The Lord is my shepherd"

    return titre, verset, cta


def charger_police(taille: int, gras: bool = True) -> ImageFont.FreeTypeFont:
    """Charge une police lourde pour les titres, avec repli Windows sûr."""
    fonts = [
        "C:\\Windows\\Fonts\\impact.ttf" if gras else "C:\\Windows\\Fonts\\arial.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf" if gras else "C:\\Windows\\Fonts\\arial.ttf",
        "C:\\Windows\\Fonts\\calibrib.ttf" if gras else "C:\\Windows\\Fonts\\calibri.ttf",
        "C:\\Windows\\Fonts\\verdanab.ttf" if gras else "C:\\Windows\\Fonts\\verdana.ttf",
    ]
    for f in fonts:
        try:
            return ImageFont.truetype(f, taille)
        except Exception:
            continue
    return ImageFont.load_default()


def charger_police_symbole(taille: int) -> ImageFont.FreeTypeFont:
    """Police Windows qui contient réellement les petits ornements Unicode."""
    for chemin in (r"C:\Windows\Fonts\seguisym.ttf", r"C:\Windows\Fonts\segoeui.ttf"):
        try:
            return ImageFont.truetype(chemin, taille)
        except Exception:
            continue
    return charger_police(taille, gras=True)


def appliquer_lueur_editoriale(img: Image.Image) -> Image.Image:
    """Fond bordeaux presque noir avec une lueur centrale très douce."""
    base = Image.new("RGBA", img.size, (24, 5, 7, 255))
    lueur = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(lueur)
    w, h = img.size
    draw.ellipse((int(w * 0.10), int(h * 0.10), int(w * 0.90), int(h * 0.68)),
                 fill=(116, 35, 25, 145))
    lueur = lueur.filter(ImageFilter.GaussianBlur(radius=max(45, w // 7)))
    return Image.alpha_composite(base, lueur)


def texte_largeur(draw: ImageDraw.ImageDraw, texte: str, font) -> int:
    bbox = draw.textbbox((0, 0), texte, font=font)
    return bbox[2] - bbox[0]


def adapter_taille_police(draw, texte: str, taille_max: int, largeur_max: int, gras: bool = True):
    taille = taille_max
    while taille > 20:
        font = charger_police(taille, gras)
        if texte_largeur(draw, texte, font) <= largeur_max:
            return font
        taille -= 5
    return charger_police(20, gras)


def decouper_titre_centre(draw, titre: str, taille_max: int, largeur_max: int,
                          max_lignes: int = 3):
    """Retourne des lignes centrables : jamais hors de la zone sûre.

    Le texte est découpé par mots, puis la police est réduite uniquement si
    aucune répartition sur 1 à ``max_lignes`` ne tient dans la largeur utile.
    """
    mots = titre.split()
    if not mots:
        return [""], charger_police(taille_max, True)
    for taille in range(taille_max, 27, -3):
        font = charger_police(taille, True)
        lignes, courante = [], []
        for mot in mots:
            essai = " ".join(courante + [mot])
            if courante and texte_largeur(draw, essai, font) > largeur_max:
                lignes.append(" ".join(courante)); courante = [mot]
            else:
                courante.append(mot)
        if courante:
            lignes.append(" ".join(courante))
        if len(lignes) <= max_lignes and all(texte_largeur(draw, l, font) <= largeur_max for l in lignes):
            return lignes, font
    # Dernier repli : le générateur ne laisse jamais un dépassement silencieux.
    return [titre[:45]], charger_police(27, True)


def dessiner_texte_ombre(draw, x, y, texte, font, couleur):
    for dx, dy in [(-2, 2), (2, 2), (0, 3), (0, -1)]:
        draw.text((x + dx, y + dy), texte, font=font, fill=(0, 0, 0, 180))
    draw.text((x, y), texte, font=font, fill=couleur + (255,))


def dessiner_texte_centre(draw, y, texte, font, couleur, W, marge=60):
    tw = texte_largeur(draw, texte, font)
    x = max(marge, (W - tw) // 2)
    dessiner_texte_ombre(draw, x, y, texte, font, couleur)
    return tw


def dessiner_texte_editorial(draw, x, y, texte, font, couleur, contour=(42, 18, 16),
                              alignement="centre", W=1280, marge=60):
    """Texte fort, crème, contour doux et ombre profonde pour le modèle éditorial."""
    bbox = draw.textbbox((0, 0), texte, font=font, stroke_width=2)
    largeur = bbox[2] - bbox[0]
    if alignement == "centre":
        x = max(marge, (W - largeur) // 2)
    draw.text((x + 3, y + 5), texte, font=font, fill=(0, 0, 0, 170), stroke_width=3,
              stroke_fill=(0, 0, 0, 130))
    draw.text((x, y), texte, font=font, fill=tuple(couleur) + (255,), stroke_width=2,
              stroke_fill=tuple(contour) + (245,))
    return x, largeur


def dessiner_bouton_contour(draw, texte, y, font, couleur, contour, W, largeur_max):
    """Bouton transparent à double liseré, lisible sur un fond sombre."""
    tw = texte_largeur(draw, texte, font)
    padding_x, padding_y = 18, 10
    largeur = min(largeur_max, tw + padding_x * 2)
    x = (W - largeur) // 2
    h = font.size + padding_y * 2
    draw.rounded_rectangle([x, y, x + largeur, y + h], radius=9,
                           fill=(18, 8, 8, 105), outline=tuple(couleur) + (235,), width=2)
    draw.rounded_rectangle([x + 4, y + 4, x + largeur - 4, y + h - 4], radius=6,
                           outline=tuple(contour) + (130,), width=1)
    dessiner_texte_editorial(draw, 0, y + padding_y - 2, texte, font, couleur, contour,
                              alignement="centre", W=W, marge=x + 6)
    return y + h


def appliquer_gradient(img: Image.Image, couleur_haut, couleur_bas) -> Image.Image:
    w, h = img.size
    gradient = Image.new("RGBA", (w, h))
    for y in range(h):
        ratio = y / h
        r = int(couleur_haut[0] + (couleur_bas[0] - couleur_haut[0]) * ratio)
        g = int(couleur_haut[1] + (couleur_bas[1] - couleur_haut[1]) * ratio)
        b = int(couleur_haut[2] + (couleur_bas[2] - couleur_haut[2]) * ratio)
        a = int(200 * ratio)
        for x in range(w):
            gradient.putpixel((x, y), (r, g, b, a))
    return Image.alpha_composite(img.convert("RGBA"), gradient)


def ajouter_vignette(img: Image.Image, intensite: int = 150) -> Image.Image:
    w, h = img.size
    vignette = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(vignette)
    steps = min(w, h) // 4
    for i in range(steps):
        a = int(intensite * (1 - i / steps))
        draw.rectangle([i, i, w - i, h - i], outline=(0, 0, 0, a))
    return Image.alpha_composite(img.convert("RGBA"), vignette)


def _resoudre_style(style_key: str) -> tuple:
    """Retourne (style_key_réel, dict_style). 14 = aléatoire 1-13."""
    if style_key == "14":
        keys = [k for k in STYLES.keys() if k != "14"]
        style_key = random.choice(keys)
    style = STYLES.get(style_key, STYLES["1"])
    return style_key, style


def _lire_historique(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ecrire_json_atomique(path: Path, data: dict):
    """Évite un historique JSON partiellement écrit après interruption."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _collecter_fonds(project_path: Path, backgrounds) -> list[Path]:
    """Réunit les fonds déclarés et ceux déjà téléchargés dans le projet."""
    candidats = []
    for item in backgrounds or []:
        fichier = item.get("fichier") if isinstance(item, dict) else item
        if not fichier:
            continue
        p = Path(fichier)
        if not p.is_absolute():
            p = project_path / p
        if p.exists() and p.suffix.lower() in IMAGE_EXTENSIONS:
            candidats.append(p.resolve())

    for dossier in (
        project_path / "images" / "backgrounds",
        project_path / "images",
        project_path / "assets" / "backgrounds",
        project_path / "assets" / "images",
    ):
        if not dossier.exists():
            continue
        for p in dossier.rglob("*"):
            if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS:
                candidats.append(p.resolve())

    # Déduplication stable, compatible avec les chemins Windows.
    uniques = {}
    for p in candidats:
        uniques.setdefault(os.path.normcase(str(p)), p)
    return list(uniques.values())


def _choisir_rotation(valeurs, recentes, fenetre=5):
    """Choisit d'abord une valeur non utilisée récemment."""
    if not valeurs:
        return None
    bloquees = set(recentes[-min(fenetre, len(recentes)):])
    disponibles = [v for v in valeurs if str(v) not in bloquees]
    return random.choice(disponibles or list(valeurs))


def _score_ambiance_sombre(path: Path) -> float:
    """Favorise bougies et scènes sombres sans exclure les autres fonds."""
    nom = path.stem.lower()
    score = sum(2.2 for mot in CANDLE_KEYWORDS if mot in nom)
    try:
        with Image.open(path) as source:
            petit = source.convert("RGB").resize((32, 32))
            stat = list(petit.getdata())
        lum = sum(0.2126*r + 0.7152*g + 0.0722*b for r, g, b in stat) / len(stat)
        # Les images comprises entre 35 et 115 conservent du détail tout en
        # offrant une véritable atmosphère sombre.
        score += max(0.0, 3.2 - abs(lum - 72) / 24)
        # Une lumière chaude localisée est typique des bougies.
        chauds = sum(1 for r, g, b in stat if r > g * 1.18 and g > b * 1.12 and r > 90)
        score += min(4.0, chauds / max(1, len(stat)) * 18)
    except Exception:
        pass
    return max(0.2, score)


def _choisir_fond_prefere(candidats, recentes):
    """Rotation sans répétition, pondérée vers bougies/ambiance nocturne."""
    if not candidats:
        return None
    fenetre = min(8, max(1, len(candidats) - 1))
    bloquees = set(recentes[-fenetre:])
    disponibles = [p for p in candidats if str(p) not in bloquees] or list(candidats)
    poids = [_score_ambiance_sombre(Path(p)) for p in disponibles]
    return random.choices(disponibles, weights=poids, k=1)[0]


def _palette_fondue(img: Image.Image) -> dict:
    """Construit une palette douce issue des tons réels du fond.

    Le titre garde le contraste nécessaire, mais aucune couleur pure ou très
    saturée n'est injectée arbitrairement.
    """
    apercu = img.convert("RGB").resize((48, 48))
    pixels = list(apercu.getdata())
    avg = tuple(sum(p[i] for p in pixels) // len(pixels) for i in range(3))
    luminance = 0.2126 * avg[0] + 0.7152 * avg[1] + 0.0722 * avg[2]

    def melanger(a, b, ratio):
        return tuple(int(a[i] * (1 - ratio) + b[i] * ratio) for i in range(3))

    # Sur un fond volontairement sombre, ivoire chaud + accent du décor.
    titre = melanger(avg, (242, 229, 190), 0.82)
    sous = melanger(avg, (232, 232, 218), 0.76)
    accent = melanger(avg, (155, 190, 174), 0.58)
    contour = melanger(avg, (8, 17, 26), 0.80 if luminance > 100 else 0.68)
    return {"titre": titre, "sous": sous, "accent": accent, "contour": contour}


def _assombrir_fond(img: Image.Image, content_type: str, bg_path: Path = None) -> Image.Image:
    """Donne une ambiance sombre, calme et lisible sans détruire le fond."""
    ambiance_bougie = bool(bg_path and any(k in Path(bg_path).stem.lower() for k in CANDLE_KEYWORDS))
    img = ImageEnhance.Color(img).enhance(0.82 if ambiance_bougie else 0.72)
    img = ImageEnhance.Brightness(img).enhance(0.58)
    img = ImageEnhance.Contrast(img).enhance(1.16)
    if ambiance_bougie:
        rgba = (20, 9, 3, 40 if content_type == "long_video" else 54)
    else:
        rgba = (7, 16, 27, 54 if content_type == "long_video" else 68)
    overlay = Image.new("RGBA", img.size, rgba)
    return Image.alpha_composite(img.convert("RGBA"), overlay)


def _dessiner_titre_arc(img: Image.Image, texte: str, font, couleur, contour,
                         y_centre: int, marge: int):
    """Dessine un arc doux, centré, avec caractères espacés et contour."""
    import math
    W, _ = img.size
    chars = list(texte)
    if not chars:
        return
    rayon = max(W * 0.48, 420)
    amplitude = min(34, max(18, len(chars) * 1.35))
    angles = [(-amplitude + (2 * amplitude * i / max(1, len(chars) - 1))) for i in range(len(chars))]
    mesures = [font.getlength(c) for c in chars]
    largeur = sum(mesures)
    scale = min(1.0, (W - 2 * marge) / max(1, largeur))
    # L'arc est davantage visuel que géométrique : espacement horizontal
    # régulier et élévation douce au centre, donc toujours dans la zone sûre.
    x = (W - largeur * scale) / 2
    for c, angle, cw in zip(chars, angles, mesures):
        bbox = font.getbbox(c)
        tile_w = max(20, int(cw + 28))
        tile_h = max(40, int((bbox[3] - bbox[1]) + 38))
        tile = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
        td = ImageDraw.Draw(tile)
        td.text((14, 8 - bbox[1]), c, font=font, fill=couleur + (255,),
                stroke_width=5, stroke_fill=contour + (255,))
        rot = tile.rotate(-angle * 0.42, resample=Image.Resampling.BICUBIC, expand=True)
        progress = (angle / max(1, amplitude))
        y = y_centre + int(35 * progress * progress)
        img.alpha_composite(rot, (int(x - (rot.width - tile_w) / 2), y))
        x += cw * scale


def creer_thumbnail(
    project_path: Path,
    data: dict,
    content_type: ContentType = "long_video",
    style_key: str = "6"
) -> dict:
    """
    Génère une vignette unifiée pour short ou long_video.

    Args:
        project_path: dossier du projet
        data: dict avec sujet, langue, type_contenu, images_data, logo_path
        content_type: "short" (1080×1920) ou "long_video" (1280×720)
        style_key: clé de style 1-14 (14=aléatoire)

    Returns:
        {"png", "photocraft_project", "project_json", "meta_json", ...}
    """
    if content_type not in ("short", "long_video"):
        raise ValueError(f"content_type invalide: {content_type} (attendu 'short' ou 'long_video')")

    W, H = get_thumbnail_dimensions(content_type)
    MARGE = 70

    sujet = data.get("sujet") or "Priere"
    # ``titre_video`` provient du champ Titre de l'édition. Il est prioritaire
    # sur le sujet afin que la miniature porte exactement le même intitulé que
    # la vidéo (sans suggestion IA différente).
    titre_video = " ".join(str(data.get("titre_video") or data.get("titre") or "").split())
    langue = data.get("langue", "fr")
    type_contenu = data.get("type_contenu", "priere")
    images_data = data.get("images_data") or {}
    bgs = images_data.get("backgrounds", [])
    logo_path = data.get("logo_path", "")

    thumb_dir = Path(project_path) / "thumbnail"
    thumb_dir.mkdir(parents=True, exist_ok=True)

    historique_path = thumb_dir / ".thumbnail_history.json"
    historique = _lire_historique(historique_path)
    auto_variation = style_key in (None, "14", "auto")

    # Style
    if auto_variation:
        style_key = str(_choisir_rotation(
            list(STYLES.keys()), historique.get("styles", []), fenetre=4
        ))
    style_key, style = _resoudre_style(str(style_key or "6"))
    style = dict(style)
    # Le modèle PhotoCraft est le nouveau point d'entrée créatif. Il choisit
    # aussi une composition cohérente si aucune composition historique n'est
    # explicitement imposée au projet.
    from modules.thumbnail.photocraft import TEMPLATES, choose_template
    template_key = choose_template(data, content_type, recent_keys=historique.get("templates", []))
    composition = data.get("thumbnail_composition")
    if composition not in COMPOSITIONS:
        composition = TEMPLATES[template_key]["composition"]
    if composition not in COMPOSITIONS:
        composition = _choisir_rotation(
            COMPOSITIONS, historique.get("compositions", []), fenetre=2
        ) if auto_variation else "centre_cinema"
    log(f"Style : {style['nom']} (clé {style_key}) pour {content_type} {W}x{H}")
    log(f"Composition : {composition} · modèle PhotoCraft : {template_key}")

    # Image fond
    candidats_fond = _collecter_fonds(Path(project_path), bgs)
    bg_path = None
    if candidats_fond:
        try:
            bg_path = _choisir_fond_prefere(
                candidats_fond, historique.get("backgrounds", [])
            )
            with Image.open(bg_path) as source:
                img = ImageOps.fit(source.convert("RGBA"), (W, H),
                                   method=Image.Resampling.LANCZOS,
                                   centering=(0.5, 0.5))
            img = _assombrir_fond(img, content_type, bg_path)
        except Exception as e:
            log(f"Erreur image fond: {e}, utilisation couleur par défaut")
            img = Image.new("RGBA", (W, H), style["gradient"][0] + (255,))
    else:
        log("Aucune image disponible, utilisation couleur par défaut")
        img = Image.new("RGBA", (W, H), style["gradient"][0] + (255,))

    if composition == "priere_editoriale" and bg_path is None:
        img = appliquer_lueur_editoriale(img)
    background_without_ai = img.copy()

    # Ajoute deux PNG HF détachés et harmonisés à la scène. Les retouches de
    # texte réutilisent les mêmes fichiers; l'absence de modèle ou de quota
    # garde le fond existant et ne bloque jamais la génération de la vidéo.
    ai_assets = data.get("thumbnail_asset_layers")
    if not isinstance(ai_assets, list) or not ai_assets:
        try:
            from modules.thumbnail.ai_assets import generate_thumbnail_assets
            context = str(data.get("script") or data.get("script_complet") or data.get("transcript") or "")
            ai_assets = generate_thumbnail_assets(
                Path(project_path), subject=str(titre_video or sujet), context=context,
                content_type=type_contenu, language=langue, max_assets=2,
            )
        except Exception as asset_error:
            log(f"Éléments IA indisponibles, fond existant conservé : {asset_error}")
            ai_assets = []
    else:
        ai_assets = [item for item in ai_assets if isinstance(item, dict)]
    if ai_assets:
        log(f"Éléments PNG prêts à être fondus dans la miniature : {len(ai_assets)}")

    palette = _palette_fondue(img)
    if auto_variation:
        style["titre"] = palette["titre"]
        style["sous"] = palette["sous"]
        style["accent"] = palette["accent"]
    style["contour"] = palette["contour"]

    # Dégradé beaucoup plus discret que les anciens styles très colorés.
    gradient_haut = tuple(int(v * 0.42) for v in style["contour"])
    gradient_bas = tuple(int(v * 0.70) for v in style["contour"])
    img = appliquer_gradient(img, gradient_haut, gradient_bas)
    background_without_ai = appliquer_gradient(background_without_ai, gradient_haut, gradient_bas)
    if ai_assets:
        try:
            from modules.thumbnail.ai_assets import composite_elements
            img = composite_elements(img, ai_assets, content_type)
        except Exception as asset_error:
            log(f"Assemblage des éléments IA ignoré : {asset_error}")
            ai_assets = []
    img = ajouter_vignette(img)
    background_without_ai = ajouter_vignette(background_without_ai)

    # Fond propre du paquet PhotoCraft. Il ne contient encore aucun texte,
    # afin que le modèle SVG et ses groupes restent réellement modifiables.
    background_source = thumb_dir / "thumbnail_background.png"
    background_without_ai.convert("RGB").save(str(background_source), "PNG", quality=95)

    draw = ImageDraw.Draw(img)
    LARGEUR_MAX = W - MARGE * 2

    # Un texte explicitement corrigé dans l'Atelier ou fourni au projet est
    # la source de vérité. Inutile de contacter le modèle dans ce cas : cela
    # évite qu'un modèle lent bloque une simple régénération de miniature.
    overrides = data.get("thumbnail_text") or {}
    overrides = overrides if isinstance(overrides, dict) else {}
    has_complete_overrides = all(str(overrides.get(key) or "").strip() for key in ("titre", "verset", "cta"))
    if has_complete_overrides:
        titre = str(overrides["titre"]).strip()
        verset = str(overrides["verset"]).strip()
        cta = str(overrides["cta"]).strip()
        log("Textes de miniature repris depuis les corrections du projet")
    else:
        # Contenu IA (defensif)
        try:
            log("Génération contenu IA...")
            titre, verset, cta = generer_contenu_thumb(
                sujet, langue, type_contenu, titre_fixe=titre_video
            )
            log(f"Titre  : {titre}")
            log(f"Verset : {verset}")
            log(f"CTA    : {cta}")
        except Exception as e:
            log(f"Erreur génération contenu IA: {e}, fallback")
            titre = sujet[:45].upper()
            verset = "Psaume 23:1 - L'Eternel est mon berger"
            cta = "Regardez maintenant" if langue == "fr" else "Watch Now"

    if titre_video:
        titre = titre_video[:120]
        log("Titre de miniature repris depuis le titre de la vidéo")

    # L'Atelier peut remplacer les trois textes sans lancer PhotoCraft. Ces
    # valeurs sont ensuite rendues dans le PNG, le paquet éditable et les métadonnées.
    if overrides:
        titre = " ".join(str(overrides.get("titre", titre) or titre).split())[:120]
        verset = " ".join(str(overrides.get("verset", verset) or "").split())[:180]
        cta = " ".join(str(overrides.get("cta", cta) or "").split())[:60]
    cta_secondaire = "ÉCOUTER ET PRIER" if langue == "fr" else "LISTEN AND PRAY"

    # Bloc titre : lignes réellement centrées et taille ajustée à la zone sûre.
    est_editoriale = composition == "priere_editoriale"
    taille_titre = (94 if content_type == "long_video" else 106) if est_editoriale else (108 if content_type == "long_video" else 118)
    lignes_titre, font_titre = decouper_titre_centre(
        draw, titre, taille_titre, LARGEUR_MAX, max_lignes=3
    )
    ligne1 = lignes_titre[0]
    ligne2 = lignes_titre[1] if len(lignes_titre) > 1 else ""
    font_verset = charger_police(26, gras=False)
    font_cta = charger_police(28, gras=True)
    font_petit = charger_police(20, gras=False)

    # Layout vertical : chaque ligne garde le même axe central. En mode arc,
    # seule la première ligne suit une courbe douce; les textes longs restent
    # centrés sur plusieurs lignes afin de ne jamais sortir du cadre.
    y = 78 if est_editoriale and content_type == "long_video" else (155 if est_editoriale else (100 if content_type == "long_video" else 180))
    interligne = int(font_titre.size * 1.12)
    if est_editoriale:
        # Référence : titre monumental crème en haut, sans prendre tout l'écran.
        for ligne in lignes_titre:
            dessiner_texte_editorial(draw, 0, y, ligne.upper(), font_titre, (244, 231, 194),
                                      contour=(65, 31, 25), alignement="centre", W=W, marge=MARGE)
            y += interligne
        # Petit repère lumineux central ; pas de figure religieuse imposée.
        symbole = "✦"
        font_symbole = charger_police_symbole(34 if content_type == "long_video" else 48)
        dessiner_texte_editorial(draw, 0, y + 4, symbole, font_symbole, (236, 193, 102),
                                  contour=(91, 52, 25), alignement="centre", W=W, marge=MARGE)
        y += int(font_symbole.size * 1.75)
        # Répartir le message et les boutons sur la hauteur utile. Cela évite
        # l'impression de contenu tassé dans le tiers supérieur des Shorts.
        y = max(y, int(H * (0.38 if content_type == "long_video" else 0.40)))
    elif composition == "arc_doux" and len(lignes_titre) == 1:
        _dessiner_titre_arc(img, lignes_titre[0], font_titre, style["titre"],
                            style["contour"], y, MARGE)
        y += int(interligne * 1.32)
    elif composition == "titre_gauche":
        for ligne in lignes_titre:
            dessiner_texte_ombre(draw, MARGE, y, ligne, font_titre, style["titre"])
            y += interligne
    elif composition == "bloc_bas":
        y = int(H * (0.48 if content_type == "long_video" else 0.58))
        for ligne in lignes_titre:
            dessiner_texte_centre(draw, y, ligne, font_titre, style["titre"], W, MARGE)
            y += interligne
    else:
        for ligne in lignes_titre:
            dessiner_texte_centre(draw, y, ligne, font_titre, style["titre"], W, MARGE)
            y += interligne

    if est_editoriale:
        # Message de méditation au centre, dans une police plus douce que le titre.
        lignes_verset, font_verset_editorial = decouper_titre_centre(
            draw, verset, 30 if content_type == "long_video" else 42,
            int(W * 0.72), max_lignes=3,
        )
        for ligne in lignes_verset:
            dessiner_texte_editorial(draw, 0, y, ligne, font_verset_editorial, (235, 222, 201),
                                      contour=(45, 18, 18), alignement="centre", W=W, marge=MARGE)
            y += int(font_verset_editorial.size * 1.18)
        y += 26 if content_type == "long_video" else 46
        y = dessiner_bouton_contour(draw, cta.upper(), y, font_cta, (241, 225, 183),
                                    (102, 68, 41), W, int(W * 0.68)) + 13
        dessiner_bouton_contour(draw, cta_secondaire, y, font_cta, (241, 225, 183),
                                (102, 68, 41), W, int(W * 0.68))
    else:
        draw.line([(MARGE * 2, y), (W - MARGE * 2, y)], fill=style["accent"] + (180,), width=2)
        draw.line([(MARGE * 2, y + 4), (W - MARGE * 2, y + 4)], fill=style["accent"] + (60,), width=1)
        y += 20

        if verset:
            dessiner_texte_centre(draw, y, verset, font_verset, style["sous"], W, MARGE)
            y += 45

        draw.line([(MARGE * 2, y), (W - MARGE * 2, y)], fill=style["accent"] + (80,), width=1)
        y += 15

        tw_cta = texte_largeur(draw, cta, font_cta)
        x_cta = (W - tw_cta) // 2
        pad = 12
        draw.rounded_rectangle(
            [x_cta - pad, y - pad // 2, x_cta + tw_cta + pad, y + 35 + pad // 2],
            radius=8, fill=style["accent"] + (180,))
        dessiner_texte_ombre(draw, x_cta, y, cta, font_cta, (255, 255, 255))

    # Logo ou nom chaîne
    nom = "Priere Connexion Divine" if (langue == "fr" and type_contenu == "priere") else "Unspoken"
    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            logo_h = 50
            ratio = logo_h / logo.size[1]
            logo_w = int(logo.size[0] * ratio)
            logo = logo.resize((logo_w, logo_h), Image.LANCZOS)
            img.paste(logo, (W - logo_w - MARGE, H - logo_h - 15), logo)
        except Exception as e:
            log(f"Logo erreur : {e}")
    else:
        nom_bbox = draw.textbbox((0, 0), nom, font=font_petit)
        nom_w = nom_bbox[2] - nom_bbox[0]
        draw.text((W - MARGE - nom_w, H - MARGE + 18), nom,
                  font=font_petit, fill=style["sous"] + (185,))

    # Sauvegarder PNG
    output_png = thumb_dir / "thumbnail.png"
    img.convert("RGB").save(str(output_png), "PNG", quality=95)

    # Projet modifiable Penpot
    projet_penpot = {
        "type": "projet_modifiable",
        "nom": f"Thumbnail - {sujet[:30]}",
        "dimensions": {"largeur": W, "hauteur": H},
        "content_type": content_type,
        "composition": composition,
        "style": style["nom"],
        "style_key": style_key,
        "elements": [
            {
                "type": "texte", "nom": "Titre Principal", "contenu": titre,
                "position": {"x": W // 2, "y": 100}, "police": "Arial Bold",
                "taille": 90, "couleur": list(style["titre"]) + [1.0],
                "alignement": "centre", "marge": MARGE
            },
            {
                "type": "texte", "nom": "Ligne 2 (optionnelle)", "contenu": ligne2 if ligne2 else "",
                "position": {"x": W // 2, "y": 210}, "police": "Arial Bold",
                "taille": 90, "couleur": list(style["titre"]) + [1.0],
                "alignement": "centre", "marge": MARGE
            },
            {
                "type": "texte", "nom": "Verset/Bandeau", "contenu": verset,
                "position": {"x": W // 2, "y": y - 45 if ligne2 else y - 25},
                "police": "Arial", "taille": 26, "couleur": list(style["sous"]) + [1.0],
                "alignement": "centre", "marge": MARGE
            },
            {
                "type": "texte", "nom": "Call to Action", "contenu": cta,
                "position": {"x": W // 2, "y": y + 35}, "police": "Arial Bold",
                "taille": 28, "couleur": [1.0, 1.0, 1.0, 1.0], "alignement": "centre",
                "fond": list(style["accent"]) + [0.7], "coins_roundes": 8
            },
            {
                "type": "texte", "nom": "Call to Action secondaire", "contenu": cta_secondaire if est_editoriale else "",
                "position": {"x": W // 2, "y": y + 78}, "police": "Arial Bold",
                "taille": 28, "couleur": [1.0, 1.0, 1.0, 1.0], "alignement": "centre",
                "bordure": list(style["accent"]) + [0.8], "coins_roundes": 8
            },
            {
                "type": "texte", "nom": "Nom chaine", "contenu": nom,
                # Ancrage à droite dans une zone sûre : jamais coupé, même si
                # le nom de chaîne est plus long que celui prévu initialement.
                "position": {"x": W - MARGE, "y": H - MARGE - 8}, "police": "Arial Bold",
                "taille": 20, "couleur": [1.0, 1.0, 1.0, 0.75], "alignement": "droite",
                "marge": MARGE
            }
        ],
        "config": {
            "langue": langue, "type_contenu": type_contenu,
            "date_generation": datetime.now().isoformat(), "sujet": sujet
        }
    }

    projet_path = thumb_dir / "thumbnail_project.json"
    with open(projet_path, "w", encoding="utf-8") as f:
        json.dump(projet_penpot, f, indent=2, ensure_ascii=False)

    # Métadonnées
    meta_path = thumb_dir / "thumbnail_meta.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({
            "style_key": style_key,
            "style_nom": style["nom"],
            "composition": composition,
            "template_key": template_key,
            "background": str(bg_path) if bg_path else None,
            "titre": titre,
            "verset": verset,
            "cta": cta,
            "cta_secondaire": cta_secondaire if est_editoriale else "",
            "langue": langue,
            "type_contenu": type_contenu,
            "content_type": content_type,
            "resolution": f"{W}x{H}",
            "timestamp": datetime.now().isoformat(),
            # Couleurs du style pour le paquet PhotoCraft
            "style_titre": list(style["titre"]),
            "style_sous": list(style["sous"]),
            "style_accent": list(style["accent"]),
            "style_contour": list(style["contour"]),
            "ai_assets": ai_assets,
            "ai_asset_keywords": list(dict.fromkeys(
                keyword for item in ai_assets for keyword in item.get("keywords", [])
            )),
        }, f, indent=2, ensure_ascii=False)

    # Rotation persistante : un lot utilise tous les fonds disponibles avant
    # de recommencer, et évite également les mêmes compositions consécutives.
    historique.setdefault("backgrounds", []).append(str(bg_path) if bg_path else "__gradient__")
    historique.setdefault("styles", []).append(str(style_key))
    historique.setdefault("compositions", []).append(composition)
    historique.setdefault("templates", []).append(template_key)
    for cle in ("backgrounds", "styles", "compositions", "templates"):
        historique[cle] = historique[cle][-40:]
    _ecrire_json_atomique(historique_path, historique)

    # Paquet PhotoCraft : format éditable moderne et indépendant de GIMP.
    # Les anciens .xcf ne sont ni ouverts ni supprimés ; ils restent des
    # archives de projets précédents, mais les nouvelles miniatures utilisent
    # ce paquet comme source éditable principale.
    photocraft_project = None
    try:
        from modules.thumbnail.photocraft import create_project
        photocraft_project = create_project(
            Path(project_path), width=W, height=H, title=titre, subtitle=verset,
            cta=cta, channel=nom, template_key=template_key, background=background_source,
            preview=output_png, metadata={"style": style["nom"], "composition": composition,
                                           "content_type": content_type, "language": langue,
                                           "ai_assets": ai_assets}, image_layers=ai_assets,
        )
    except Exception as e:
        log(f"Erreur préparation projet PhotoCraft: {type(e).__name__}: {e}")

    log(f"Thumbnail sauvegardée : {output_png}")
    return {
        "png": output_png,
        "xcf": None,  # compatibilité avec les anciens consommateurs
        "photocraft_project": photocraft_project,
        "project_json": projet_path,
        "meta_json": meta_path,
        "dimensions": (W, H),
        "style_key": style_key,
        "style_nom": style["nom"],
        "composition": composition,
        "background": str(bg_path) if bg_path else None,
        "ai_assets": ai_assets,
    }


if __name__ == "__main__":
    import tempfile
    tp = Path(tempfile.mkdtemp()) / "test_proj"
    tp.mkdir(parents=True, exist_ok=True)
    r = creer_thumbnail(tp, {"sujet": "Paix", "langue": "fr", "type_contenu": "priere"}, "short", "3")
    print("Résultat:", r)
