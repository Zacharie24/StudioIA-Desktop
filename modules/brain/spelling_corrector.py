# -*- coding: utf-8 -*-
"""
spelling_corrector.py — Correcteur orthographique pour les textes IA

Corrige les erreurs courantes faites par les modèles IA (Ollama, HuggingFace)
ainsi que les confusions fréquentes en français.

Plusieurs couches :
  1. supprimer_balises_ia() — retire les traces de production automatique
                             (dates, "genere automatiquement", "profil",
                             "communauté en ligne").
  2. CORRECTIONS            — fautes de français typiques (ex: chaser -> chasser)
  3. MOTS_ANGLAIS_EN_FR     — mots anglais qui fuient dans un texte français
                             (ex: almighty -> tout-puissant). Curated pour le
                             domaine religieux (prières) où un mot anglais est
                             TOUJOURS une erreur.
  4. CORRECTIONS_EXPRESSIONS — expressions multi-mots (ex: holy spirit,
                             ton volonte -> ta volonté, Tu reveilles-toi ->
                             Tu te réveilles, Philippians4:19 -> Philippiens 4:19).

Les expressions sont appliquées AVANT les mots isolés pour que la variante
composée gagne (holy spirit -> Saint-Esprit, pas saint + Esprit).
"""

import re


# ── 1. Fautes de français typiques de l'IA ─────────────────────────────────
# Format: "mot_erre": "mot_correct"
CORRECTIONS = {
    # Fautes observees en reel (09/08) : "chaser le malheur" (S majuscule
    # manquante) apparait dans les titres et les scripts generes.
    "chaser": "chasser",
    "chassé": "chassé",
    "demende": "demande",
    "demendes": "demandes",
    "priere": "prière",
    "prieres": "prières",
    "chretien": "chrétien",
    "chretienne": "chrétienne",
    "chretiens": "chrétiens",
    "pere": "Père",
    "notre pere": "Notre Père",
    "verite": "vérité",
    "fidele": "fidèle",
    "fidelite": "fidélité",
    "eternel": "éternel",
    "eternelle": "éternelle",
    "glorieux": "glorieux",
    "misericorde": "miséricorde",
    "consolations": "consolations",
    "soit": "soit",
    "sois": "sois",
    "veille": "veille",
    "reveille": "réveille",
    "reveilles": "réveilles",
    "volonte": "volonté",
    "pitie": "pitié",
    "passionant": "passionnant",
    "passionants": "passionnants",
    "passionante": "passionnante",
    "rejoissez": "réjouissez",
    "rejouissez": "réjouissez",
    "journee": "journée",
    "journees": "journées",
    "annee": "année",
    "soiree": "soirée",
    "matinee": "matinée",

    # Confusions classiques de l'IA (contexte priere)
    "jesus": "Jésus",
    "jésus": "Jésus",
    "jesu": "Jésus",
    "jesus christ": "Jésus-Christ",
    "jésus christ": "Jésus-Christ",
    "dieu": "Dieu",
    "demon": "démon",
    "demons": "démons",
    "paradis": "paradis",
    "enfer": "enfer",
    "cieux": "cieux",
}

# ── 2. Mots anglais qui fuient dans un texte français ─────────────────────
# Curated pour le domaine religieux/priere. Un de ces mots dans un texte FR
# est TOUJOURS une erreur de generation (l'IA bascule en anglais par moments).
MOTS_ANGLAIS_EN_FR = {
    "almighty": "tout-puissant",
    "mighty": "puissant",
    "lord": "Seigneur",
    "god": "Dieu",
    "father": "Père",
    "holy": "saint",
    "spirit": "Esprit",
    "savior": "Sauveur",
    "redeemer": "Rédempteur",
    "heaven": "ciel",
    "heavens": "cieux",
    "kingdom": "royaume",
    "throne": "trône",
    "psalm": "psaume",
    "psalms": "psaumes",
    "scripture": "Écriture",
    "scriptures": "Écritures",
    "prayer": "prière",
    "prayers": "prières",
    "faith": "foi",
    "hope": "espérance",
    "love": "amour",
    "peace": "paix",
    "joy": "joie",
    "heart": "cœur",
    "soul": "âme",
    "mercy": "miséricorde",
    "grace": "grâce",
    "glory": "gloire",
    "praise": "louange",
    "worship": "adoration",
    "thanks": "merci",
    "thank": "merci",
    "power": "puissance",
    "strength": "force",
    "refuge": "refuge",
    "shield": "bouclier",
    "armor": "armure",
    "bless": "bénis",
    "blessed": "béni",
    "blessing": "bénédiction",
    "blessings": "bénédictions",
    "protect": "protège",
    "protection": "protection",
    "deliver": "délivre",
    "deliverance": "délivrance",
    "everlasting": "éternel",
    "eternal": "éternel",
    "eternity": "éternité",
    "salvation": "salut",
    "restoration": "restauration",
    "healing": "guérison",
    "victory": "victoire",
    "guidance": "conduite",
    "wisdom": "sagesse",
    "understanding": "compréhension",
    "presence": "présence",
    "angel": "ange",
    "angels": "anges",
    "wonders": "merveilles",
    "miracle": "miracle",
    "miracles": "miracles",
    "we": "nous",
    "our": "notre",
    "you": "vous",
    "your": "votre",
    "my": "mon",
    # "me" est EXCLU exprès : c'est aussi le pronom francais legitime
    # ("aide-moi", "je me tourne") — le convertir fausserait le texte.
    "us": "nous",
    "them": "eux",
    "they": "ils",
    "he": "il",
    "she": "elle",
    "it": "il",
    "his": "son",
    "her": "sa",
    "their": "leur",
    "theirs": "le leur",
    "protege": "protège",
    "protegez": "protégez",
    "proteges": "protèges",
    "aider": "aider",
    "dormir": "dormir",
    "paix": "paix",
}

