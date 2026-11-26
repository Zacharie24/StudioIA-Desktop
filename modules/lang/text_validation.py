"""Contrôles conservateurs de texte avant synthèse vocale."""
from __future__ import annotations

import re
from dataclasses import dataclass

from modules.lang.language_config import get_language


@dataclass(frozen=True)
class TextValidation:
    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def validate_text(text: str, language: str) -> TextValidation:
    config = get_language(language)
    content = (text or "").strip()
    errors, warnings = [], []
    if not content:
        errors.append("texte vide")
    if "\ufffd" in content:
        errors.append("caractère Unicode de remplacement détecté")
    if len(content) > 4_000_000:
        errors.append("texte trop long pour une tâche unique")
    sentences = re.split(r"(?<=[.!?…])\s+", content)
    if any(len(sentence) > 1200 for sentence in sentences):
        warnings.append("phrase très longue : segmentation TTS recommandée")
    compact = [re.sub(r"\s+", " ", sentence).strip().lower() for sentence in sentences if len(sentence.strip()) > 25]
    if len(compact) != len(set(compact)):
        warnings.append("phrases répétées détectées")
    if config.code == "fr-FR" and not re.search(r"[.!?…]", content):
        warnings.append("ponctuation de phrase absente")
    # Pour ht-HT, aucune règle grammaticale française n'est appliquée : les
    # apostrophes et graphies créoles sont conservées exactement telles quelles.
    return TextValidation(not errors, tuple(errors), tuple(warnings))
