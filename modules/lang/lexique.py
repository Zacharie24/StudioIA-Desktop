# -*- coding: utf-8 -*-
"""
lexique.py — Détection de mots sans sens / hors vocabulaire.

L'IA locale (Ollama) hallucine parfois des mots qui n'existent pas
(« cear » au lieu de « coeur ») ou bascule sur l'anglais (« almighty »,
« holy spirit ») en plein texte français. Le correcteur orthographique
classique corrige les FAUTES CONNUES mais pas les inventions : ce module
détecte les mots qui n'appartiennent pas au vocabulaire de la langue cible.

Le lexique embarqué (assets/lexique/fr.txt) est une liste de fréquence
française (~300k mots) générée depuis `wordfreq` (top_n_list('fr', 300000)).
Il est lu en cache ; aucune dépendance réseau ni pip au runtime.

Stratégie anti-faux-positifs (détection, PAS de correction à l'aveugle) :
    - comparaison sur la forme NORMALISÉE (minuscule, sans accents) pour
      que « coeur » et « cœur » matchent le même mot du lexique ;
    - mots courts (<= 2 lettres) et mots contenant des chiffres ignorés ;
    - tokens entre guillemets/apostrophes découpés proprement ;
    - noms propres / prénoms / vocabulaire religieux : liste d'autorisation
      + règle « mot capitalisé en milieu de phrase = nom propre probable » ;
    - la détection alimente le critic et la pré-publication ; la RÉÉCRITURE
      (boucle ciblée du PrayerCritic) corrige le texte, pas une correction
      orthographique risquée.

API publique :
    charger_lexique()        -> set (formes normalisées, caché)
    mots_suspects(texte)     -> [{mot, position, raison}]
"""

import os
import re
import sys
import unicodedata

try:
    from core import paths
except ImportError:
    _rac = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, _rac)
    from core import paths

# ---------------------------------------------------------------------------
# Lexique
# ---------------------------------------------------------------------------

_CACHE = None


def _normaliser(mot):
    """Minuscule + suppression des accents (NFD). « Cœur » -> « coeur »."""
    norm = unicodedata.normalize("NFD", mot.lower())
    return "".join(c for c in norm if unicodedata.category(c) != "Mn")


def _chemins_lexique():
    """Chemins possibles du lexique (app embarquée d'abord, puis données)."""
    candidats = [
        os.path.join(str(paths.chemin_app("")), "assets", "lexique", "fr.txt"),
        os.path.join(str(paths.chemin_data("")), "lexique", "fr.txt"),
    ]
    # Repli relatif (si core.paths pointe ailleurs qu'à la racine du projet)
    candidats.append(os.path.normpath(os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "assets", "lexique", "fr.txt")))
    return candidats


def charger_lexique():
    """Charge le lexique français normalisé (mis en cache)."""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    ensemble = set()
    for chemin in _chemins_lexique():
        if os.path.exists(chemin):
            try:
                with open(chemin, "r", encoding="utf-8") as f:
                    for ligne in f:
                        m = ligne.strip()
                        if m:
                            ensemble.add(_normaliser(m))
                break
            except Exception:
                ensemble = set()
    _CACHE = ensemble
    return ensemble


# ---------------------------------------------------------------------------
# Noms propres / vocabulaire autorisé même s'il manque au lexique
# ---------------------------------------------------------------------------

