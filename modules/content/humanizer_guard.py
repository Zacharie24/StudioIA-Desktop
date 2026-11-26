"""Intégration prudente de l'approche Humanizer dans Studio IA.

Basée sur blader/humanizer (MIT, v3.1.0). Ce module ne charge aucun code
externe et ne réécrit jamais seul un texte déjà validé : il injecte des
consignes de style pendant la génération, puis enregistre un diagnostic léger.
"""
from __future__ import annotations

import re


SOURCE = "blader/humanizer@3.1.0"

# Expressions de structure génériques, volontairement limitées : le rapport
# signale un excès possible sans imposer une règle mécanique à la narration.
_PATTERNS = {
    "opposition_artificielle": r"\b(?:ce n['’]est pas|il ne s['’]agit pas)\b[^.]{0,90}\bmais\b",
    "amorce_generique": r"\b(?:plongeons|voici ce que tu dois savoir|laisse-moi te dire|en toute honnêteté)\b",
    "formule_grandiloquente": r"\b(?:au cœur de|ce qui compte vraiment|un tournant décisif|un véritable témoignage)\b",
    "conclusion_theatrale": r"\b(?:laisse cela te pénétrer|lis ceci encore une fois|voilà la vraie victoire)\b",
}


def enabled_for(language: str, content_type: str) -> bool:
    """Le créole est exclu jusqu'à ce qu'un guide linguistique dédié existe."""
    return str(language).lower() in {"fr", "en"}


def guidance(language: str, content_type: str) -> str:
    """Consignes courtes ajoutées au prompt de création, sans second appel LLM."""
    if not enabled_for(language, content_type):
        return ""
    protected = str(content_type).lower() == "priere"
    protection = (
        "- Ne paraphrase pas un verset cité, ne change aucun nom ni aucune demande de prière. "
        "N'invente ni témoignage, ni miracle, ni citation biblique.\n"
        if protected else
        "- N'invente aucun fait, nom, chiffre, témoignage, citation ou source.\n"
    )
    return (
        "\nGARDE HUMANIZER (style naturel, source : " + SOURCE + ") :\n"
        "- Va droit au point. Évite les oppositions artificielles du type « pas X mais Y », "
        "les introductions de remplissage et les conclusions dramatiques isolées.\n"
        "- Préfère des phrases concrètes, de longueurs variées, et le nombre d'exemples utile ; "
        "ne force pas des listes de trois éléments.\n"
        "- Supprime les slogans, le vocabulaire gonflé et les formulations publicitaires.\n"
        + protection +
        "- Ces règles améliorent le texte sans effacer le ton demandé, l'émotion ou la foi.\n"
    )


def report(text: str, language: str, content_type: str) -> dict:
    """Retourne un audit informatif. Il ne modifie jamais le texte."""
    text = str(text or "")
    if not enabled_for(language, content_type):
        return {"enabled": False, "source": SOURCE, "reason": "Langue protégée ou non prise en charge", "signals": {}}
    signals = {
        name: len(re.findall(pattern, text, flags=re.IGNORECASE | re.DOTALL))
        for name, pattern in _PATTERNS.items()
    }
    return {
        "enabled": True,
        "source": SOURCE,
        "mode": "prompt_guard_and_report",
        "signals": signals,
        "needs_human_review": sum(signals.values()) >= 4,
    }
