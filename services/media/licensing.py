"""Contrat de provenance des médias externes.

Ce module ne remplace pas les conditions des fournisseurs : il conserve les
informations reçues et refuse de présenter comme libre un média dont la
licence n'est pas connue. Il sert à rendre le cache local traçable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ProviderLicensePolicy:
    provider: str
    license_name: str
    attribution_required: bool
    requires_source_license: bool = False
    requires_hotlinking: bool = False


POLICIES = {
    "pexels": ProviderLicensePolicy("pexels", "Pexels License", True),
    "pixabay": ProviderLicensePolicy("pixabay", "Pixabay Content License", True),
    "unsplash": ProviderLicensePolicy("unsplash", "Unsplash License", True, requires_hotlinking=True),
    # Openverse référence des licences propres à chaque résultat : ne jamais
    # déduire automatiquement son usage commercial sans cette information.
    "openverse": ProviderLicensePolicy("openverse", "Licence de la ressource", True, True),
    "local": ProviderLicensePolicy("local", "Source locale utilisateur", False),
}


def provenance(provider: str, source_url: str = "", **extra: Any) -> dict[str, Any]:
    """Construit le minimum de provenance enregistré dans le cache."""
    key = str(provider or "").strip().lower()
    policy = POLICIES.get(key)
    if policy is None:
        return {
            "provider": key or "unknown",
            "license_name": "Licence inconnue",
            "attribution_required": True,
            "commercial_use_checked": False,
            "source_url": source_url,
            **extra,
        }
    return {
        "provider": policy.provider,
        "license_name": policy.license_name,
        "attribution_required": policy.attribution_required,
        "commercial_use_checked": not policy.requires_source_license,
        "requires_hotlinking": policy.requires_hotlinking,
        "source_url": source_url,
        **extra,
    }


def allowed_for_production(metadata: dict[str, Any] | None) -> tuple[bool, str]:
    """Vérifie le contrat minimal avant de réutiliser un média commercialement."""
    metadata = metadata or {}
    provider = str(metadata.get("provider") or "").lower()
    if provider not in POLICIES:
        return False, "Provider ou licence inconnus"
    if provider == "openverse" and not metadata.get("license_url"):
        return False, "Openverse exige la licence exacte de la ressource"
    if metadata.get("requires_hotlinking") and not metadata.get("hotlinked"):
        return False, "Cette source API doit être utilisée par hotlinking"
    if metadata.get("commercial_use_checked") is False:
        return False, "Usage commercial non confirmé"
    return True, "ok"
