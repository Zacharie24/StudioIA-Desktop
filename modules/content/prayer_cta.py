"""Outro d'engagement sobre pour les prières Studio IA.

La prière reste adressée à Dieu. L'invitation à déposer une intention et à
s'abonner est ajoutée une seule fois, après le corps de la prière, puis se
termine toujours par une bénédiction. Le choix est stable par sujet afin
d'éviter les doublons lors d'une reprise de pipeline.
"""

from __future__ import annotations

import hashlib
import re


_OUTROS = {
    "fr": (
        "Si tu portes une intention, écris-la dans les commentaires : nous prierons avec toi. "
        "Abonne-toi pour recevoir d'autres prières. Que le Seigneur te garde, te relève et te bénisse. Amen.",
        "Dépose ton intention de prière dans les commentaires. Abonne-toi pour continuer à recevoir des prières. "
        "Que la paix du Seigneur demeure sur toi, ta famille et ta maison. Amen.",
        "Écris ton besoin de prière dans les commentaires afin que nous le portions avec foi. "
        "Abonne-toi pour ne pas manquer les prochaines prières. Que Dieu t'accorde sa paix et sa bénédiction. Amen.",
    ),
    "en": (
        "If you carry a prayer request, write it in the comments and we will pray with you. "
        "Subscribe for more prayers. May the Lord keep you, strengthen you, and bless you. Amen.",
        "Share your prayer request in the comments. Subscribe to continue receiving prayers. "
        "May the peace of the Lord rest on you, your family, and your home. Amen.",
    ),
    "ht": (
        "Si ou gen yon sijè lapriyè, ekri li nan kòmantè yo pou nou priye avè w. "
        "Abòne pou resevwa lòt lapriyè. Se pou Seyè a pwoteje w, fòtifye w, epi beni w. Amèn.",
    ),
}


def _language_key(language: str) -> str:
    code = str(language or "fr").lower()
    return "ht" if code.startswith("ht") else "en" if code.startswith("en") else "fr"


def prayer_cta(language: str = "fr", seed: str = "", channel_name: str = "") -> str:
    """Retourne un CTA de prière déterministe, adapté à la langue."""
    options = _OUTROS[_language_key(language)]
    number = int(hashlib.sha256(str(seed).encode("utf-8")).hexdigest()[:8], 16)
    language_key = _language_key(language)
    question = {
        "fr": "Quelle intention veux-tu que nous portions dans la prochaine prière ?",
        "en": "What prayer would you like us to carry in the next prayer?",
        "ht": "Ki sijè lapriyè ou ta renmen nou pote nan pwochen lapriyè a?",
    }[language_key]
    outro = options[number % len(options)]
    channel = str(channel_name or "").strip()
    # L'outro contient déjà l'invitation à s'abonner. On la personnalise au
    # nom de la chaîne au lieu d'ajouter une seconde invitation redondante.
    if channel:
        subscription = {
            "fr": ("Abonne-toi", f"Abonne-toi à {channel}"),
            "en": ("Subscribe", f"Subscribe to {channel}"),
            "ht": ("Abòne", f"Abòne ak {channel}"),
        }[language_key]
        outro = outro.replace(subscription[0], subscription[1], 1)
    return f"{question} {outro}".strip()


def has_prayer_cta(text: str) -> bool:
    value = str(text or "").lower()
    return bool(re.search(r"\b(?:commentaires?|subscribe|abonne(?:-toi|z-vous)|abòne)\b", value))


def cta_word_count(language: str = "fr") -> int:
    return len(re.findall(r"[\wÀ-ÖØ-öø-ÿ]+", prayer_cta(language, "length"), re.UNICODE))


def append_prayer_cta(text: str, language: str = "fr", seed: str = "", channel_name: str = "") -> str:
    """Ajoute l'outro une fois, en déplaçant l'Amen final à la toute fin."""
    body = str(text or "").strip()
    if not body or has_prayer_cta(body):
        return body
    body = re.sub(r"\s+(?:Amen|Am[eè]n)\s*[.!…]*\s*$", "", body, flags=re.IGNORECASE).strip()
    return f"{body}\n\n{prayer_cta(language, seed, channel_name)}".strip()


def without_prayer_cta(text: str, language: str = "fr", seed: str = "",
                       channel_name: str = "") -> str:
    """Retire seulement l'outro normalisé avant l'audit de pureté de prière."""
    outro = prayer_cta(language, seed, channel_name)
    value = str(text or "").strip()
    if value.endswith(outro):
        return value[:-len(outro)].rstrip()
    return value