# ── 3. Expressions multi-mots (appliquees AVANT les mots isoles) ──────────
CORRECTIONS_EXPRESSIONS = [
    (r"\bholy spirit\b", "Saint-Esprit"),
    (r"\bour father\b", "Notre Père"),
    (r"\blord jesus\b", "Seigneur Jésus"),
    (r"\bjesus christ\b", "Jésus-Christ"),
    (r"\bson of god\b", "Fils de Dieu"),
    (r"\bchildren of god\b", "enfants de Dieu"),
    (r"\bgood night\b", "bonne nuit"),
    (r"\bwe thank you\b", "nous te remercions"),
    (r"\bthank you lord\b", "merci Seigneur"),
    (r"\byou\b", "vous"),
    (r"\bwe\b", "nous"),

    # Fautes de grammaire signalees par l'utilisateur (10/08)
    (r"\btu\s+r[eé]veilles\s*-?\s*toi\b", "tu te réveilles"),
    (r"\br[eé]veilles\s*-?\s*toi\b", "réveille-toi"),
    (r"\bre?joissez\s*-?\s*toi\b", "réjouissez-vous"),
    (r"\bton\s+volont[eé]\b", "ta volonté"),
    (r"\bma\s+refuge\b", "mon refuge"),
    (r"\bc(?:œ|oe|e)urs?\s+brises\b", "cœurs brisés"),
    (r"\bc(?:œ|oe|e)urs?\s+blesses\b", "cœurs blessés"),
    (r"\bphilippians", "Philippiens"),
    (r"\bqu['’]ils\s+besoin\b", "dont ils ont besoin"),
    (r"\bqu['’]il\s+besoin\b", "dont il a besoin"),
    (r"([A-Za-zÀ-ÿœŒ])(\d+:\d+)", r"\1 \2"),
]

# ── Patterns de remplacement (pour les expressions) ────────────────────────
CORRECTIONS_PATTERNS = [
    # Espaces manquants avant apostrophes
    (r"(\w)'(\w)", r"\1'\2"),  # Ex: c est -> c'est
    # Espaces doubles
    (r"  +", " "),
]

# ── 4. Balises de production automatique a retirer ──────────────────────────
# Formules qui trahissent qu'une video est generee automatiquement par une IA :
# "cette priere est generee automatiquement", dates, "profil", "en ligne", etc.
# Une video de priere ne doit JAMAIS mentionner la production automatique.

_AUTO_GENERATION = re.compile(
    r"(?i)"
    r"(?:cette\s+pri[eè]re\s+est\s+g[eé]n[eé]r[eé]e(?:e)?\s+automatiquement[^.!?\n]*[.!?\n]?)"
    r"|(?:g[eé]n[eé]r[eé]e(?:e|s)?\s+(?:automatiquement|sp[eé]cialement))"
    r"|(?:automatiquement\s+(?:g[eé]n[eé]r[eé]e(?:e|s)?|cr[eé]e(?:e|s)?))"
    r"|(?:g[eé]n[eé]r[eé]e(?:e|s)?\s+par\s+(?:une\s+)?(?:intelligence\s+artificielle|ia))"
    r"|(?:intelligence\s+artificielle)"
    r"|(?:ia\s+(?:a|avait)\s+(?:g[eé]n[eé]r[eé]|cr[eé]))"
    r"|(?:cr[eé]e(?:e)?\s+automatiquement)"
)

