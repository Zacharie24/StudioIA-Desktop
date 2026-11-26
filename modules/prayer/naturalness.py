# -*- coding: utf-8 -*-
"""
naturalness.py — NaturalnessEngine : détecter les phrases génériques d'IA.

Une prière « générée » se reconnaît à des signaux répétitifs :
    - ouvertures stéréotypées (« Voici ma proposition », « Dans ce chapitre... »)
    - formules de rédaction (« je te partage cette prière », « en conclusion »)
    - mentions de production automatique / dates / communautés
    - usage répétitif de connecteurs logiques (« afin de », « de plus », « en effet »)
    - phrases toutes longues (aucun rythme), ou ouverture triviale

NaturalnessEngine fournit :
    detecter_phrases_generiques(texte) -> [{phrase, raison}]
    detecter_fautes_intemporalite(texte) -> [raison]
    score_naturalite(texte) -> 0..1  (1 = très naturel)
    ouvrir_par_intro_ia(texte) -> bool

Le Critic s'appuie sur score_naturalite() pour déclencher (ou non) une
réécriture ciblée. On garde ici des RÈGLES déterministes (rapides, sans LLM)
pour que la détection marche même hors-ligne.
"""

import re


# --- Patterns de phrases génériques IA (français + anglais) ------------------
_PATTERNS_GENERIQUES = [
    # Ouvertures / formules de rédaction IA
    r"voici (?:ma|mon|notre)\s+(?:proposition|suggestion|idée|idee)",
    r"je (?:vais|veux|voudrais|souhaite)\s+(?:te|vous)?\s*(?:parler|présenter|montrer|partager)",
    r"aujourd['’]hui[ ,]*(?:nous|je|on)\s*(?:allons|allons voir|vais)",
    r"dans ce (?:chapitre|short|vidéo|video)[ ,]*(?:nous|je|on)",
    r"ce (?:chapitre|short|vidéo|video)\s+(?:traite|parle|aborde|va)",
    r"nous allons (?:voir|découvrir|aborder|parler de)",
    r"on va (?:voir|découvrir|aborder|parler de)",
    r"en conclusion[ ,]*",
    r"pour conclure[ ,]*",
    r"dans cet(?:te)? (?:article|vidéo|short)[ ,]*",
    r"je te partage (?:cette|une|ce)",
    r"je vous partage (?:cette|une|ce)",
    r"je t['’]offre (?:cette|une|ce)",
    r"il est important de (?:noter|souligner|préciser|rappeler)",
    r"il faut savoir que",
    r"comme (?:vous le savez|tu le sais)",
    r"si tu (?:te demandes|te poses la question)",
    r"restez jusqu['’]à la fin",
    r"n['’]oublie pas de t['’]abonner",
    r"abonne-toi[ ,]*",
    r"clique sur (?:le bouton|j['’]aime)",
    # Production automatique / mentions interdites
    r"g[eé]n[eé]r[eé]e?\s+(?:automatiquement|par une ia)",
    r"intelligence artificielle",
    r"g[eé]n[eé]r[eé]e?\s+par\s+(?:une\s+)?(?:ia|intelligence)",
    r"cr[eé]e?\s+automatiquement",
    r"en ligne[ ,]*(?:pour|avec)",
    r"notre profil",
    # Rédaction générique / vide de sens
    r"il convient de (?:noter|préciser|souligner)",
    r"de plus[ ,]*",
    r"en effet[ ,]*",
    r"par ailleurs[ ,]*",
    r"d['’]une manière générale",
    r"il est à noter que",
    r"cet article (?:a pour but|vise à)",
]

_PATTERNS_GENERIQUES_EN = [
    r"here (?:is|'s) (?:my|our|a) (?:suggestion|proposal)",
    r"in this (?:chapter|video|short)[ ,]*(?:we|I)",
    r"this (?:chapter|video|short) (?:will|covers|deals with)",
    r"today we['’ ]?ll (?:look|talk|discuss|explore)",
    r"we will (?:look|talk|discuss|explore)",
    r"don['’]t forget to (?:subscribe|like)",
    r"make sure to (?:watch|stay)",
    r"generated automatically",
    r"artificial intelligence",
]

