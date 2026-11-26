# -*- coding: utf-8 -*-
"""
protect_refs.py — Protège les références bibliques et les balises SSML pendant
les corrections de langue.

Pourquoi :
    - Une référence biblique (« Psaume 23:4 », « Jean 3:16 », « Romains 5:3-5 »)
      ne doit JAMAIS être « corrigée » (un correcteur ajoute des espaces autour
      du deux-points : « Psaume 23 : 4 ») — elle serait mal lue par la TTS.
    - Une balise SSML (« <break time="500ms"/> », « <prosody>…</prosody> »)
      est de la MISE EN FORME, pas du texte : le correcteur ne doit pas y toucher.

Stratégie :
    proteger(texte) remplace chaque référence/balise par un jeton neutre
    (« ##P0## ») ; les correcteurs travaillent sur le texte protégé ; puis
    restaurer(texte, pieces) réinjecte les originaux. Le jeton ne ressemble à
    aucun mot français ni anglais → aucun correcteur ne le modifie.
"""

import re


# Noms de livres bibliques (français). Triés du plus long au plus court pour
# que « Cantique des Cantiques » gagne avant une correspondance partielle.
_LIVRES = [
    "Cantique des Cantiques",
    "1 Corinthiens", "2 Corinthiens", "1 Thessaloniciens", "2 Thessaloniciens",
    "1 Chroniques", "2 Chroniques", "1 Samuel", "2 Samuel", "1 Rois", "2 Rois",
    "1 Pierre", "2 Pierre", "1 Jean", "2 Jean", "3 Jean", "1 Timothée", "2 Timothée",
    "Ecclésiaste", "Lamentations", "Deutéronome", "Genèse", "Exode", "Lévitique",
    "Nombres", "Josué", "Juges", "Ruth", "Esther", "Proverbes", "Ésaïe", "Esaïe",
    "Ézéchiel", "Ezechiel", "Jérémie", "Jeremie", "Michée", "Michee", "Sophonie",
    "Habacuc", "Zacharie", "Malachie", "Apocalypse", "Philippiens", "Colossiens",
    "Galates", "Éphésiens", "Ephesiens", "Philémon", "Philemon", "Hébreux",
    "Hebreux", "Jacques", "Jude", "Psaumes", "Psaume", "Matthieu", "Marc", "Luc",
    "Jean", "Actes", "Romains", "Osée", "Osee", "Joël", "Joel", "Amos", "Abdias",
    "Jonas", "Nahum", "Aggée", "Aggee", "Daniel", "Job",
]
_LIVRES = sorted(_LIVRES, key=len, reverse=True)

# Référence : « Livre N », « Livre N:M », « Livre N:M-P », « Livre N:M,P », …
# Le mot « chapitre » seul (« au chapitre 3 ») n'est PAS une référence biblique.
_PATTERN_BIBLE = re.compile(
    r"\b(?:" + "|".join(re.escape(l) for l in _LIVRES) + r")\s+"
    r"\d{1,3}(?::\d{1,3}(?:\s*[-–]\s*\d{1,3})?"
    r"(?:\s*,\s*\d{1,3}(?:\s*[-–]\s*\d{1,3})?)*)?",
    re.IGNORECASE,
)

# Balises SSML/XML : <break/>, <prosody …>…</prosody>, <p>, <s>, etc.
_PATTERN_BALISE = re.compile(r"</?[a-zA-Z][^>]{0,200}>")


def proteger(texte):
    """
    Remplace les références bibliques et balises SSML par des jetons.
    Returns:
        (texte_protege, pieces) — pieces[i] est l'original du jeton %%P{i}%%
    """
    if not texte:
        return texte, []
    pieces = []

    def _repl(m):
        pieces.append(m.group(0))
        return "##P%d##" % (len(pieces) - 1)

    texte = _PATTERN_BIBLE.sub(_repl, texte)
    texte = _PATTERN_BALISE.sub(_repl, texte)
    return texte, pieces


_JETON = re.compile(r"##P(\d+)##")


def restaurer(texte, pieces):
    """Réinjecte les originaux protégés dans un texte déjà corrigé."""
    if not pieces:
        return texte

    def _repl(m):
        i = int(m.group(1))
        return pieces[i] if i < len(pieces) else m.group(0)

    return _JETON.sub(_repl, texte)


def extraire_references(texte):
    """Utile au journaling : liste des références bibliques présentes."""
    if not texte:
        return []
    return [m.group(0) for m in _PATTERN_BIBLE.finditer(texte)]
