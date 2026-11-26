# -*- coding: utf-8 -*-
"""Script exécuté par le Python embarqué de GIMP 3.

Les chemins sont transmis par variables d'environnement. Le script crée de
véritables calques Gimp.TextLayer; aucun texte n'est aplati dans le fond.
"""
import json
import os

import gi
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gimp, Gegl, Gio, GLib


BACKGROUND = os.environ["STUDIOIA_XCF_BACKGROUND"]
META_PATH = os.environ["STUDIOIA_XCF_META"]
OUTPUT = os.environ["STUDIOIA_XCF_OUTPUT"]
DONE = os.environ["STUDIOIA_XCF_DONE"]

with open(META_PATH, "r", encoding="utf-8") as f:
    META = json.load(f)

W, H = (1080, 1920) if META.get("content_type") == "short" else (1280, 720)
TITLE = str(META.get("titre") or "PRIÈRE").strip().upper()
SUBTITLE = str(META.get("verset") or "").strip()
CTA = str(META.get("cta") or "").strip().upper()
CTA_SECONDARY = str(META.get("cta_secondaire") or "").strip().upper()
COMPOSITION = META.get("composition") or "centre_cinema"
TITLE_COLOR = tuple(META.get("style_titre") or (235, 220, 180))
SUB_COLOR = tuple(META.get("style_sous") or (225, 225, 210))
ACCENT = tuple(META.get("style_accent") or (140, 175, 160))
CONTOUR = tuple(META.get("style_contour") or (12, 22, 30))
CHANNEL = "Prière Connexion Divine"


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb[:3])


def _color(rgb):
    c = Gegl.Color.new("black")
    c.set_rgba(*(int(v) / 255.0 for v in rgb[:3]), 1.0)
    return c


def _insert(image, layer, position=0):
    proc = Gimp.get_pdb().lookup_procedure("gimp-image-insert-layer")
    cfg = proc.create_config()
    cfg.set_property("image", image)
    cfg.set_property("layer", layer)
    cfg.set_property("position", position)
    proc.run(cfg)


def _font(fragment):
    matches = Gimp.fonts_get_list(fragment)
    return matches[0] if matches else Gimp.fonts_get_list("")[0]


IMPACT = _font("Impact")
BOLD = _font("Arial Bold")


def _text(image, name, text, size, x, y, fill, face,
          outline=None, outline_width=0, opacity=100.0, max_width=None):
    layer = Gimp.TextLayer.new(image, text, face, float(size), Gimp.Unit.pixel())
    layer.set_name(name)
    _insert(image, layer, 0)
    layer.set_markup(f'<span foreground="{_hex(fill)}">{GLib.markup_escape_text(text)}</span>')
    if max_width and layer.get_width() > max_width:
        adjusted = max(24.0, float(size) * max_width / layer.get_width())
        layer.set_font_size(adjusted, Gimp.Unit.pixel())
    if outline and outline_width:
        layer.set_outline(Gimp.TextOutline.STROKE_FILL)
        layer.set_outline_color(_color(outline))
        layer.set_outline_width(float(outline_width), Gimp.Unit.pixel())
        layer.set_outline_antialias(True)
    layer.set_opacity(float(opacity))
    if x == "center":
        x = (W - layer.get_width()) // 2
    elif x == "right":
        x = W - layer.get_width() - (42 if W == 1280 else 58)
    layer.set_offsets(int(x), int(y))
    return layer


def _wrap(text, max_chars):
    words, lines, line = text.split(), [], []
    for word in words:
        trial = " ".join(line + [word])
        if line and len(trial) > max_chars:
            lines.append(" ".join(line)); line = [word]
        else:
            line.append(word)
    if line:
        lines.append(" ".join(line))
    return lines[:3]


image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.file_new_for_path(BACKGROUND))
image.get_layers()[0].set_name("01 — FOND SOMBRE")
margin = 70 if W == 1280 else 85
max_width = W - margin * 2