_AUTORISES = {
    # Noms et figures bibliques
    "seigneur", "jesus", "christ", "dieu", "pere", "esprit", "saint", "sainte",
    "jehova", "yahweh", "adonai", "elohim", "messie", "sauveur", "redempteur",
    "ezechiel", "jeremie", "ezekiel", "isaie", "jerusalem", "golgotha", "calvaire",
    "bethleem", "nazareth", "galilee", "capharnaum", "bethanie", "sinai", "sion",
    "zion", "abraham", "jacob", "isaac", "moyse", "david", "salomon", "sanson",
    "samson", "elie", "elisee", "daniel", "jonas", "noe", "adam", "eve", "abigaïl",
    "abigail", "esther", "ruth", "marie", "joseph", "pierre", "paul", "jean",
    "jacques", "andré", "philippe", "thomas", "matthieu", "luc", "marc", "etienne",
    "corneille", "jude", "judas", "barrabas", "hercule", "lazare", "marthe",
    # Vocabulaire religieux / liturgique
    "evangile", "evangiles", "evangile", "psaume", "psaumes", "proverbes", "proverbe",
    "apocalypse", "genese", "exode", "levitique", "deuteronome", "corinthiens",
    "thessaloniciens", "ephesiens", "philippiens", "colossiens", "hebreux",
    "timothee", "tite", "philemon", "revelation", "ecclesiaste", "cantique",
    "cantiques", "hallelujah", "alleluia", "hosanna", "amen", "amen", "maranatha",
    "eglise", "eglises", "assemblée", "assembles", "apotre", "apotres", "prophete",
    "prophetes", "prophétie", "evangeliste", "evangelistes", "pasteur", "pasteurs",
    "missionnaire", "missionnaires", "chretien", "chretiens", "chretienne",
    "chretiennes", "sacrificateur", "levite", "pharisien", "pharisiens", "sadduceen",
    "golgotha", "cene", "comunion", "bapteme", "baptemes", "onction", "intercession",
    "intercesseur", "supplication", "supplications", "louange", "louanges",
    "adoration", "adorateurs", "sanctification", "sanctifie", "sanctifies",
    "justification", "justifie", "justifies", "redemption", "redemption",
    "expiation", "propitiation", "reconciliation", "reconciliation",
    "omnipotent", "omniscient", "omnipresent", "tout-puissant", "toutpuissant",
    "miséricorde", "misericorde", "misericordieux", "clemence", "grace", "graces",
    "eternel", "eternelle", "immortel", "invisible", "ineffable", "indescriptible",
    "transcendant", "souverain", "souveraine", "roi", "rois", "agneau", "agneaux",
    "lion", "trone", "trones", "gloire", "gloires", "majeste", "puissance",
    "puissances", "dominations", "thrones", "cherubins", "seraphins", "tresor",
    "tresors", "heritage", "heritages", "alliance", "alliances", "patriarche",
    "patriarches", "tribu", "tribus", "bethel", "bercea", "antioch", "antioch",
    "corinthe", "ephese", "philippes", "thessalonique", "colosses", "laodicee",
    "patmos", "europe", "asie", "canan", "egipte", "egypte", "babylone", "ninive",
    "chaldée", "chaldeens", "pharaon", "goliath", "goliath", "samuel", "joel",
    "amos", "osée", "abdias", "michée", "nahum", "habacuc", "sophonie", "aggée",
    "zacharie", "malachie", "ananie", "saphira", "gamaliel", "philippe",
    # Prénoms français courants (les prénoms des commentateurs peuvent être cités)
    "jean", "pierre", "jacques", "andre", "philippe", "thomas", "nicolas",
    "antoine", "francois", "michel", "julien", "luc", "olivier", "guillaume",
    "alexandre", "sebastien", "christophe", "mathieu", "florian", "julien",
    "remi", "remy", "damien", "quentin", "maxime", "romain", "lucas", "hugo",
    "enzo", "louis", "victor", "arthur", "gabriel", "raphael", "adrien",
    "theo", "lucas", "nathan", "matteo", "mathis", "baptiste", "valentin",
    "corentin", "thibaut", "gael", "thibault", "sylvain", "gregory", "cedric",
    "fabien", "laurent", "jerome", "patrice", "pascal", "denis", "alain",
    "bernard", "eric", "didier", "bruno", "stephane", "frederic", "herve",
    "pascal", "patrick", "christian", "marc", "renaud", "arnaud", "damien",
    "emilie", "emma", "camille", "sophie", "marie", "claire", "lea", "chloe",
    "manon", "sarah", "julie", "laura", "pauline", "mathilde", "amelie",
    "elodie", "audrey", "valerie", "nathalie", "sandrine", "caroline",
    "stephanie", "virginie", "isabelle", "catherine", "martine", "sylvie",
    "veronique", "dominique", "celine", "sandra", "laetitia", "aurelie",
    "nadia", "souad", "fatima", "amina", "khadija", "yasmine", "nessrine",
    "hakim", "karim", "samir", "youssef", "mohamed", "ismael", "ayoub",
    "bilal", "said", "rachid", "abdel", "rachid", "slimane", "idir", "arezki",
    "lydia", "esther", "rebecca", "rachel", "deborah", "mireille", "josiane",
    "micheline", "jacqueline", "francine", "danielle", "monique", "christiane",
    # Mots "décoratifs" fréquents dans les titres/vignettes
    "louer", "louons", "adorons", "rendons", "exalte", "exaltons", "glorifions",
    "magnifie", "magnifions", "proclamons", "declarons", "confessons", "chantons",
}