# Dates (une prière doit être intemporelle)
_DATE_RE = re.compile(
    r"(?i)\b(?:en\s+)?(?:19|20)\d{2}\b"
    r"|\b(?:le|du|de|ce|cette)\s+\d{1,2}(?:er)?\s+(?:janvier|février|mars|avril|mai|juin|"
    r"juillet|août|septembre|octobre|novembre|décembre)\b"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"
)

# Connecteurs dont l'abus trahit la rédaction IA
_CONNECTEURS = [
    "afin de", "afin que", "de plus", "en effet", "par ailleurs", "ainsi",
    "également", "de même", "cependant", "néanmoins", "toutefois", "en outre",
    "d'ailleurs", "par conséquent", "en conclusion", "plus précisément",
]

_MOTS_VIDES_FREQ = {
    "le", "la", "les", "un", "une", "des", "de", "du", "au", "aux", "et", "ou",
    "il", "elle", "ils", "elles", "je", "tu", "nous", "vous", "on", "dans",
    "pour", "par", "sur", "avec", "que", "qui", "quoi", "dont", "est", "sont",
    "a", "avait", "ont", "pas", "ne", "plus", "mais", "car", "the", "and",
    "of", "to", "in", "is", "are", "for", "a", "an", "se", "me", "te", "nous",
}


def detecter_phrases_generiques(texte):
    """
    Retourne la liste des phrases (extraits) qui contiennent un signal générique.
    Returns:
        list[dict] : [{phrase, raison, position}]
    """
    if not texte:
        return []
    patterns = _PATTERNS_GENERIQUES + _PATTERNS_GENERIQUES_EN
    resultats = []
    for pat in patterns:
        for m in re.finditer(pat, texte, flags=re.IGNORECASE):
            debut = max(0, m.start() - 40)
            fin = min(len(texte), m.end() + 40)
            resultats.append({
                "phrase": texte[debut:fin].strip(),
                "raison": pat,
                "position": m.start(),
            })
    # Dates
    for m in _DATE_RE.finditer(texte):
        resultats.append({
            "phrase": texte[max(0, m.start()-30):min(len(texte), m.end()+30)].strip(),
            "raison": "date (intemporalité violée)",
            "position": m.start(),
        })
    return resultats


def detecter_fautes_intemporalite(texte):
    """Liste des raisons d'atteinte à l'intemporalité (dates, etc.)."""
    return [r["raison"] for r in detecter_phrases_generiques(texte)
            if "date" in r["raison"]]


def _phrases(texte):
    return [p.strip() for p in re.split(r"(?<=[.!?…])\s+|\n+", texte) if p.strip()]


def score_naturalite(texte):
    """
    Score 0..1 du caractère naturel d'un texte de prière.
      1.0 - 0.30 × (phrases génériques détectées / nb phrases)
           - 0.20 × (connecteurs abusifs > 6% des phrases)
           - 0.15 × (phrases très longues > 60 mots)
           - 0.15 × (répétition excessive de « Seigneur » en ouverture de phrases)
    Un texte 100% naturel (aucun signal) obtient 1.0.
    """
    if not texte:
        return 0.0
    phrases = _phrases(texte)
    if not phrases:
        return 0.0
    nb = len(phrases)

    penalite = 0.0

    # 1. Phrases génériques IA
    generiques = detecter_phrases_generiques(texte)
    penalite += min(0.30, 0.30 * (len(generiques) / max(1, nb)))

    # 2. Abus de connecteurs logiques
    connecteurs = sum(texte.lower().count(c) for c in _CONNECTEURS)
    if connecteurs / nb > 0.06:
        penalite += 0.20

    # 3. Phrases très longues (aucun rythme)
    longues = sum(1 for p in phrases if len(p.split()) > 60)
    penalite += min(0.15, 0.15 * (longues / nb))

    # 4. Ouvertures de phrases toutes identiques (« Seigneur, ... »)
    debuts = [re.match(r"[A-Za-zÀ-ÿœŒ']+", p) for p in phrases]
    debuts = [m.group(0).lower() for m in debuts if m]
    if debuts:
        plus_freq = max(set(debuts), key=debuts.count)
        taux = debuts.count(plus_freq) / len(debuts)
        if taux > 0.30:
            penalite += 0.15

    return round(max(0.0, min(1.0, 1.0 - penalite)), 4)


