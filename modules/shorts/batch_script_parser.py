"""Analyse déterministe d'un fichier texte contenant plusieurs Shorts.

Le format balisé est privilégié, mais les exports numérotés courants sont
également acceptés. Le parseur ne génère pas de contenu : il préserve exactement
les titres et scripts fournis et refuse les découpages ambigus.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import re


SHORT_MARKER = re.compile(
    r"(?im)^\s*(?:\[\s*SHORT\s*(\d+)?\s*\]|={2,}\s*SHORT\s*(\d+)?\s*={2,}|#{1,3}\s*SHORT\s*(\d+)?)\s*$"
)
TITLE_LABEL = re.compile(r"(?im)^\s*(?:TITRE|TITLE)\s*:\s*(.+?)\s*$")
SCRIPT_LABEL = re.compile(r"(?im)^\s*(?:SCRIPT|TEXTE|TEXT|CONTENU|CONTENT)\s*:\s*")
PERSON_LABEL = re.compile(r"(?im)^\s*(?:PERSONNE|PERSON|CIBLE)\s*:\s*(.+?)\s*$")
NUMBERED_TITLE = re.compile(r"(?m)^\s*(\d{1,3})[.)-]\s+([^\n]{4,160})\s*$")


@dataclass
class ShortEntry:
    index: int
    title: str
    script: str
    person: str = ""


def _clean(value: str) -> str:
    value = value.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{3,}", "\n\n", value).strip()


def _entry(index: int, title: str, script: str, person: str = "") -> ShortEntry:
    return ShortEntry(index=index, title=_clean(title), script=_clean(script), person=_clean(person))


def _extract_person(body: str) -> tuple[str, str]:
    match = PERSON_LABEL.search(body)
    if not match:
        return "", body
    person = match.group(1).strip()
    # The tag is metadata only; it must never leak into the spoken script.
    body = body[:match.start()] + body[match.end():]
    return person, body


def _parse_marked(text: str) -> list[ShortEntry]:
    markers = list(SHORT_MARKER.finditer(text))
    entries = []
    for position, marker in enumerate(markers):
        body = text[marker.end(): markers[position + 1].start() if position + 1 < len(markers) else len(text)]
        person, body = _extract_person(body)
        title_match = TITLE_LABEL.search(body)
        script_match = SCRIPT_LABEL.search(body)
        if not title_match or not script_match or script_match.start() < title_match.end():
            entries.append(_entry(position + 1, title_match.group(1) if title_match else "", "", person))
            continue
        entries.append(_entry(position + 1, title_match.group(1), body[script_match.end():], person))
    return entries


def _parse_labeled(text: str) -> list[ShortEntry]:
    titles = list(TITLE_LABEL.finditer(text))
    entries = []
    for position, title_match in enumerate(titles):
        end = titles[position + 1].start() if position + 1 < len(titles) else len(text)
        body = text[title_match.end():end]
        person, body = _extract_person(body)
        script_match = SCRIPT_LABEL.search(body)
        if not script_match:
            entries.append(_entry(position + 1, title_match.group(1), "", person))
            continue
        entries.append(_entry(position + 1, title_match.group(1), body[script_match.end():], person))
    return entries


def _parse_numbered(text: str) -> list[ShortEntry]:
    matches = list(NUMBERED_TITLE.finditer(text))
    # Une seule ligne numérotée peut être une liste incluse dans un script.
    if len(matches) < 2:
        return []
    entries = []
    expected = None
    for position, match in enumerate(matches):
        number = int(match.group(1))
        if expected is not None and number != expected:
            return []
        expected = number + 1
        end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
        body = text[match.end():end]
        person, body = _extract_person(body)
        body = SCRIPT_LABEL.sub("", body, count=1)
        entries.append(_entry(position + 1, match.group(2), body, person))
    return entries


def parse_short_batch(text: str, maximum: int = 100) -> dict:
    """Retourne ``items``, ``warnings`` et le format détecté."""
    text = _clean(str(text or ""))
    if not text:
        return {"ok": False, "items": [], "warnings": [], "error": "Le fichier est vide."}
    if "\ufffd" in text:
        return {"ok": False, "items": [], "warnings": [],
                "error": "Encodage illisible. Enregistre le fichier en UTF-8 puis réessaie."}

    if SHORT_MARKER.search(text):
        entries, detected = _parse_marked(text), "balises SHORT"
    elif len(TITLE_LABEL.findall(text)) >= 2:
        entries, detected = _parse_labeled(text), "paires TITRE/SCRIPT"
    else:
        entries, detected = _parse_numbered(text), "liste numérotée"

    if not entries:
        return {"ok": False, "items": [], "warnings": [], "error": (
            "Aucune paire titre/script fiable détectée. Utilise les balises "
            "[SHORT 1], TITRE: et SCRIPT:."
        )}
    if len(entries) > maximum:
        return {"ok": False, "items": [], "warnings": [],
                "error": f"Le fichier contient {len(entries)} Shorts; maximum autorisé: {maximum}."}

    warnings = []
    invalid = []
    seen_titles = set()
    for entry in entries:
        if not entry.title:
            invalid.append(f"Short {entry.index}: titre absent")
        if len(entry.script) < 30:
            invalid.append(f"Short {entry.index}: script absent ou trop court")
        if entry.person and not re.fullmatch(r"@?[A-Za-z0-9._-]{2,100}", entry.person):
            invalid.append(f"Short {entry.index}: cible PERSONNE invalide (utilise un @handle YouTube)")
        normalized_title = re.sub(r"\W+", " ", entry.title.lower()).strip()
        if normalized_title and normalized_title in seen_titles:
            warnings.append(f"Short {entry.index}: titre identique à un titre précédent")
        seen_titles.add(normalized_title)
    if invalid:
        return {"ok": False, "items": [asdict(item) for item in entries],
                "warnings": warnings, "error": "; ".join(invalid)}
    return {"ok": True, "items": [asdict(item) for item in entries],
            "warnings": warnings, "format": detected, "count": len(entries)}