# Mots ANGLAIS (bascule de langue de l'IA). Le lexique top300k contient des
# emprunts (« almighty », « holy », « spirit »…), donc un mot peut être PRÉSENT
# dans le lexique et être quand même une fuite d'anglais : cette liste noire,
# limitée à des mots SANS homographe français, force leur signalement.
# Un nom propre anglais (« Hope ») serait un faux positif : rare, accepté
# au profit de la détection des vrais leaks (« Seigneur Dieu almighty »).
_MOTS_ANGLAIS = frozenset({
    # Fuites religieuses typiques du LLM
    "almighty", "holy", "spirit", "lord", "god", "father", "heaven", "heavens",
    "earth", "faith", "praise", "worship", "blessed", "blessing", "blessings",
    "glory", "glorious", "church", "angel", "angels", "prayer", "prayers",
    "savior", "salvation", "mercy", "hope", "peace", "power", "believe",
    "believer", "believers", "trust", "eternal", "everlasting", "forever",
    "mighty", "kingdom", "kingdoms", "throne", "crown", "victory", "victorious",
    "love", "loves", "light", "life", "world", "name", "sin", "sins", "soul",
    "souls", "shepherd", "lamb", "cross", "tomb", "resurrection", "repent",
    "repentance", "forgive", "forgiveness", "gentle", "humble", "good",
    "thank", "thanks", "please", "today", "tonight", "tomorrow", "morning",
    "evening", "afternoon", "welcome", "bless", "walk", "talk", "hear",
    # Mots anglais de base (bascule complète en anglais)
    "the", "and", "with", "that", "this", "these", "those", "your", "you",
    "our", "their", "them", "they", "have", "has", "had", "will", "would",
    "shall", "should", "could", "because", "about", "after", "again",
    "against", "all", "also", "always", "any", "are", "around", "away",
    "back", "before", "been", "being", "come", "coming", "down", "each",
    "even", "every", "find", "first", "for", "from", "give", "given",
    "going", "great", "him", "her", "his", "into", "just", "know", "like",
    "little", "look", "made", "make", "many", "more", "most", "much",
    "must", "need", "never", "now", "old", "one", "only", "other", "out",
    "over", "own", "people", "right", "same", "see", "she", "some",
    "something", "still", "such", "take", "than", "then", "there", "thing",
    "things", "think", "through", "under", "very", "want", "was", "well",
    "were", "what", "when", "where", "which", "while", "why", "work",
    "year", "years", "day", "good",
})

# Règle : token capitalisé en MILIEU de phrase = nom propre probable (prénom,
# ville...). Les tokens en début de phrase ne bénéficient PAS de cette règle
# (un mot halluciné en début de phrase reste signalé).

_RE_TOKEN = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+(?:'[A-Za-zÀ-ÖØ-öø-ÿ]+)*")


def _fin_de_phrase(texte, debut):
    """Vrai si `debut` commence une nouvelle phrase (ou le début du texte)."""
    if debut <= 0:
        return True
    avant = texte[max(0, debut - 3):debut].rstrip()
    if not avant:
        return True
    return avant[-1] in ".!?;…"


def mots_suspects(texte, langue="fr", seuil_longueur=3):
    """
    Liste les mots qui n'appartiennent pas au vocabulaire de la langue.

    Args:
        texte: texte à analyser
        langue: "fr" (seule langue supportée pour l'instant)
        seuil_longueur: longueur minimale d'un mot pour être signalé

    Returns:
        list[dict] : [{mot, position, raison}]
    """
    if langue != "fr" or not texte:
        return []
    lexique = charger_lexique()
    if not lexique:
        return []  # lexique absent -> on ne signale rien (aucun faux positif)
    autorises = {_normaliser(m) for m in _AUTORISES}

    suspects = []
    for m in _RE_TOKEN.finditer(texte):
        token = m.group(0)
        position = m.start()
        # Découper sur les apostrophes (l', d', j', t', c', qu')
        morceaux = token.split("'")
        for i, morceau in enumerate(morceaux):
            if not morceau:
                continue
            if i > 0:  # partie après l'apostrophe = mot plein
                if position + (len("'".join(morceaux[:i])) + 1) < len(texte):
                    position_morceau = position + len("'".join(morceaux[:i])) + 1
                else:
                    position_morceau = position
            else:
                position_morceau = position

            mot = morceau
            if len(mot) < seuil_longueur:
                continue
            if any(ch.isdigit() for ch in mot):
                continue
            norm = _normaliser(mot)

            # Bascule en ANGLAIS : signalé même si le mot traîne dans le
            # lexique français (emprunts) — vérifié AVANT la règle des noms
            # propres pour que « God » capitalisé reste signalé.
            if norm in _MOTS_ANGLAIS:
                suspects.append({
                    "mot": mot,
                    "position": position_morceau,
                    "raison": f"mot anglais (« {mot} ») dans un texte français",
                })
                continue

            if norm in lexique or norm in autorises:
                continue

            # Nom propre probable : capitalisé en milieu de phrase
            if mot[0].isupper() and not _fin_de_phrase(texte, position_morceau):
                continue

            suspects.append({
                "mot": mot,
                "position": position_morceau,
                "raison": f"mot inconnu du lexique français (« {mot} »)",
            })
    return suspects


def compter_mots_sans_sens(texte, langue="fr"):
    """Nombre de mots sans sens (pour les logs / rapports)."""
    return len(mots_suspects(texte, langue))