def ouvrir_par_intro_ia(texte):
    """True si le texte COMMENCE par un signal IA (intro à retirer)."""
    if not texte:
        return False
    debut = texte[:160]
    return bool(detecter_phrases_generiques(debut))


def extraire_premieres_phrases(texte, n=3):
    """Les n premières phrases (utile au Critic pour vérifier l'accroche)."""
    return _phrases(texte)[:n]


def _phrases_suppr_intro_ia(texte, intros_priere=False):
    """
    Supprime une intro IA résiduelle en début de texte (sécurité, ne touche
    jamais le corps de la prière) : « Voici... », « Dans ce chapitre... »,
    « Bonjour cher ami... », formules de production automatique en tête.

    `intros_priere=True` ajoute aussi les ouvertures prière reproduites
    VERBATIM (« Ferme les yeux en cet instant... », « Seigneur, nous voici
    devant toi... », « Viens à lui tel que tu es... », etc.). Depuis la
    demande utilisateur (11/08), on applique ce strip à TOUS les chapitres
    (y compris le 1) : le modèle doit inventer SA propre formulation, pas
    recopier mot à mot les exemples. Une ouverture ORIGINALE n'est jamais
    touchée (seule la première phrase, si elle correspond, est retirée).
    """
    if not texte:
        return texte
    texte_clean = texte.lstrip()
    patterns = [
        r"^(?:Voici[^.!?\n]*[.!?\n]\s*)",
        r"^(?:Dans ce (?:chapitre|short|vidéo|video)[^.!?\n]*[.!?\n]\s*)",
        r"^(?:Bonjour (?:cher|chers|tous|toutes|mon cher ami|bien-aim[eé]e?)[^.!?\n]*[.!?\n]\s*)",
        r"^(?:Cette pri[eè]re est g[eé]n[eé]r[eé]e[^.!?\n]*[.!?\n]\s*)",
        r"^(?:Je te partage (?:cette|une|ce)[^.!?\n]*[.!?\n]\s*)",
    ]
    if intros_priere:
        patterns = [
            r"^(?:Ferme les yeux en cet instant[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Pose ta main sur ton c[oœ]ur et respire doucement[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Seigneur,?\s+nous voici devant toi[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Il est des nuits o[uù] les mots manquent[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Arr[êe]te-toi un instant[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Viens à lui tel que tu es[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Respire lentement[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Qu['’]y a-t-il au fond de ton c[oœ]ur[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Quelle que soit la nuit, l['’]aube vient de Dieu[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Close your eyes right now[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Place your hand on your heart and breathe slowly[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Lord,?\s+here we are before you[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Come to him as you are[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Breathe slowly[^.!?\n]*[.!?\n]\s*)",
            r"^(?:What is at the bottom of your heart[^.!?\n]*[.!?\n]\s*)",
            r"^(?:Whatever the night, the dawn comes from God[^.!?\n]*[.!?\n]\s*)",
        ] + patterns
    for pat in patterns:
        avant = texte_clean
        texte_clean = re.sub(pat, "", texte_clean, count=1, flags=re.IGNORECASE | re.MULTILINE)
        if texte_clean != avant:
            break
    return texte_clean.strip()
