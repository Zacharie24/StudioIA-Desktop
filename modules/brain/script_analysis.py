# -*- coding: utf-8 -*-
"""
modules/brain/script_analysis.py — Analyse de script pour appariement visuel

Améliore l'appariement visuel (images/vidéos de fond) en comprenant le
contenu du script plutôt que de faire un mapping aléatoire ou par mots-clés
superficiels.

Trois responsabilités :
1. Extraire les entités sémantiques (personnages, lieux, émotions, thèmes,
   objets, actions) de chaque chapitre.
2. Planifier des scènes cohérentes — grouper les chapitres par ambiance
   visuelle pour éviter les sauts d'images incohérents au sein d'une même
   séquence narrative.
3. Associer chaque chapitre à une image/vidéo de fond pertinente via un
   score sémantique (pas seulement mots-clés exacts), avec persistance de la
   cohérence personnage/lieu à travers le script.

Réutilise les conventions du projet :
- Détection de langue fr/en/ht (voir content_guard.py)
- Appel LLM centralisé via modules/brain/llm.py
- Chemins via core.paths
- Aucune rupture de pipeline existant : module optionnel, import différé.

Détection déterministe (regex + heuristiques) pour les cas sans LLM, plus
enrichissement LLM optionnel pour une compréhension fine.
"""

import json
import os
import re
import sys
import wave
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

from core.profiles.content_profiles import project_content_profile


def log(msg: str) -> None:
    print(f"[SCRIPT-ANALYSIS] {msg}")


def lire_json(path) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def ecrire_json(path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)


def detecter_langue(langue: str) -> str:
    """Normalise la langue vers fr/en/ht."""
    l = (langue or "fr").lower()
    if l.startswith("ht") or l.startswith("hat"):
        return "ht"
    if l.startswith("en"):
        return "en"
    return "fr"


# ──────────────────────────────────────────────────────────────────────────────
# 1. EXTRACTION D'ENTITÉS SÉMANTIQUES (déterministe, sans LLM)
# ──────────────────────────────────────────────────────────────────────────────

# Mots-clés d'émotion par langue (signalent l'ambiance visuelle du chapitre)
EMOTIONS = {
    "fr": {
        "paix": ["paix", "paisible", "tranquille", "calme", "repos", "sérénité", "silence"],
        "joie": ["joie", "heureux", "allégresse", "réjouir", "sourire", "bonheur", "exult"],
        "tristesse": ["triste", "chagrin", "larme", "pleur", "deuil", "douleur", "souffrance"],
        "peur": ["peur", "crainte", "angoisse", "effroi", "terreur", "trembler", "effrayer"],
        "espoir": ["espoir", "espérer", "lumière", "aube", "renaître", "avenir", "promesse"],
        "amour": ["amour", "aimer", "tendresse", "affection", "cœur", "bien-aimé", "charité"],
        "colère": ["colère", "furieux", "wrath", "indignation", "fureur", "rage"],
        "gratitude": ["merci", "grâce", "reconnaissance", "remercier", "louange", "gloire"],
        "solitude": ["solitude", "seul", "isolement", "abandon", "désert", "vide", "éloigné"],
        "victoire": ["victoire", "triomphe", "vaincre", "gagner", "libération", "délivrance"],
    },
    "en": {
        "peace": ["peace", "peaceful", "calm", "tranquil", "quiet", "serenity", "stillness"],
        "joy": ["joy", "happy", "glad", "rejoice", "smile", "delight", "cheer"],
        "sadness": ["sad", "sorrow", "tear", "cry", "grief", "pain", "suffering"],
        "fear": ["fear", "afraid", "dread", "terror", "tremble", "frightened", "scared"],
        "hope": ["hope", "light", "dawn", "renew", "future", "promise", "bright"],
        "love": ["love", "beloved", "tender", "affection", "heart", "charity", "dear"],
        "anger": ["anger", "wrath", "furious", "indignation", "rage", "fury"],
        "gratitude": ["thank", "grace", "gratitude", "praise", "glory", "bless"],
        "solitude": ["lonely", "alone", "isolation", "desert", "empty", "forsaken"],
        "victory": ["victory", "triumph", "overcome", "win", "deliver", "conquer"],
    },
    "ht": {
        "lapè": ["lapè", "tranquil", "kalm", "repo", "senrenite", "silans"],
        "kontantman": ["kontan", "kontantman", "joy", "souri", "banm", "alègri"],
        "tristès": ["tristès", "chagren", "larm", "plore", "dël", "doule", "soufrans"],
        "pè": ["pè", "krent", "angois", "terè", "tremble", "efraye"],
        "espwa": ["espwa", "limyè", "lob", "renèt", "lavni", "pwomès"],
        "lanmou": ["lanmou", "renmen", "tandrès", "afeksyon", "kè", "byeneme"],
        "kolè": ["kolè", "firi", "raj", "indignasyon", "fèl"],
        "rekonèsans": ["mèsi", "gras", "rekonèsans", "lwanj", "glwa", "beni"],
        "solitid": ["solitid", "pou kont li", "izolman", "dezè", "vid", "abandon"],
        "viktwè": ["viktwè", "triyonf", "venk", "delivrans", "libe"],
    },
}

