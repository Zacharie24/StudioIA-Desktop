# -*- coding: utf-8 -*-
"""Validation déterministe du cadre éditorial d'un contenu généré.

Le modèle peut écrire un texte grammaticalement plausible tout en changeant de
locuteur, de langue ou de registre. Ce module formalise le contrat éditorial
par type de contenu et bloque les cas clairement incohérents avant le TTS.
Une réécriture LLM est permise, mais bornée et toujours revalidée.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    excerpt: str


_PRAYER_FORBIDDEN_AFFECTION = re.compile(
    r"\b(?:mon amour|ma petite amie|mon amoureux|cher amoureux|chers? amis?|"
    r"mon cher ami|ma ch[eè]re amie|bien-aim[ée]s?)\b", re.IGNORECASE,
)
_PRAYER_AUDIENCE = re.compile(
    r"\b(?:r[eéè]p[eéè]tez(?: après moi)?|"
    r"r[eéè]p[eéè]t(?:e|es|ez)(?: après moi| avec moi)?|tu peux maintenant|vous pouvez maintenant|"
    r"contacte-moi|rejoins-moi|je suis l[àa] pour toi|prends ma main)\b",
    re.IGNORECASE,
)
_STAGE_DIRECTION = re.compile(
    r"\((?:\d+\s*mots?|r[eé]p[ée]t(?:er|ez)|r[eé]p[eé]tition guid[eé]e?|"
    r"le ton doit|pause\s*\.\.\.)[^)]*\)", re.IGNORECASE,
)
_PRODUCTION_ASIDE = re.compile(
    r"(?:"
    # Présentation de la vidéo au lieu de son contenu.
    r"\b(?:dans cette vid[eé]o|dans ce short|in this video|in this short)\b"
    r".{0,100}\b(?:nous allons|on va|je vais|vous allez|we will|we're going to|we are going to)\b"
    r"|\b(?:cette vid[eé]o|ce short|this video|this short)\s+(?:va|doit|will|is going to)\s+"
    r"(?:montrer|pr[eé]senter|faire|parler|raconter|commencer|se terminer|show|present|do|tell|start|end)\b"
    # Directives audibles de voix ou de lecture.
    r"|\b(?:utilise|adopte|prends|lis|parle|raconte|prononce|use|adopt|read|speak|narrate|deliver)\s+"
    r"(?:avec\s+|in\s+|with\s+)?(?:une?\s+)?(?:voix|ton|timbre|voice|tone)\b"
    r".{0,55}\b(?:calme|douce?|grave|lent|pos[eé]e|apaisant|soft|gentle|calm|deep|slow|soothing)\b"
    r"|\b(?:la|ta|une|the|your|a)\s+(?:voix|voice|narration|delivery)\s+"
    r"(?:doit|devrait|sera|should|must|needs to)\s+(?:[êe]tre|sonner|be|sound)?\s*"
    r"(?:calme|douce?|grave|lent|pos[eé]e|soft|gentle|calm|deep|slow|soothing)\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)
# Un vrai identifiant mêle lettre + chiffre (xavier123, user-9a), contrairement
# à une référence biblique comme « Psaume 23:4 » qui doit rester légitime.
_HANDLE = re.compile(r"(?:@\w+|\b(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)[A-Za-z][A-Za-z0-9_-]{3,}\b)", re.UNICODE)
_ENGLISH_MARKERS = re.compile(r"\b(?:may|with|your|yours|all\s+day\s+long|the\s+peace|thank\s+you)\b", re.IGNORECASE)
_ITALIAN_MARKERS = re.compile(r"\b(?:io|questa|notte|mio|tua|presenza|insieme|brevissimo)\b", re.IGNORECASE)
_GOD_ADDRESS = re.compile(r"\b(?:seigneur|p[eè]re(?:\s+c[eé]leste)?|dieu|j[eé]sus|christ)\b", re.IGNORECASE)
_PRAYER_DESCRIPTION = re.compile(r"\b(?:dans cette (?:courte )?pri[eè]re|nous allons prier|je te partage une pri[eè]re|ce moment de pri[eè]re)\b", re.IGNORECASE)
_GUIDED_TRANSITION = re.compile(r"\b(?:je t['’]invite maintenant|prends un instant|si tu le souhaites|dans ton c[oœ]ur,? tu peux)\b", re.IGNORECASE)
_KIDS_PROTECTED_BRANDS = re.compile(
    r"\b(?:disney|pixar|marvel|pokemon|pokémon|frozen|elsa|spider[ -]?man|batman|peppa\s+pig|paw\s+patrol|pat'?patrouille)\b",
    re.IGNORECASE,
)
_FR_TON_FEMININE = re.compile(
    r"\bton\s+(lumi[eè]re|promesse|v[eé]rit[eé]|conduite|paix|main|parole|"
    r"gr[aâ]ce|foi|pri[eè]re|peur|force|nuit|temp[eê]te|pr[eé]sence|"
    r"confiance|vie|route|douleur|joie|famille|histoire)\b",
    re.IGNORECASE,
)


def _excerpt(text: str, start: int, width: int = 100) -> str:
    return text[max(0, start - 30):start + width].strip()


def _normalized_sentence(sentence: str) -> str:
    value = unicodedata.normalize("NFKD", sentence.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def remove_repeated_chapter_lines(text: str, previous_text: str = "",
                                  min_words: int = 7,
                                  chapter_title: str = "") -> tuple[str, list[str]]:
    """Remove copied sentences, repeated lines, and a leaked chapter heading.

    Very short prayer refrains remain untouched. Repeated sentences of seven
    words or more are removed deterministically before they reach TTS.
    """
    prior = {
        _normalized_sentence(sentence)
        for sentence in re.split(r"(?<=[.!?…])\s+", str(previous_text or ""))
    }
    removed: list[str] = []
    paragraphs = []
    seen_current: set[str] = set()
    title_normalized = _normalized_sentence(chapter_title) if chapter_title else ""
    for paragraph in str(text or "").splitlines():
        sentences = re.split(r"(?<=[.!?…])\s+", paragraph)
        kept = []
        for sentence in sentences:
            normalized = _normalized_sentence(sentence)
            word_count = len(normalized.split())
            if title_normalized and normalized == title_normalized:
                removed.append(sentence.strip())
            elif word_count >= min_words and (normalized in prior or normalized in seen_current):
                removed.append(sentence.strip())
            elif sentence.strip():
                kept.append(sentence.strip())
                if word_count >= min_words:
                    seen_current.add(normalized)
        if kept:
            paragraphs.append(" ".join(kept))
    return "\n\n".join(paragraphs).strip(), removed


def editorial_contract(content_type: str, language: str, subject: str = "") -> str:
    """Instructions compactes injectables dans le prompt de tout générateur."""
    language_name = "français" if language in {"fr", "fr-FR"} else "créole haïtien" if language in {"ht", "ht-HT"} else "la langue demandée"
    if content_type == "priere":
        return f"""CONTRAT ÉDITORIAL — PRIÈRE