_AUTO_PHRASE_FILTRE = re.compile(
    r"(?i)\bprofil\b|communaut[eé]\s+(?:en\s+ligne|d['’]abonn[eé]s)|membres?\s+de\s+(?:notre|la)\s+communaut[eé]"
)

# Dates sous toutes leurs formes (le jour, le mois, l'annee).
# On exige TOUJOURS l'annee pour la forme numerique, sinon les references
# bibliques ("1:39-45", "23:4", "Romains 5:3-5") seraient prises pour des dates.
_DATE_FR = r"(?i)\b(?:du|de|le|la|ce|cette)\s+\d{1,2}(?:er)?\s+[a-zàâçéèêëîïôùûü]{2,}\s+(?:19|20)\d{2}"
_DATE_NUM = r"(?i)\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"
_ANNEE_NUE = r"\b(?:19|20)\d{2}\b"
_ARTICLE_ORPHELIN = re.compile(r"(?i)\b(?:le|la|les|du|de|des|au|aux|ce|cette|cet|un|une)\s*,")


def supprimer_balises_ia(texte):
    """
    Retire tout ce qui trahit la production automatique d'une video :
    - les phrases du type "Cette priere est generee automatiquement..."
    - les dates (le 9 août 2026, du 09/08/2026, l'annee seule, etc.)
    - les mentions de "profil", "communauté en ligne", "abonnes"

    Les versets (Psaume 23:4) et le contenu de la priere sont conserves :
    seule la date est retiree de la phrase, jamais la phrase entiere.
    """
    if not texte:
        return ""

    # 1) Supprimer uniquement les phrases qui trahissent la production auto
    phrases = re.split(r"(?<=[.!?…])\s+|\n+", texte)
    gardees = []
    for ph in phrases:
        ph_strip = ph.strip()
        if not ph_strip:
            continue
        if _AUTO_GENERATION.search(ph_strip):
            continue
        if _AUTO_PHRASE_FILTRE.search(ph_strip):
            continue
        gardees.append(ph_strip)
    texte = " ".join(gardees)

    # 2) Retirer les fragments de date (jamais la phrase entiere)
    texte = re.sub(_DATE_FR, " ", texte)
    texte = re.sub(_DATE_NUM, " ", texte)
    texte = re.sub(_ANNEE_NUE, " ", texte)

    # 3) Nettoyer les espaces/punctuation laisses par les suppressions
    texte = _ARTICLE_ORPHELIN.sub("", texte)                   # "Le ," -> ""
    texte = re.sub(r"\s+([,.!?;:…])", r"\1", texte)          # espace avant ponct.
    texte = re.sub(r"\(\s*\)", "", texte)                       # parenthèses vides (date retirée dedans)
    texte = re.sub(r"\s{2,}", " ", texte)
    return texte.strip()


def _remplacer_expression(texte, pattern, remplacement):
    """Remplace une expression (regex) en conservant la casse du premier
    caractere du mot trouve. Ex : "Tu reveilles-toi" -> "Tu te réveilles",
    "Rejoissez-toi" -> "Réjouissez-vous"."""
    def repl(m):
        # m.expand() gere les references de groupes (\1) dans le remplacement
        r = m.expand(remplacement)
        if m.group(0) and m.group(0)[0].isupper():
            r = r[:1].upper() + r[1:]
        return r
    return re.sub(pattern, repl, texte, flags=re.IGNORECASE)


def _remplacer_casse(texte, mot_erre, mot_correct):
    """Remplace mot_erre par mot_correct en conservant la casse d'origine."""

    def replace_case(match):
        original = match.group(0)
        if original.isupper():
            return mot_correct.upper()
        elif original[0].isupper():
            return mot_correct.capitalize()
        return mot_correct

    pattern = r'\b' + re.escape(mot_erre) + r'\b'
    return re.sub(pattern, replace_case, texte, flags=re.IGNORECASE)