# Lieux typiques (prières / narration) par langue
LIEUX = {
    "fr": [
        "ciel", "montagne", "mer", "océan", "forêt", "désert", "jardin", "église",
        "temple", "maison", "chambre", "rue", "place", "rivière", "fleuve", "lac",
        "prairie", "champ", "sanctuaire", "autel", "croix", "tombe", "bergerie",
    ],
    "en": [
        "sky", "mountain", "sea", "ocean", "forest", "desert", "garden", "church",
        "temple", "house", "room", "street", "square", "river", "lake", "meadow",
        "field", "sanctuary", "altar", "cross", "grave", "sheepfold",
    ],
    "ht": [
        "syèl", "montay", "lanmè", "oseyan", "fòrè", "dezè", "jaden", "legliz",
        "tanp", "kay", "chanm", "lari", "plas", "rivyè", "lak", "praje",
        "jaden", "sanktyè", "lotèl", "kwa", "tom",
    ],
}

# Objets / symboles visuels récurrents
OBJETS = {
    "fr": [
        "main", "mains", "bible", "chandelle", "bougie", "lampe", "livre", "couronne",
        "épée", "bouclier", "colombe", "étoile", "soleil", "lune", "nuage", "pluie",
        "feu", "flamme", "pain", "vin", "eau", "source", "arbre", "fleur",
    ],
    "en": [
        "hand", "hands", "bible", "candle", "lamp", "book", "crown", "sword",
        "shield", "dove", "star", "sun", "moon", "cloud", "rain", "fire", "flame",
        "bread", "wine", "water", "spring", "tree", "flower",
    ],
    "ht": [
        "men", "menm", "bib", "chandèl", "bouji", "lamp", "liv", "kouwòn",
        "nepe", "tet", "pijon", "zétwal", "solèy", "lalin", "nwaj", "lapli",
        "dife", "flam", "pen", "vin", "dlo", "sous", "pye bwa", "fle",
    ],
}

# Thèmes abstraits → ambiance visuelle suggérée (pour mapping image)
THEMES_AMBIANCE = {
    "fr": {
        "prière": "recueillement",
        "louange": "lumière dorée",
        "confession": "pénombre",
        "intercession": "mains tendues",
        "protection": "bouclier/abri",
        "guérison": "lumière douce",
        "naissance": "aube",
        "mort": "crépuscule",
        "résurrection": "lever de soleil",
        "combat": "tempête/orage",
        "repos": "calme plat",
        "voyage": "chemin/route",
        "exil": "désert",
        "famille": "foyer chaleureux",
    },
    "en": {
        "prayer": "stillness",
        "praise": "golden light",
        "confession": "dim light",
        "intercession": "outstretched hands",
        "protection": "shelter",
        "healing": "soft light",
        "birth": "dawn",
        "death": "dusk",
        "resurrection": "sunrise",
        "battle": "storm",
        "rest": "calm water",
        "journey": "path/road",
        "exile": "desert",
        "family": "warm home",
    },
    "ht": {
        "priyè": "kilti",
        "lwanj": "limyè lò",
        "konfesyon": "limyè fèb",
        "entèsezyon": "men pwent",
        "pwoteksyon": "abri",
        "gerizon": "limyè dous",
        "nesans": "lob",
        "lanmò": "lakwè",
        "rekiperasyon": "solèy leve",
        "konba": "tanpèt",
        "repo": "dlo kalm",
        "vwayaj": "chemèn",
        "egzil": "dezè",
        "fanmi": "kay cho",
    },
}

# Stop words pour l'extraction de mots-clés significatifs
STOP_WORDS = {
    "fr": {"dans", "pour", "avec", "sans", "sous", "sur", "plus", "mais", "très",
           "bien", "comme", "dont", "quel", "quelle", "cette", "ces", "ceux",
           "celles", "chacun", "chaque", "chaques", "qui", "que", "quand", "où",
           "comment", "pourquoi", "est", "sont", "était", "être", "avoir", "et",
           "ou", "le", "la", "les", "un", "une", "des", "du", "de", "au", "aux",
           "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses", "notre",
           "nos", "votre", "vos", "leur", "leurs", "je", "tu", "il", "elle",
           "nous", "vous", "ils", "elles", "se", "ne", "pas", "te", "me", "lui"},
    "en": {"the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "from",
           "for", "with", "without", "by", "of", "is", "are", "was", "were",
           "be", "been", "being", "have", "has", "had", "who", "whom", "which",
           "what", "when", "where", "why", "how", "this", "that", "these",
           "those", "my", "your", "his", "her", "its", "our", "their", "i",
           "you", "he", "she", "it", "we", "they", "me", "him", "us", "them",
           "not", "no", "do", "does", "did", "will", "would", "can", "could"},
    "ht": {"nan", "pou", "ak", "san", "sou", "sib", "plis", "men", "trè", "byen",
           "tankou", "ki", "ke", "kijan", "kilè", "kote", "poukisa", "se", "yo",
           "te", "ap", "gen", "ak", "oswa", "e", "ou", "le", "la", "y", "yon",
           "pa", "an", "damou", "mwen", "ou", "li", "li", "nou", "nou", "yo",
           "yo", "m", "w", "l", "pa", "pa"},
}