- Écris uniquement en {language_name}. Sujet : « {subject} ».
- Le seul destinataire du texte est Dieu. Parle-lui directement à la première personne : « Seigneur, je… », « Père, nous te… ».
- La prière s'adresse à toute l'audience, jamais à un demandeur particulier. Si un besoin vient des commentaires, traite-le comme un besoin partagé : prie pour toutes les personnes qui vivent une situation semblable, sans raconter ni révéler le cas individuel.
- Ouvre directement sur une situation concrète liée au sujet, puis garde un seul besoin central et une progression naturelle. Évite les formules interchangeables, les répétitions de prières récentes et les promesses de résultat.
- Une seule parenthèse guidée est admise si elle est utile : annonce-la clairement (« Je t'invite maintenant à dire dans ton cœur… »), donne UNE déclaration courte adaptée au sujet, puis reviens immédiatement à Dieu par « Seigneur… ». Elle ne doit jamais devenir un discours au public.
- Ne t'adresse jamais au public avec une formule affective (« mon amour », « ma petite amie », « mon ami »), ne joue pas Dieu à sa place et n'emploie aucun appel à l'action. Si une bénédiction est nécessaire, formule-la à Dieu : « Seigneur, bénis celles et ceux qui écoutent ».
- Aucun nom d'utilisateur, identifiant, commentaire cité, détail privé, consigne de réalisation, nombre de mots ou indication de ton.
- N'écris jamais une phrase qui explique ce que la vidéo va faire, ni une instruction de narration comme « utilise une voix douce/grave », « parle lentement » ou « read this in a calm voice ». Ces consignes ne doivent jamais être prononcées.
- Ne décris pas une prière : prie réellement. Le texte doit être spirituellement sobre, respectueux et naturel."""
    if content_type == "storytelling":
        return f"""CONTRAT ÉDITORIAL — RÉCIT
- Écris uniquement en {language_name}. Sujet : « {subject} ».
- Garde un seul narrateur cohérent et une progression : situation, tension, évolution, résolution.
- Les changements de personnage ou de point de vue doivent être explicitement introduits. Aucun commentaire de production, aucune consigne au lecteur, aucun nom d'utilisateur inventé.
- Le texte est destiné à être prononcé : n'inclus aucune instruction de voix, de timbre, de rythme, de montage, de musique ou de caméra, ni de phrase disant ce que la vidéo va faire.
- Ne mélange pas une prière, un sermon ou un appel au public dans un récit, sauf si le sujet le demande explicitement."""
    if content_type == "kids_story":
        return f"""CONTRAT ÉDITORIAL — HISTOIRE POUR ENFANTS
- Écris uniquement en {language_name}. Sujet : « {subject} ».
- Raconte une histoire originale, douce et claire pour des enfants de 5 à 8 ans : début, petit problème sans danger, entraide, résolution rassurante.
- Emploie un seul personnage principal cohérent, un vocabulaire simple et des phrases courtes.
- N'utilise aucun personnage, univers ou nom de franchise existante. N'ajoute ni peur intense, violence, mort, moquerie, menace, publicité ni appel à s'abonner.
- Le narrateur raconte naturellement, sans prière, sermon, consigne de production ou commentaire au public."""
    if content_type in {"fun_facts", "educational", "documentary"}:
        return f"""CONTRAT ÉDITORIAL — CONTENU FACTUEL
- Écris uniquement en {language_name}. Sujet : « {subject} ».
- N'invente aucun chiffre, date, citation, source, témoin, étude ou spécialiste.
- Distingue clairement les faits établis, les estimations et les hypothèses.
- Conserve une progression logique et des transitions explicites.
- Le texte est uniquement la narration à prononcer : exclue les directives de voix, de timbre, de rythme ou de montage et les commentaires sur la vidéo elle-même.
- Aucun commentaire de production, aucune consigne technique ni changement de langue."""
    return f"""CONTRAT ÉDITORIAL — CONTENU GÉNÉRAL
- Écris uniquement en {language_name}. Sujet : « {subject} ».
- Choisis une seule posture (narrateur, conseil ou explication) et conserve-la du début à la fin.
- Toute transition de personne, de destinataire ou de registre doit être explicite et naturelle.
- Le texte est uniquement la narration finale : aucune directive de voix/timbre/rythme, aucun commentaire sur la vidéo ou le montage.
- Aucun fragment dans une autre langue, identifiant d'utilisateur, consigne technique ou commentaire sur la génération."""


def audit_content(text: str, content_type: str, language: str,
                  previous_text: str = "", chapter_title: str = "") -> list[Issue]:
    """Retourne les incohérences certaines; ne prétend pas corriger la théologie."""
    text = (text or "").strip()
    issues: list[Issue] = []
    if not text:
        return [Issue("EMPTY", "Le texte est vide.", "")]

    def add_all(code: str, message: str, pattern: re.Pattern[str]) -> None:
        for match in pattern.finditer(text):
            issues.append(Issue(code, message, _excerpt(text, match.start())))

    if language in {"fr", "fr-FR"}:
        add_all("LANGUAGE_LEAK_EN", "Fragment anglais détecté dans un contenu français.", _ENGLISH_MARKERS)
        italian = list(_ITALIAN_MARKERS.finditer(text))
        if len(italian) >= 2:
            issues.append(Issue("LANGUAGE_LEAK_IT", "Plusieurs marqueurs italiens détectés dans un contenu français.", _excerpt(text, italian[0].start())))

    add_all("STAGE_DIRECTION", "Consigne de production visible dans le texte final.", _STAGE_DIRECTION)
    add_all("PRODUCTION_ASIDE", "Commentaire sur la vidéo ou directive de voix à prononcer détecté.", _PRODUCTION_ASIDE)
    add_all("USER_HANDLE", "Identifiant d'utilisateur visible dans le texte final.", _HANDLE)
    if language in {"fr", "fr-FR"}:
        add_all(
            "FR_POSSESSIVE_GENDER",
            "Accord du possessif incorrect : nom féminin précédé de « ton ».",
            _FR_TON_FEMININE,
        )
    normalized_title = _normalized_sentence(chapter_title) if chapter_title else ""
    if normalized_title:
        for sentence in re.split(r"(?<=[.!?…])\s+", text):
            if _normalized_sentence(sentence) == normalized_title:
                issues.append(Issue(
                    "CHAPTER_TITLE_LEAK",
                    "Le titre de section apparaît comme une phrase de narration.",
                    sentence.strip()[:140],
                ))
    if previous_text:
        previous_sentences = {
            _normalized_sentence(sentence)
            for sentence in re.split(r"(?<=[.!?…])\s+", previous_text)
        }
        for sentence in re.split(r"(?<=[.!?…])\s+", text):
            normalized = _normalized_sentence(sentence)
            # Les refrains très courts restent possibles, mais une phrase
            # complète répétée de 7 mots ou plus doit être revue.
            if len(normalized.split()) >= 7 and normalized in previous_sentences:
                issues.append(Issue(
                    "REPEATED_CHAPTER_LINE",
                    "Phrase entière déjà utilisée dans une partie précédente.",
                    sentence.strip()[:140],
                ))
    current_sentences: set[str] = set()
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        normalized = _normalized_sentence(sentence)
        if len(normalized.split()) < 7:
            continue
        if normalized in current_sentences:
            issues.append(Issue(
                "REPEATED_CHAPTER_LINE",
                "Phrase entière répétée dans le même chapitre.",
                sentence.strip()[:140],
            ))
        current_sentences.add(normalized)
    if content_type == "priere":
        if not _GOD_ADDRESS.search(text):
            issues.append(Issue("PRAYER_NO_GOD", "Une prière doit s'adresser explicitement à Dieu.", text[:100]))
        audience_hits = list(_PRAYER_AUDIENCE.finditer(text))
        for match in _PRAYER_FORBIDDEN_AFFECTION.finditer(text):
            issues.append(Issue("PRAYER_INAPPROPRIATE_ADDRESS", "Formule affective ou relationnelle inadaptée dans une prière.", _excerpt(text, match.start())))
        has_transition = bool(_GUIDED_TRANSITION.search(text))
        # Une unique invitation, clairement annoncée, est une technique
        # pastorale valable. Sans transition (ou avec plusieurs dérives), le
        # modèle a changé de rôle de manière confuse.
        if not has_transition or len(audience_hits) > 2:
            for match in audience_hits:
                issues.append(Issue("PRAYER_AUDIENCE_ROLE", "Adresse au public ou formule affective inadaptée dans une prière directe.", _excerpt(text, match.start())))
        add_all("PRAYER_DESCRIPTION", "Le texte décrit la prière au lieu de prier directement.", _PRAYER_DESCRIPTION)
    if content_type == "kids_story":
        add_all("KIDS_PROTECTED_CHARACTER", "Référence à une franchise ou un personnage protégé dans une histoire originale pour enfants.", _KIDS_PROTECTED_BRANDS)

    seen: set[tuple[str, str]] = set()
    return [i for i in issues if not ((i.code, i.excerpt) in seen or seen.add((i.code, i.excerpt)))]


def rewrite_if_needed(text: str, content_type: str, language: str, subject: str,
                      max_attempts: int = 2, previous_text: str = "",
                      chapter_title: str = "") -> dict:
    """Réécrit au plus deux fois, puis refuse le texte s'il reste incohérent."""
    issues = audit_content(
        text, content_type, language, previous_text=previous_text,
        chapter_title=chapter_title,
    )
    revisions = 0
    while issues and revisions < max(0, max_attempts):
        try:
            from modules.llm import appeler_llm
            detail = "\n".join(f"- {i.code}: {i.message} ({i.excerpt[:90]})" for i in issues[:8])
            prompt = f"""Tu es un éditeur strict. Réécris le texte ci-dessous sans l'allonger inutilement.
{editorial_contract(content_type, language, subject)}

ERREURS À CORRIGER :
{detail}

Conserve seulement les idées compatibles avec le sujet. Retire entièrement toute note de réalisation,
instruction de voix/timbre/rythme, ou phrase qui parle de la vidéo au lieu de traiter son sujet.
Ne reprends aucune phrase entière déjà utilisée dans les passages précédents; conserve seulement
les refrains de six mots ou moins qui sont clairement volontaires. Ne répète pas le titre de section
« {chapter_title} ». Corrige les accords grammaticaux. Ne remplace pas une note retirée par une autre.
Ne commente pas tes corrections.
Réponds uniquement par le texte final.

PASSAGES DÉJÀ ÉCRITS — À NE PAS REPRENDRE :
{previous_text[-5000:] if previous_text else '(aucun)'}

TEXTE :
{text}"""
            candidate = appeler_llm(prompt, temperature=0.2, max_tokens=1200).strip()
        except Exception:
            candidate = ""
        if not candidate or candidate == text:
            break
        text = candidate
        revisions += 1
        issues = audit_content(
            text, content_type, language, previous_text=previous_text,
            chapter_title=chapter_title,
        )
    return {"text": text, "ok": not issues, "issues": issues, "revisions": revisions}
