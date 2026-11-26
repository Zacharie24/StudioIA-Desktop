"""Compatibilité : le contrat éditorial unique vit dans modules.content.

Ce module existait avant la séparation claire entre la logique « brain » et
les règles éditoriales. Il est conservé comme façade afin qu'un ancien import
ne puisse pas réintroduire une seconde règle différente.
"""

from __future__ import annotations

from modules.content.intent_guard import editorial_contract
from modules.content.intent_guard import audit_content as _audit_content
from modules.content.intent_guard import rewrite_if_needed as _rewrite_if_needed


def audit_content(text: str, content_type: str, language: str) -> list[dict]:
    """Format historique en dictionnaires, règles canoniques partagées."""
    return [
        {"code": issue.code, "label": issue.message, "excerpt": issue.excerpt}
        for issue in _audit_content(text, content_type, language)
    ]


def rewrite_if_needed(text: str, content_type: str, language: str, subject: str,
                      max_attempts: int = 2) -> dict:
    """Délègue au garde éditorial unique, en gardant le format historique."""
    result = _rewrite_if_needed(text, content_type, language, subject, max_attempts)
    result["issues"] = [
        {"code": issue.code, "label": issue.message, "excerpt": issue.excerpt}
        for issue in result.get("issues", [])
    ]
    return result