def _tokenize(texte: str, langue: str) -> List[str]:
    """Extrait les mots significatifs (>3 lettres, sans stop words)."""
    mots = re.findall(r"[a-zàâäéèêëïîôöùûüç']{3,}", texte.lower())
    stop = STOP_WORDS.get(langue, STOP_WORDS["fr"])
    return [m for m in mots if m not in stop]


def extraire_entites(texte: str, langue: str = "fr") -> Dict[str, Any]:
    """
    Extraction déterministe d'entités sémantiques depuis un chapitre.

    Returns:
        dict: {
            "emotions": [str],          # émotions dominantes
            "lieux": [str],             # lieux mentionnés
            "objets": [str],            # objets/symboles mentionnés
            "themes": [str],            # thèmes abstraits
            "mots_cles": [str],         # mots significatifs (fréquence)
            "ambiance": str,            # ambiance visuelle suggérée
            "intensite": float,         # 0-1 (densité émotionnelle)
        }
    """
    lang = detecter_langue(langue)
    texte_lower = texte.lower()

    # --- Émotions ---
    emotions_trouvees = []
    score_emotion = Counter()
    for emotion, mots in EMOTIONS.get(lang, {}).items():
        for mot in mots:
            n = len(re.findall(r"\b" + re.escape(mot), texte_lower))
            if n > 0:
                score_emotion[emotion] += n
                if emotion not in emotions_trouvees:
                    emotions_trouvees.append(emotion)
    emotions_trouvees = [e for e, _ in score_emotion.most_common(3)]

    # --- Lieux ---
    lieux_trouves = []
    for lieu in LIEUX.get(lang, []):
        if re.search(r"\b" + re.escape(lieu), texte_lower):
            lieux_trouves.append(lieu)

    # --- Objets ---
    objets_trouves = []
    for objet in OBJETS.get(lang, []):
        if re.search(r"\b" + re.escape(objet), texte_lower):
            objets_trouves.append(objet)

    # --- Personnages / actions (prioritaires pour Storytelling) ---
    # Les termes sont extraits du texte : aucune action ou personne n'est
    # inventée pour décorer la vidéo.
    personnages = []
    personnages_par_langue = {
        "fr": ("garçon", "fille", "enfant", "homme", "femme", "mère", "père", "ami", "vieil homme"),
        "en": ("boy", "girl", "child", "man", "woman", "mother", "father", "friend", "old man"),
        "ht": ("ti gason", "ti fi", "timoun", "gason", "fanm", "manman", "papa", "zanmi"),
    }
    for personnage in personnages_par_langue.get(lang, ()):
        if re.search(r"\b" + re.escape(personnage), texte_lower):
            personnages.append(personnage)
    for name in re.findall(r"\b[A-ZÀ-ÖØ-Ý][a-zà-öø-ÿ]{2,}(?:\s+[A-ZÀ-ÖØ-Ý][a-zà-öø-ÿ]{2,}){0,2}\b", texte):
        if name not in _NAME_EXCLUSIONS and name not in personnages:
            personnages.append(name)

    actions = []
    actions_par_langue = {
        "fr": ("courir", "court", "marcher", "marche", "pleurer", "pleure", "regarder", "regarde", "ouvrir", "ouvre", "tenir", "porte"),
        "en": ("running", "runs", "walking", "walks", "crying", "cries", "looking", "looks", "opens", "holding", "holds"),
        "ht": ("kouri", "mache", "kriye", "gade", "louvri", "kenbe"),
    }
    for action in actions_par_langue.get(lang, ()):
        if re.search(r"\b" + re.escape(action), texte_lower):
            actions.append(action)

    # --- Thèmes abstraits ---
    themes_trouves = []
    for theme in THEMES_AMBIANCE.get(lang, {}).keys():
        if re.search(r"\b" + re.escape(theme), texte_lower):
            themes_trouves.append(theme)

    # --- Mots-clés par fréquence ---
    tokens = _tokenize(texte, lang)
    freq = Counter(tokens)
    mots_cles = [w for w, _ in freq.most_common(12)]

    # --- Ambiance visuelle suggérée ---
    ambiance = ""
    if themes_trouves:
        ambiance = THEMES_AMBIANCE.get(lang, {}).get(themes_trouves[0], "")
    elif emotions_trouvees:
        # Map émotion → ambiance (FR comme pivot)
        map_emo_ambiance = {
            "paix": "calme lumineux", "peace": "calm light", "lapè": "limyè kalm",
            "joie": "lumière chaleureuse", "joy": "warm light", "kontantman": "limyè cho",
            "tristesse": "pénombre bleutée", "sadness": "blue dim", "tristès": "limyè ble",
            "peur": "obscurité", "fear": "darkness", "pè": "fè nwa",
            "espoir": "aube dorée", "hope": "golden dawn", "espwa": "lob lò",
            "amour": "cœur lumineux", "love": "glowing heart", "lanmou": "kè limyè",
            "colère": "orage", "anger": "storm", "kolè": "tanpèt",
            "gratitude": "lumière rayonnante", "gratitude": "radiant light", "rekonèsans": "limyè klere",
            "solitude": "vide immense", "solitude": "vast empty", "solitid": "vid vas",
            "victoire": "éclat de soleil", "victory": "sunburst", "viktwè": "solèy klere",
        }
        ambiance = map_emo_ambiance.get(emotions_trouvees[0], "")

    # --- Intensité émotionnelle (0-1) ---
    total_mots = max(1, len(tokens))
    densite = sum(score_emotion.values()) / total_mots
    intensite = min(1.0, densite * 3.0)  # normalisation heuristique

    return {
        "personnages": personnages[:4],
        "actions": actions[:3],
        "emotions": emotions_trouvees,
        "lieux": lieux_trouves,
        "objets": objets_trouves,
        "themes": themes_trouves,
        "mots_cles": mots_cles,
        "ambiance": ambiance,
        "intensite": round(intensite, 3),
    }