def corriger_texte(texte):
    """
    Appliquer les corrections orthographiques à un texte
    (fautes FR + mots anglais + expressions).
    """
    if not texte:
        return ""

    # -1. Retirer les balises de production automatique (dates, "genere automatiquement")
    texte = supprimer_balises_ia(texte)

    # 0. Expressions multi-mots d'abord (variante composee gagne)
    for pattern, remplacement in CORRECTIONS_EXPRESSIONS:
        if re.search(pattern, texte, flags=re.IGNORECASE):
            texte = _remplacer_expression(texte, pattern, remplacement)

    # 1. Mots anglais -> francais
    for mot_erre, mot_correct in MOTS_ANGLAIS_EN_FR.items():
        if mot_erre.lower() in texte.lower():
            texte = _remplacer_casse(texte, mot_erre, mot_correct)

    # 2. Fautes de francais
    for mot_erre, mot_correct in CORRECTIONS.items():
        if mot_erre.lower() in texte.lower():
            texte = _remplacer_casse(texte, mot_erre, mot_correct)

    # 3. Accords possessifs fréquents que les correcteurs orthographiques
    # classiques laissent passer (ex. « ton lumière »).
    noms_feminins = (
        r"lumi[eè]re|promesse|v[eé]rit[eé]|conduite|paix|main|parole|gr[aâ]ce|"
        r"foi|pri[eè]re|peur|force|nuit|temp[eê]te|pr[eé]sence|confiance|vie|"
        r"route|douleur|joie|famille|histoire"
    )
    texte = re.sub(
        rf"\bton\s+({noms_feminins})\b",
        lambda m: ("Ta" if m.group(0)[0].isupper() else "ta") + " " + m.group(1),
        texte,
        flags=re.IGNORECASE,
    )

    # 4. Patterns globaux (espaces, apostrophes)
    for pattern, remplacement in CORRECTIONS_PATTERNS:
        texte = re.sub(pattern, remplacement, texte)

    return texte


def corriger_chapitre(texte_chapitre):
    """
    Correction complète d'un chapitre avec vérification
    """
    if not texte_chapitre:
        return texte_chapitre

    texte_corrigé = corriger_texte(texte_chapitre)

    return texte_corrigé


def verifier_chapitre(texte_chapitre):
    """
    Vérifier un chapitre pour détecter les erreurs courantes

    Returns:
        dict avec: {erreurs: [list], correct: bool, texte_corrigé: str}
    """
    if not texte_chapitre:
        return {"erreurs": [], "correct": True, "texte_corrigé": ""}

    erreurs = []

    # Expressions
    for pattern, remplacement in CORRECTIONS_EXPRESSIONS:
        for m in re.finditer(pattern, texte_chapitre, flags=re.IGNORECASE):
            erreurs.append({
                "mot": m.group(0),
                "correct": remplacement,
                "position": m.start(),
                "contexte": texte_chapitre[max(0, m.start()-20):min(len(texte_chapitre), m.start()+20)],
            })

    # Mots anglais puis fautes FR
    tous = {**MOTS_ANGLAIS_EN_FR, **CORRECTIONS}
    for mot_erre, mot_correct in tous.items():
        for m in re.finditer(r'\b' + re.escape(mot_erre) + r'\b',
                             texte_chapitre, flags=re.IGNORECASE):
            erreurs.append({
                "mot": m.group(0),
                "correct": mot_correct,
                "position": m.start(),
                "contexte": texte_chapitre[max(0, m.start()-20):min(len(texte_chapitre), m.start()+20)],
            })

    texte_corrigé = corriger_texte(texte_chapitre)

    return {
        "erreurs": erreurs,
        "correct": len(erreurs) == 0,
        "texte_corrigé": texte_corrigé
    }


def afficher_resultats_verification(texte, resultats):
    """
    Afficher les résultats de la vérification orthographique
    """
    if resultats["correct"]:
        print("[VOIX] Aucune erreur détectée")
        return True

    print(f"[VOIX] {len(resultats['erreurs'])} erreur(s) détectée(s):")
    for err in resultats["erreurs"][:5]:  # Limiter à 5 erreurs
        print(f"  - '{err['mot']}' devrait être '{err['correct']}'")
        print(f"    Contexte: ...{err['contexte']}...")

    return False


if __name__ == "__main__":
    # Test avec les erreurs reelles signalees par l'utilisateur
    test_text = ("Seigneur Dieu almighty, je te prie de nous aider a dormir en paix "
                 "et de chaser le malheur. Lord, holy spirit, we thank you. "
                 "Notre pere, jesus christ nous protege.")
    print("Texte original:", test_text)

    resultats = verifier_chapitre(test_text)
    print("\nVérification:")
    if not resultats["correct"]:
        for err in resultats["erreurs"]:
            print(f"  Erreur: '{err['mot']}' -> '{err['correct']}'")

    print("\nTexte corrigé:", resultats["texte_corrigé"])
