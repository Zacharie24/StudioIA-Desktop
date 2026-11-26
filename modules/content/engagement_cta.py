"""Outro unique, pertinent et adapté au type de contenu et à la chaîne."""

from __future__ import annotations

import hashlib
import re


def _channel_label(channel_name: str) -> str:
    name = re.sub(r"\s+", " ", str(channel_name or "")).strip()
    return f" {name}" if name else ""


def final_engagement_cta(content_type: str, language: str, channel_name: str = "",
                         seed: str = "") -> str:
    """Retourne un seul CTA de fin ; jamais un CTA par chapitre."""
    kind = str(content_type or "general").lower()
    lang = str(language or "fr").lower()
    channel = _channel_label(channel_name)
    subscribe_en = f"Subscribe to{channel}" if channel else "Subscribe"
    subscribe_fr = f"Abonne-toi à{channel}" if channel else "Abonne-toi"
    subscribe_ht = f"Abòne ak{channel}" if channel else "Abòne"

    topic_key = hashlib.sha256(
        f"{kind}|{lang}|{channel_name}|{seed}".encode("utf-8")
    ).digest()[0]
    # Les histoires pour enfants restent sans demande d'abonnement ni de
    # données personnelles : elles se terminent par une question sur l'histoire.
    if kind == "kids_story":
        if lang.startswith("en"):
            child_questions = (
                "Which part of the story did you like best? You can talk about it with a trusted grown-up.",
                "What other choice could the character have made? Share your idea with a grown-up.",
                "Which moment made you smile or think? You can tell a trusted grown-up.",
            )
        elif lang.startswith("ht"):
            child_questions = (
                "Ki pati nan istwa a ou te pi renmen? Ou ka pale sou sa ak yon granmoun ou fè konfyans.",
                "Ki lòt chwa pèsonaj la te ka fè? Pale sou lide ou ak yon granmoun.",
                "Ki moman ki te fè w souri oswa reflechi? Ou ka pataje sa ak yon granmoun ou fè konfyans.",
            )
        else:
            child_questions = (
                "Quelle partie de l'histoire as-tu préférée ? Tu peux en parler avec un adulte de confiance.",
                "À ton avis, quel autre choix le personnage aurait-il pu faire ? Parles-en avec un adulte.",
                "Quel moment t'a fait sourire ou réfléchir ? Tu peux partager ton idée avec un adulte.",
            )
        return child_questions[topic_key % len(child_questions)]
    if lang.startswith("en"):
        if kind == "storytelling":
            questions = (
                "What would you have done in that moment? Share your answer in the comments.",
                "Which choice changed the story most? Tell us what you think in the comments.",
                "Did you expect that ending? Share your reaction below.",
            )
            return f"{questions[topic_key % len(questions)]} {subscribe_en} for another story."
        if kind in {"documentary", "educational", "fun_facts"}:
            questions = (
                "Which fact surprised you most? Tell us in the comments.",
                "What would you like us to explain next? Leave your idea below.",
                "Which detail will you remember tomorrow? Share it in the comments.",
            )
            return f"{questions[topic_key % len(questions)]} {subscribe_en} for more."
        return (
            "What part of this stayed with you most? Tell us in the comments. "
            f"{subscribe_en} for more thoughtful stories and ideas."
        )
    if lang.startswith("ht"):
        if kind == "storytelling":
            questions = (
                "Si se te ou menm nan sitiyasyon sa a, ki chwa ou t ap fè? Ekri opinyon ou nan kòmantè yo.",
                "Ki desizyon ki te chanje istwa a plis? Di nou sa ou panse.",
                "Èske fen an te siprann ou? Pataje reyaksyon ou nan kòmantè yo.",
            )
            return f"{questions[topic_key % len(questions)]} {subscribe_ht} pou pwochen istwa a."
        if kind in {"documentary", "educational", "fun_facts"}:
            questions = (
                "Ki enfòmasyon ki te pi siprann ou? Ekri sa nan kòmantè yo.",
                "Ki sijè ou ta renmen nou esplike apre? Kite lide ou anba videyo a.",
                "Ki detay ou pral sonje demen? Pataje li nan kòmantè yo.",
            )
            return f"{questions[topic_key % len(questions)]} {subscribe_ht} pou plis."
        return f"Ki lide ou te renmen plis? Di nou sa nan kòmantè yo. {subscribe_ht} pou lòt kontni itil."
    if kind == "storytelling":
        questions = (
            "À sa place, quel choix aurais-tu fait ? Raconte-nous ton point de vue en commentaire.",
            "Quel choix a le plus changé cette histoire ? Dis-nous ce que tu en penses.",
            "T'attendais-tu à cette fin ? Partage ta réaction dans les commentaires.",
        )
        return f"{questions[topic_key % len(questions)]} {subscribe_fr} pour la prochaine histoire."
    if kind in {"documentary", "educational", "fun_facts"}:
        questions = (
            "Quel fait t'a le plus surpris ? Dis-le-nous en commentaire.",
            "Quel sujet aimerais-tu voir expliqué ensuite ? Écris ton idée en commentaire.",
            "Quel détail retiendras-tu demain ? Partage-le en commentaire.",
        )
        return f"{questions[topic_key % len(questions)]} {subscribe_fr} pour découvrir la suite."
    return (
        "Quelle idée retiens-tu le plus ? Dis-le dans les commentaires. "
        f"{subscribe_fr} pour d'autres contenus qui font réfléchir."
    )


def append_final_engagement(text: str, content_type: str, language: str,
                            channel_name: str = "", seed: str = "") -> str:
    """Ajoute l'outro une seule fois au texte complet de la dernière partie."""
    body = str(text or "").strip()
    cta = final_engagement_cta(content_type, language, channel_name, seed)
    if not body or not cta:
        return body
    if cta.lower() in body.lower():
        return body
    return f"{body}\n\n{cta}".strip()