# ──────────────────────────────────────────────────────────────────────────────
# 2. PLANIFICATION DE SCÈNES COHÉRENTES
# ──────────────────────────────────────────────────────────────────────────────

def planifier_scenes(chapitres_data: List[Dict[str, Any]], project_path: str,
                     langue: str = "fr") -> List[Dict[str, Any]]:
    """
    Analyse tous les chapitres et produit un plan de scènes cohérent :
    groupe les chapitres par ambiance visuelle similaire pour éviter les
    sauts d'images incohérents, et maintient la cohérence personnage/lieu.

    Args:
        chapitres_data: liste de {"id", "titre", "script_file", ...}
        project_path: dossier du projet (pour lire chapters/*.txt)
        langue: langue du projet

    Returns:
        Liste de dicts: {
            "ch_id": str,
            "ambiance": str,
            "emotions": [str],
            "lieux": [str],
            "objets": [str],
            "themes": [str],
            "mots_cles": [str],
            "intensite": float,
            "scene_groupe": int,   # chapitres du même groupe partagent l'ambiance
        }
    """
    lang = detecter_langue(langue)
    analyses = []

    for ch in chapitres_data:
        ch_id = ch.get("id", "")
        script_file = ch.get("script_file", "")
        texte = ""
        if script_file:
            chemin = Path(project_path) / script_file
            if chemin.exists():
                try:
                    texte = chemin.read_text(encoding="utf-8")
                except Exception:
                    texte = ""
        if not texte:
            # Fallback : titre seul
            texte = ch.get("titre", "")

        entites = extraire_entites(texte, lang)
        analyses.append({
            "ch_id": ch_id,
            "ambiance": entites["ambiance"],
            "emotions": entites["emotions"],
            "lieux": entites["lieux"],
            "objets": entites["objets"],
            "themes": entites["themes"],
            "mots_cles": entites["mots_cles"],
            "intensite": entites["intensite"],
            "scene_groupe": 0,
        })

    # Groupement par ambiance : les chapitres contigus avec même ambiance
    # (ou ambiance vide) sont regroupés pour cohérence visuelle
    groupe_actuel = 0
    dernier_ambiance = None
    for i, a in enumerate(analyses):
        if a["ambiance"] and a["ambiance"] != dernier_ambiance:
            # Nouvelle ambiance → nouveau groupe (sauf si proche émotionnellement)
            if i > 0 and _ambiance_compatible(analyses[i-1], a):
                pass  # garder le groupe précédent (transition douce)
            else:
                groupe_actuel += 1
        a["scene_groupe"] = groupe_actuel
        dernier_ambiance = a["ambiance"]

    return analyses


def _ambiance_compatible(a1: Dict[str, Any], a2: Dict[str, Any]) -> bool:
    """Deux analyses sont compatibles si elles partagent émotion/lieu/thème."""
    if set(a1["emotions"]) & set(a2["emotions"]):
        return True
    if set(a1["lieux"]) & set(a2["lieux"]):
        return True
    if set(a1["themes"]) & set(a2["themes"]):
        return True
    # Même groupe de mots-clés (similarité sémantique grossière)
    if set(a1["mots_cles"][:5]) & set(a2["mots_cles"][:5]):
        return True
    return False