if COMPOSITION == "priere_editoriale":
    lines = _wrap(TITLE, 24 if W == 1280 else 16)
    size = 84 if W == 1280 else 106
    x, y = "center", (70 if W == 1280 else 155)
    line_height = int(size * 1.08)
    for number, line in enumerate(lines, 1):
        _text(image, f"OMBRE TITRE {number}", line, size, x, y + 7,
              CONTOUR, IMPACT, opacity=70.0, max_width=max_width)
        _text(image, f"TITRE {number} — MODIFIABLE", line, size, x, y,
              TITLE_COLOR, IMPACT, outline=CONTOUR, outline_width=5, max_width=max_width)
        y += line_height
    _text(image, "SYMBOLE LUMINEUX — MODIFIABLE", "✦", 35 if W == 1280 else 48,
          "center", y + 8, ACCENT, BOLD, outline=CONTOUR, outline_width=2)
    # Même respiration verticale que le PNG : message central et CTA occupent
    # la zone médiane, au lieu de laisser les deux tiers inférieurs vides.
    title_bottom = max(y + (92 if W == 1280 else 130), int(H * (0.38 if W == 1280 else 0.40)))
elif COMPOSITION == "arc_doux" and len(TITLE) <= 28:
    size = 78 if W == 1280 else 92
    layers, widths = [], []
    for index, char in enumerate(TITLE):
        shown = char if char != " " else "  "
        layer = _text(image, f"TITRE ARC {index + 1:02d} — {char if char != ' ' else 'ESPACE'}",
                      shown, size, 0, 0, TITLE_COLOR, IMPACT,
                      outline=CONTOUR, outline_width=5)
        layers.append(layer)
        widths.append(max(18, layer.get_width() * 0.88))
    total = sum(widths)
    scale = min(1.0, max_width / max(1, total))
    x = (W - total * scale) / 2
    mid = (len(layers) - 1) / 2
    base_y = 64 if W == 1280 else 220
    curve = 58 if W == 1280 else 92
    for i, (layer, width) in enumerate(zip(layers, widths)):
        ratio = (i - mid) / max(1, mid)
        layer.set_offsets(int(x), base_y + int(curve * ratio * ratio))
        x += width * scale
    title_bottom = base_y + size + curve + 30
else:
    lines = _wrap(TITLE, 24 if W == 1280 else 16)
    size = 88 if W == 1280 else 112
    if COMPOSITION == "titre_gauche":
        x, y = margin, (105 if W == 1280 else 260)
    elif COMPOSITION == "bloc_bas":
        x, y = "center", (420 if W == 1280 else 1120)
    else:
        x, y = "center", (72 if W == 1280 else 240)
    line_height = int(size * 1.08)
    for number, line in enumerate(lines, 1):
        sx = margin + 6 if x == margin else x
        _text(image, f"OMBRE TITRE {number}", line, size, sx, y + 8,
              CONTOUR, IMPACT, opacity=60.0, max_width=max_width)
        _text(image, f"TITRE {number} — MODIFIABLE", line, size, x, y,
              TITLE_COLOR, IMPACT, outline=CONTOUR, outline_width=6,
              max_width=max_width)
        y += line_height
    title_bottom = y + 20

_text(image, "SOULIGNEMENT — MODIFIABLE", "━━━━━━━━━━━━━━━━━━━━", 24 if W == 1280 else 34,
      "center", title_bottom - 18, ACCENT, BOLD, max_width=max_width)
if SUBTITLE:
    _text(image, "SOUS-TITRE — MODIFIABLE", SUBTITLE, 31 if W == 1280 else 43,
          "center", title_bottom + 25, SUB_COLOR, BOLD,
          outline=CONTOUR, outline_width=2, max_width=max_width)
if CTA:
    _text(image, "ACCROCHE — MODIFIABLE", CTA, 27 if W == 1280 else 40,
          "center", title_bottom + (82 if W == 1280 else 105), ACCENT, BOLD,
          outline=CONTOUR, outline_width=2, max_width=max_width)
if COMPOSITION == "priere_editoriale" and CTA_SECONDARY:
    _text(image, "ACCROCHE SECONDAIRE — MODIFIABLE", CTA_SECONDARY, 25 if W == 1280 else 36,
          "center", title_bottom + (138 if W == 1280 else 180), ACCENT, BOLD,
          outline=CONTOUR, outline_width=2, max_width=max_width)
_text(image, "NOM CHAÎNE — MODIFIABLE", CHANNEL, 19 if W == 1280 else 27,
      "right", H - (48 if W == 1280 else 76), SUB_COLOR, BOLD,
      outline=CONTOUR, outline_width=1)

Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, Gio.file_new_for_path(OUTPUT), None)
with open(DONE, "w", encoding="utf-8") as f:
    f.write(str(len(image.get_layers())))
