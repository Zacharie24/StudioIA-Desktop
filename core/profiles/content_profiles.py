# -*- coding: utf-8 -*-
"""Résolution stable des profils éditoriaux par projet.

Le format de production (Short/vidéo longue) est volontairement séparé du
type éditorial. Les anciens projets restent compatibles : en l'absence de
``content_profile``, leur ``type_contenu`` permet de retrouver le profil.
"""

from __future__ import annotations

from typing import Any, Mapping


CONTENT_TYPE_ALIASES = {
    "priere": "priere",
    "prayer": "priere",
    "priere_ht": "priere",
    "story": "storytelling",
    "histoire": "storytelling",
    "storytelling": "storytelling",
    "storytelling_ht": "storytelling",
    "kids": "kids_story",
    "enfant": "kids_story",
    "enfants": "kids_story",
    "histoire_enfants": "kids_story",
    "kids_story": "kids_story",
    "facts": "fun_facts",
    "fact": "fun_facts",
    "fun_fact": "fun_facts",
    "fun_facts": "fun_facts",
    "faits": "fun_facts",
    "information": "educational",
    "informatif": "educational",
    "explication": "educational",
    "education": "educational",
    "educational": "educational",
    "documentaire": "documentary",
    "documentary": "documentary",
    "general": "general",
    "generic": "general",
    "generique": "general",
}

CONTENT_PROFILE_BY_TYPE = {
    "priere": "prayer",
    "storytelling": "storytelling",
    "kids_story": "children",
    "fun_facts": "fun_facts",
    "educational": "educational",
    "documentary": "documentary",
    "general": "default",
}


def normalize_content_type(value: Any) -> str:
    """Retourne le type éditorial canonique, sans supposer une prière."""
    key = str(value or "general").strip().lower().replace("-", "_").replace(" ", "_")
    return CONTENT_TYPE_ALIASES.get(key, "general")


def profile_for_content_type(content_type: Any) -> str:
    """Associe un type éditorial canonique à son profil de règles."""
    return CONTENT_PROFILE_BY_TYPE[normalize_content_type(content_type)]


def resolve_content_profile(content_type: Any, explicit_profile: Any = None) -> str:
    """Résout le profil d'un nouveau projet.

    Un profil explicite connu est prioritaire. Une valeur ancienne ou inconnue
    est ignorée au profit du type de contenu afin d'empêcher la fuite des
    règles ``prayer`` dans un récit ou un documentaire.
    """
    expected = profile_for_content_type(content_type)
    explicit = str(explicit_profile or "").strip()
    if not explicit:
        return expected
    try:
        from core.profiles.profile_manager import get_manager
        if get_manager().obtenir_profil(explicit):
            # Une ancienne valeur prayer codée en dur ne doit pas gagner contre
            # un type non religieux clairement enregistré.
            if explicit == "prayer" and expected != "prayer":
                return expected
            return explicit
    except Exception:
        pass
    return expected


def project_content_profile(project: Mapping[str, Any]) -> str:
    """Résout le profil d'un project.json, y compris les anciens schémas."""
    meta = project.get("meta") if isinstance(project.get("meta"), Mapping) else {}
    explicit = project.get("content_profile") or meta.get("profil")
    return resolve_content_profile(project.get("type_contenu", "general"), explicit)


def stamp_project_profile(project: dict[str, Any]) -> dict[str, Any]:
    """Ajoute les champs versionnés sans supprimer les champs historiques."""
    content_type = normalize_content_type(project.get("type_contenu", "general"))
    profile_id = resolve_content_profile(content_type, project.get("content_profile"))
    project["schema_version"] = max(2, int(project.get("schema_version", 1) or 1))
    project["type_contenu"] = content_type
    project["content_profile"] = profile_id
    project.setdefault("meta", {})["profil"] = profile_id
    return project