# ──────────────────────────────────────────────────────────────────────────────
# 2B. DÉCOUPAGE FIN EN BEATS POUR STORYBOARD (additif)
# ──────────────────────────────────────────────────────────────────────────────

_QUERY_TRANSLATIONS = {
    "maison": "house", "chambre": "room", "rue": "street", "forêt": "forest",
    "montagne": "mountain", "mer": "ocean", "océan": "ocean", "rivière": "river",
    "pluie": "rain", "nuit": "night", "ciel": "sky", "main": "hand", "mains": "hands",
    "bougie": "candle", "chandelle": "candle", "livre": "book", "bible": "open bible",
    "peur": "fear", "espoir": "hope", "paix": "peaceful", "joie": "joy",
    "tristesse": "sadness", "solitude": "loneliness", "amour": "love",
    "garçon": "boy", "fille": "girl", "enfant": "child", "homme": "man", "femme": "woman",
    "courir": "running", "court": "running", "marcher": "walking", "marche": "walking",
    "pleurer": "crying", "pleure": "crying", "regarder": "looking", "regarde": "looking",
}

_NAME_EXCLUSIONS = {
    "Seigneur", "Dieu", "Jésus", "Christ", "Père", "Amen", "Psaume",
    "Lorsque", "Quand", "Mais", "Puis", "Alors", "Enfin", "Cette", "Dans",
    "Voici", "Chaque", "Nous", "Vous", "Elle", "Elles", "Ils", "Son", "Sa",
    "The", "This", "That", "Then", "When", "While", "And", "But", "With",
}


def _wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as audio:
            return audio.getnframes() / max(1, audio.getframerate())
    except (OSError, wave.Error):
        return 0.0


