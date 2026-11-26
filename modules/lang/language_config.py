"""Configuration unique des langues, voix et règles de fallback StudioIA."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LanguageConfig:
    code: str
    display_name: str
    aliases: tuple[str, ...]
    tts_support: dict[str, str]
    recommended_provider: str | None
    fallback_providers: tuple[str, ...]
    preserve_original_text: bool = True


FRENCH = LanguageConfig(
    code="fr-FR", display_name="Français", aliases=("fr", "fr-fr", "fr_fr"),
    tts_support={"edge": "supported", "xtts": "supported", "piper": "supported"},
    recommended_provider="xtts", fallback_providers=("edge", "piper"),
)

HAITIAN_CREOLE = LanguageConfig(
    code="ht-HT", display_name="Créole haïtien", aliases=("ht", "ht-ht", "ht_ht", "haitian-creole", "kreyol"),
    # Aucune voix/pipeline présent dans ce dépôt n'établit un support HT complet.
    # Ne jamais rediriger vers une voix FR sans accord explicite de l'utilisateur.
    tts_support={"edge": "unsupported", "xtts": "experimental", "piper": "unsupported"},
    recommended_provider="xtts", fallback_providers=(),
)


_LANGUAGES = (FRENCH, HAITIAN_CREOLE)


def normalize_language(value: str | None) -> str:
    normalized = (value or "").strip().lower().replace("_", "-")
    for language in _LANGUAGES:
        if normalized == language.code.lower() or normalized in language.aliases:
            return language.code
    raise ValueError(f"Langue non prise en charge : {value!r}. Choisir fr-FR ou ht-HT.")


def get_language(value: str | None) -> LanguageConfig:
    code = normalize_language(value)
    return next(language for language in _LANGUAGES if language.code == code)


def provider_support(language: str | None, provider: str) -> str:
    return get_language(language).tts_support.get((provider or "").lower(), "unsupported")


def select_tts_provider(language: str | None, requested: str) -> str:
    """Retourne le fournisseur demandé ou échoue clairement, sans changer de langue."""
    support = provider_support(language, requested)
    if support in {"supported", "experimental"}:
        return requested
    config = get_language(language)
    raise ValueError(
        f"{config.display_name} n'est pas pris en charge par {requested}. "
        "Aucun fallback vers une autre langue n'est autorisé."
    )