def _split_semantic_beats(text: str, max_words: int = 42) -> List[str]:
    """Regroupe les phrases en unités visuelles stables de taille raisonnable."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text or "") if s.strip()]
    if not sentences and text.strip():
        sentences = [text.strip()]
    beats, current, count = [], [], 0
    for sentence in sentences:
        words = len(_tokenize(sentence, "fr")) or len(sentence.split())
        if current and count + words > max_words:
            beats.append(" ".join(current).strip())
            current, count = [], 0
        current.append(sentence)
        count += words
    if current:
        beats.append(" ".join(current).strip())
    return beats


def _visual_query(entities: Dict[str, Any], text: str, language: str) -> str:
    """Produit une requête visuelle anglaise courte, jamais le paragraphe brut."""
    candidates = (
        # Un storytelling doit d'abord montrer qui agit et ce qui se passe,
        # pas seulement un décor abstrait.
        list(entities.get("personnages", []))
        + list(entities.get("actions", []))
        + list(entities.get("lieux", []))
        + list(entities.get("objets", []))
        + list(entities.get("emotions", []))
        + list(entities.get("mots_cles", [])[:3])
    )
    query = []
    for value in candidates:
        normalized = str(value).lower().strip()
        translated = _QUERY_TRANSLATIONS.get(normalized, normalized if language == "en" else "")
        if translated and translated not in query:
            query.append(translated)
    return " ".join(query[:5]) or "cinematic natural scene"


def _character_bible(texts: List[str], profile_id: str) -> List[Dict[str, Any]]:
    """Index minimal et déterministe des noms à conserver entre les scènes."""
    if profile_id not in {"storytelling", "documentary"}:
        return []
    counts = Counter()
    for text in texts:
        for name in re.findall(r"\b[A-ZÀ-ÖØ-Ý][a-zà-öø-ÿ]{2,}(?:\s+[A-ZÀ-ÖØ-Ý][a-zà-öø-ÿ]{2,}){0,2}\b", text):
            if name not in _NAME_EXCLUSIONS:
                counts[name] += 1
    return [
        {
            "id": f"character_{index:02d}",
            "name": name,
            "mentions": count,
            "visual_anchor": name,
            "locked_traits": [],
        }
        for index, (name, count) in enumerate(counts.most_common(12), 1)
    ]


def planifier_beats(chapitres_data: List[Dict[str, Any]], project_path: str,
                    langue: str = "fr", profile_id: str = "default") -> Dict[str, Any]:
    """Crée un storyboard temporel sans modifier le rendu historique.

    Les durées utilisent les WAV réels lorsqu'ils existent. Sinon, une
    estimation de narration sert uniquement au storyboard. Le renderer peut
    donc adopter ces beats progressivement sans compromettre les anciens jobs.
    """
    base = Path(project_path)
    language = detecter_langue(langue)
    beats: List[Dict[str, Any]] = []
    all_texts: List[str] = []
    timeline_cursor = 0.0

    for chapter in chapitres_data:
        ch_id = str(chapter.get("id") or f"ch{len(beats)+1:02d}")
        script_path = base / str(chapter.get("script_file") or f"chapters/{ch_id}.txt")
        try:
            chapter_text = script_path.read_text(encoding="utf-8").strip()
        except OSError:
            chapter_text = str(chapter.get("texte") or chapter.get("titre") or "").strip()
        if not chapter_text:
            continue
        all_texts.append(chapter_text)
        parts = _split_semantic_beats(chapter_text)
        audio_path = base / str(chapter.get("audio_file") or f"audio/{ch_id}.wav")
        chapter_duration = _wav_duration(audio_path)
        word_counts = [max(1, len(part.split())) for part in parts]
        total_words = max(1, sum(word_counts))
        if chapter_duration <= 0:
            chapter_duration = max(4.0 * len(parts), total_words / 130.0 * 60.0)

        chapter_start = timeline_cursor
        for index, (part, words) in enumerate(zip(parts, word_counts), 1):
            duration = chapter_duration * words / total_words
            # Le dernier beat absorbe les arrondis pour rester aligné sur le WAV.
            if index == len(parts):
                duration = chapter_start + chapter_duration - timeline_cursor
            entities = extraire_entites(part, language)
            beats.append({
                "id": f"{ch_id}_b{index:02d}",
                "chapter_id": ch_id,
                "order": len(beats) + 1,
                "text": part,
                "start": round(timeline_cursor, 3),
                "end": round(timeline_cursor + duration, 3),
                "duration": round(duration, 3),
                "preferred_visual_duration": round(min(15.0, max(5.0, duration)), 3),
                "entities": entities,
                "visual_query": _visual_query(entities, part, language),
                "media": None,
                "locked": False,
            })
            timeline_cursor += duration

    return {
        "version": 1,
        "profile_id": profile_id,
        "duration": round(timeline_cursor, 3),
        "beats": beats,
        "character_bible": _character_bible(all_texts, profile_id),
    }


# ──────────────────────────────────────────────────────────────────────────────
# 3. APPARIEMENT VISUEL SÉMANTIQUE
# ──────────────────────────────────────────────────────────────────────────────

def score_appariement(analyse: Dict[str, Any], media: Dict[str, Any]) -> float:
    """
    Calcule un score d'appariement (0-1) entre une analyse de chapitre et
    un média (image/vidéo de fond) disponible.

    Le média peut avoir un champ "theme", "mots_cles", "ambiance", "nom".

    Score = somme pondérée des correspondances :
    - ambiance identique : +0.4
    - lieu partagé : +0.2
    - émotion partagée : +0.2
    - thème partagé : +0.1
    - mots-clés partagés : +0.1 * (nb communs / nb totaux)
    """
    if not media:
        return 0.0

    score = 0.0
    media_theme = (media.get("theme") or media.get("nom") or "").lower()
    media_mots = set(re.findall(r"[a-zàâäéèêëïîôöùûüç']{3,}", media_theme))

    # Ambiance (champ libre du média si présent, sinon thème brut)
    media_ambiance = (media.get("ambiance") or "").lower()
    if analyse["ambiance"] and media_ambiance and analyse["ambiance"] in media_ambiance:
        score += 0.4
    elif analyse["ambiance"] and analyse["ambiance"] in media_theme:
        score += 0.3

    # Lieux
    for lieu in analyse["lieux"]:
        if lieu in media_theme:
            score += 0.2
            break

    # Émotions
    for emo in analyse["emotions"]:
        if emo in media_theme:
            score += 0.2
            break

    # Thèmes
    for theme in analyse["themes"]:
        if theme in media_theme:
            score += 0.1
            break

    # Mots-clés (intersection avec le thème du média)
    if analyse["mots_cles"]:
        communs = sum(1 for mc in analyse["mots_cles"] if mc in media_mots)
        score += 0.1 * min(1.0, communs / max(1, len(analyse["mots_cles"])))

    return min(1.0, score)


def associer_medias(analyses: List[Dict[str, Any]],
                    medias: List[Dict[str, Any]],
                    max_par_chapitre: int = 1) -> Dict[str, List[Dict[str, Any]]]:
    """
    Associé chaque chapitre au/aux média(s) le(s) plus pertinent(s).

    Args:
        analyses: sortie de planifier_scenes()
        medias: liste de {"chemin" ou "fichier", "theme", "nom", ...}
        max_par_chapitre: nombre max de médias à assigner par chapitre

    Returns:
        dict: {ch_id: [media_dict, ...]} (triés par score décroissant)
    """
    if not medias:
        return {}

    resultat = {}
    medias_utilises = set()  # évite de réutiliser le même média N fois

    # Trier les analyses par intensité décroissante (les plus denses en
    # émotion d'abord → meilleurs médias)
    analyses_triees = sorted(analyses, key=lambda a: a["intensite"], reverse=True)

    for a in analyses_triees:
        scores = []
        for idx, media in enumerate(medias):
            if idx in medias_utilises:
                continue
            s = score_appariement(a, media)
            # Bonus si le média n'est pas encore utilisé
            scores.append((s, idx, media))

        scores.sort(key=lambda x: x[0], reverse=True)

        assignes = []
        for s, idx, media in scores[:max_par_chapitre]:
            if s <= 0.0:
                break
            assignes.append({**media, "_score": round(s, 3)})
            medias_utilises.add(idx)

        if assignes:
            resultat[a["ch_id"]] = assignes

    return resultat


# ──────────────────────────────────────────────────────────────────────────────
# 4. PIPELINE COMPLET D'ANALYSE
# ──────────────────────────────────────────────────────────────────────────────

def analyser_projet(project_path: str, langue: str = "fr",
                    medias: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Analyse complète d'un projet : entités + scènes + appariement médias.

    Args:
        project_path: dossier du projet
        langue: langue du projet
        medias: liste optionnelle de médias disponibles (images/vidéos)
                Chaque média = {"chemin"/"fichier", "theme", "nom", ...}

    Returns:
        dict: {
            "project_id": str,
            "langue": str,
            "scenes": [analyse_par_chapitre],
            "mapping_medias": {ch_id: [media]},
            "resume": {...}
        }
    """
    p = Path(project_path)
    project_json = p / "project.json"
    if not project_json.exists():
        raise ValueError(f"project.json introuvable dans {project_path}")

    data = lire_json(project_json)
    chapitres = data.get("chapitres", [])
    if not chapitres:
        raise ValueError(f"Aucun chapitre dans {project_path}")

    # 1. Planifier les scènes (entités + groupes cohérents)
    scenes = planifier_scenes(chapitres, str(p), langue)
    profile_id = project_content_profile(data)
    storyboard = planifier_beats(chapitres, str(p), langue, profile_id=profile_id)

    # 2. Associer les médias si fournis
    mapping = {}
    if medias:
        mapping = associer_medias(scenes, medias)

    # 3. Résumé
    nb_groupes = len(set(s["scene_groupe"] for s in scenes))
    emotions_toutes = []
    for s in scenes:
        emotions_toutes.extend(s["emotions"])
    emotions_freq = Counter(emotions_toutes)

    resume = {
        "nb_chapitres": len(scenes),
        "nb_beats": len(storyboard["beats"]),
        "nb_groupes_scenes": nb_groupes,
        "emotions_dominantes": [e for e, _ in emotions_freq.most_common(5)],
        "nb_chapitres_avec_media": len(mapping),
        "intensite_moyenne": round(sum(s["intensite"] for s in scenes) / max(1, len(scenes)), 3),
    }

    resultat = {
        "project_id": data.get("id", p.name),
        "langue": langue,
        "scenes": scenes,
        "storyboard": storyboard,
        "mapping_medias": mapping,
        "resume": resume,
    }

    # Sauvegarder l'export pour revue/debug
    try:
        review_dir = p / "review"
        review_dir.mkdir(exist_ok=True)
        ecrire_json(review_dir / "script_analysis.json", resultat)
        ecrire_json(review_dir / "storyboard.json", storyboard)
    except Exception as e:
        log(f"Export analyse échoué: {e}")

    log(f"Analyse projet: {len(scenes)} chapitres, {len(storyboard['beats'])} beats, {nb_groupes} groupes de scènes, "
        f"{len(mapping)} chapitres appariés à un média")

    return resultat


# ──────────────────────────────────────────────────────────────────────────────
# 5. ENRICHISSEMENT LLM (optionnel, qualité supérieure)
# ──────────────────────────────────────────────────────────────────────────────

def enrichir_analyse_llm(texte: str, langue: str = "fr") -> Optional[Dict[str, Any]]:
    """
    Enrichissement LLM optionnel : demande à l'IA d'extraire personnages,
    lieux, émotions, thème visuel et ambiance d'un chapitre.

    Retourne None si LLM indisponible (fallback déterministe utilisé à la place).
    """
    lang = detecter_langue(langue)

    if lang == "fr":
        prompt = f"""Analyse ce chapitre de vidéo et extrais les éléments visuels.

TEXTE :
{texte[:2000]}

Réponds UNIQUEMENT en JSON :
{{
    "personnages": ["qui est évoqué/adressé"],
    "lieux": ["lieux physiques mentionnés"],
    "emotions": ["émotions dominantes"],
    "theme_visuel": "un concept visuel court (ex: 'aube paisible', 'tempête intérieure')",
    "ambiance": "mot-clé d'ambiance (ex: 'lumineux', 'sombre', 'chaleureux')",
    "objets": ["objets/symboles présents"]
}}"""
    elif lang == "ht":
        prompt = f"""Analize chapit sa a epi ekstrè eleman vizyèl yo.

TEKST :
{texte[:2000]}

Reponn SEULEMAN an JSON :
{{
    "personnages": ["ki moun yo pale de li / adrese a"],
    "lieux": ["kote fizik mansyone"],
    "emotions": ["emosyon dominan yo"],
    "theme_visuel": "yon konsèp vizyèl kout (eg: 'lob lapè', 'tanpèt andedan')",
    "ambiance": "mo-kle ambyans (eg: 'limyè', 'nwa', 'cho')",
    "objets": ["objè/simbo prezan yo"]
}}"""
    else:
        prompt = f"""Analyze this video chapter and extract visual elements.

TEXT :
{texte[:2000]}

Respond ONLY in JSON :
{{
    "personnages": ["who is mentioned/addressed"],
    "lieux": ["physical places mentioned"],
    "emotions": ["dominant emotions"],
    "theme_visuel": "a short visual concept (ex: 'peaceful dawn', 'inner storm')",
    "ambiance": "ambiance keyword (ex: 'bright', 'dark', 'warm')",
    "objets": ["objects/symbols present"]
}}"""

    try:
        try:
            from llm import appeler_llm
        except ImportError:
            sys.path.insert(0, str(paths.MODULES_DIR))
            from llm import appeler_llm
        reponse = appeler_llm(prompt, modele="mistral", temperature=0.3, max_tokens=400).strip()
        debut = reponse.find("{")
        fin = reponse.rfind("}") + 1
        if debut >= 0 and fin > debut:
            return json.loads(reponse[debut:fin])
    except Exception as e:
        log(f"Enrichissement LLM ignoré (fallback déterministe): {e}")
    return None


# ──────────────────────────────────────────────────────────────────────────────
# 6. HOOK D'INTÉGRATION PIPELINE
# ──────────────────────────────────────────────────────────────────────────────

def analyser_et_mapper(project_path: str, langue: str = "fr",
                       images_data: Optional[Dict[str, Any]] = None,
                       videos_data: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Point d'entrée unique pour le pipeline :
    - analyse le script
    - mappe images + vidéos disponibles vers les chapitres

    Args:
        project_path: dossier projet
        langue: langue
        images_data: {"backgrounds": [...], "overlays": [...]} (format library_manager)
        videos_data: liste de vidéos (format MediaLibrary)

    Returns:
        dict: résultat analyser_projet + mapping combiné images/vidéos
    """
    # Construire la liste unifiée de médias
    medias = []
    if images_data:
        for bg in images_data.get("backgrounds", []):
            medias.append({
                "chemin": bg.get("fichier", ""),
                "theme": bg.get("mot_cle", ""),
                "nom": bg.get("nom", ""),
                "type": "image",
            })
    if videos_data:
        for v in videos_data:
            medias.append({
                "chemin": v.get("chemin", v.get("fichier", "")),
                "theme": v.get("theme", v.get("nom", "")),
                "nom": v.get("nom", ""),
                "type": "video",
            })

    resultat = analyser_projet(project_path, langue, medias if medias else None)

    # Sauvegarder le storyboard dans tous les cas et le mapping lorsqu'il existe.
    try:
        pjson = Path(project_path) / "project.json"
        data = lire_json(pjson)
        if medias:
            # Format : {ch_id: {"chemin": ..., "type": ..., "score": ...}}
            mapping_clean = {}
            for ch_id, medias_assignes in resultat["mapping_medias"].items():
                if medias_assignes:
                    m = medias_assignes[0]  # le meilleur
                    mapping_clean[ch_id] = {
                        "chemin": m.get("chemin", m.get("fichier", "")),
                        "type": m.get("type", "image"),
                        "score": m.get("_score", 0.0),
                    }
            data["visual_mapping"] = mapping_clean
            log(f"Mapping visuel sauvegardé: {len(mapping_clean)} chapitres")
        data["storyboard_file"] = "review/storyboard.json"
        data["storyboard_version"] = resultat.get("storyboard", {}).get("version", 1)
        ecrire_json(pjson, data)
    except Exception as e:
        log(f"Sauvegarde analyse/mapping échouée: {e}")

    return resultat


if __name__ == "__main__":
    if len(sys.argv) > 1:
        projet = sys.argv[1]
        lang = sys.argv[2] if len(sys.argv) > 2 else "fr"
        print(f"=== Analyse script: {projet} (langue={lang}) ===")
        res = analyser_projet(projet, lang)
        print(f"Chapitres analysés: {len(res['scenes'])}")
        print(f"Groupes de scènes: {res['resume']['nb_groupes_scenes']}")
        print(f"Émotions dominantes: {res['resume']['emotions_dominantes']}")
        print(f"Intensité moyenne: {res['resume']['intensite_moyenne']}")
        for s in res["scenes"][:3]:
            print(f"  {s['ch_id']}: ambiance='{s['ambiance']}' "
                  f"émotions={s['emotions']} groupe={s['scene_groupe']}")
    else:
        print("Usage: python script_analysis.py <chemin_projet> [langue]")
