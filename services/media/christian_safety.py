# -*- coding: utf-8 -*-
"""Garde-fou éditorial pour les médias de contenus chrétiens.

Les résultats Pexels ne possèdent pas une catégorie religieuse fiable. Le
contrôle se fait donc *avant* l'appel API (requêtes maîtrisées) puis sur les
métadonnées disponibles. Ce module ne prétend pas reconnaître une image : il
refuse plutôt tout résultat ambigu quand il ne peut pas être justifié par une
requête contemplative sûre.
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable


MARQUEURS_CHRETIENS = (
    "prière", "priere", "psaume", "psalm", "jésus", "jesus", "christ",
    "dieu", "seigneur", "biblique", "bible", "église", "eglise", "foi",
    "adoration", "méditation chrétienne", "meditation chretienne",
)

# Toute occurrence exclut le média ou la requête. La liste couvre les sources
# de rupture d'ambiance signalées (vaisseau, SF) et les contenus incompatibles.
TERMES_INTERDITS = (
    "space", "spaceship", "astronaut", "rocket", "alien", "ufo", "sci-fi",
    "science fiction", "cyber", "robot", "gaming", "video game", "neon city",
    "nightclub", "party", "dance club", "alcohol", "beer", "wine", "drugs",
    "weapon", "gun", "rifle", "knife", "war", "battle", "explosion", "blood",
    "horror", "zombie", "skull", "demon", "occult", "witch", "tarot",
    "bikini", "lingerie", "nude", "sexy", "sensual", "fashion model",
)

# Les prières peuvent parler de Dieu, de Jésus ou des saints sans que le
# montage doive afficher une personne sacrée, une statue ou une icône.  Ces
# termes sont donc exclus des *requêtes visuelles* et des métadonnées : le
# système cherchera plutôt une scène humaine ordinaire, une maison, une main,
# la nature ou un symbole neutre lié au passage du script.
REPRESENTATIONS_RELIGIEUSES_EXCLUES = (
    "jesus portrait", "jesus christ", "portrait of jesus", "saint", "saints",
    "virgin mary", "mary statue", "madonna", "angel", "angels", "statue",
    "religious statue", "religious icon", "iconography", "religious painting",
    "portrait religieux", "statue religieuse", "vierge marie", "ange", "anges",
)

# Requêtes volontairement sobres. Elles sont assez diversifiées pour éviter la
# répétition, mais aucun thème ne conduit vers la science-fiction ou la fête.
PALETTE_SURE = (
    "open bible warm light", "church stained glass sunlight", "cross sunrise",
    "praying hands soft light", "candle prayer warm light", "peaceful clouds sunrise",
    "gentle ocean waves", "quiet forest sunlight", "calm river nature",
    "mountain sunrise landscape", "golden sunset landscape", "starry night clouds",
    "family home warm light", "dove peaceful sky", "olive tree sunset",
)

# Préférence visuelle du projet : atmosphères recueillies, sombres et douces.
# Elles passent avant les autres solutions, mais ne remplacent pas les scènes
# demandées par le script (famille, maison, chemin, pluie, etc.).
PALETTE_SOMBRE_APAISANTE = (
    "candle in dark room warm soft light",
    "moonlight calm lake dark blue",
    "quiet forest at dusk soft mist",
    "rain on window warm home at night",
    "starry night peaceful clouds dark blue",
    "gentle ocean waves at twilight",
    "warm lamp quiet room evening",
    "dark blue mountain landscape at dawn",
)

MANIFEST_PATH = Path(__file__).parent.parent.parent / "assets" / "videos" / ".safe_media.json"

MODESTY_POLICY_VERSION = 2
TENUES_EXCLUES = (
    'bikini', 'swimsuit', 'swimwear', 'lingerie', 'underwear', 'nude',
    'naked', 'topless', 'shirtless', 'cleavage', 'low cut', 'low-cut',
    'crop top', 'crop-top', 'bralette', 'see through', 'see-through',
    'revealing', 'seductive', 'sensual', 'sexy', 'mini skirt', 'miniskirt',
    'decollete', 'décolleté', 'sous-vetements', 'sous-vêtements',
    'maillot de bain', 'transparent dress', 'ripped jeans', 'torn jeans',
)

def tenue_metadata_acceptee(texte: str) -> bool:
    import unicodedata
    texte = unicodedata.normalize('NFKD', str(texte).lower())
    texte = ''.join(c for c in texte if not unicodedata.combining(c))
    texte = re.sub(r'[-_/]+', ' ', texte)
    termes = [re.sub(r'[-_/]+', ' ', ''.join(c for c in unicodedata.normalize('NFKD', t) if not unicodedata.combining(c))) for t in TENUES_EXCLUES]
    return not _contient_terme(texte, termes)


def est_contenu_chretien(sujet: str) -> bool:
    texte = (sujet or "").lower()
    return any(marqueur in texte for marqueur in MARQUEURS_CHRETIENS)


def _contient_terme(texte: str, termes: Iterable[str]) -> bool:
    """Recherche des mots/expressions complets, jamais des sous-chaînes.

    Exemple important : ``war`` ne doit pas rejeter ``warm`` dans la requête
    parfaitement sûre ``family at home warm evening``.
    """
    return any(
        re.search(r"(?<!\w)" + re.escape(terme) + r"(?!\w)", texte)
        for terme in termes
    )


def est_requete_appropriee(requete: str) -> bool:
    texte = (requete or "").lower()
    termes_exclus = TERMES_INTERDITS + REPRESENTATIONS_RELIGIEUSES_EXCLUES
    return bool(texte.strip()) and not _contient_terme(texte, termes_exclus)


def requetes_sures_pour_sujet(sujet: str, suggestions: Iterable[str], limite: int = 10) -> list[str]:
    """Retourne des requêtes sûres, variées et cohérentes avec le sujet.

    Pour une prière, les suggestions de scènes sont conservées lorsqu'elles
    sont sûres : le filtre ne doit pas réduire chaque vidéo à des montagnes ou
    des bougies.  Les ambiances sombres et apaisantes sont prioritaires, puis
    les scènes sémantiques et enfin une palette de repli fiable.
    """
    suggestions = [str(s).strip() for s in (suggestions or []) if est_requete_appropriee(str(s))]
    if not est_contenu_chretien(sujet):
        return suggestions[:limite]

    texte = (sujet or "").lower()
    prioritaires = []
    if any(m in texte for m in ("psaume", "psalm", "bible", "parole")):
        prioritaires += ["open bible warm light", "church stained glass sunlight"]
    if any(m in texte for m in ("nuit", "dormir", "sommeil", "soir", "repos")):
        prioritaires += ["starry night clouds", "candle prayer warm light", "peaceful clouds sunrise"]
    elif any(m in texte for m in ("famille", "enfant", "enfants", "maison")):
        prioritaires += ["family home warm light", "olive tree sunset"]
    elif any(m in texte for m in ("protection", "peur", "angoisse", "guérison", "guerison")):
        prioritaires += ["cross sunrise", "calm river nature", "quiet forest sunlight"]

    # Les requêtes de scènes issues de l'analyse du script sont admises après
    # filtrage. Elles peuvent ainsi décrire une famille, une maison, une
    # route, la pluie ou une action concrète réellement racontée.
    retenues = (
        prioritaires
        + suggestions
        + list(PALETTE_SOMBRE_APAISANTE)
        + list(PALETTE_SURE)
    )
    resultat = []
    for requete in retenues:
        if requete not in resultat and est_requete_appropriee(requete):
            resultat.append(requete)
    return resultat[:limite]


def metadata_appropriees(media: dict, requete: str) -> bool:
    """Filtre défensif des rares métadonnées Pexels/Pixabay disponibles."""
    if not est_requete_appropriee(requete):
        return False
    texte = " ".join(str(v) for v in media.values() if isinstance(v, (str, int, float))).lower()
    from services.media.nocturnal import QUERIES
    if any(requete.startswith(query) for query in QUERIES):
        from services.media.people_filter import classer
        # The source's actual description must support the requested object.
        # Search keywords alone are not evidence about the returned footage.
        expected = ("bible", "scripture") if "bible" in requete else ("candle", "candles", "candlelight")
        if classer(texte) != "sans_personne" or not _contient_terme(texte, expected):
            return False
    if not tenue_metadata_acceptee(texte + ' ' + requete):
        return False
    if est_contenu_chretien(requete) or _contient_terme(requete.lower(), ('pray', 'prayer', 'praying', 'worship')):
        from services.media.people_filter import classer
        # A prayer keyword does not prove modest clothing. Prefer scenery
        # or close-ups of hands when the person cannot be visually checked.
        if classer(texte) != 'sans_personne':
            return False
    termes_exclus = TERMES_INTERDITS + REPRESENTATIONS_RELIGIEUSES_EXCLUES
    return not _contient_terme(texte, termes_exclus)


def enregistrer_media_verifie(chemin: str, requete: str, provider: str) -> None:
    """Marque un média téléchargé après application des filtres éditoriaux."""
    try:
        MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
        try:
            donnees = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            donnees = {"version": 1, "media": {}}
        cle = str(Path(chemin).resolve())
        donnees.setdefault("media", {})[cle] = {
            "query": requete, "provider": provider, "safe_for_christian": True,
            "modesty_policy_version": MODESTY_POLICY_VERSION,
            "validated_at": datetime.now().isoformat(),
        }
        temporaire = MANIFEST_PATH.with_suffix(".tmp")
        with open(temporaire, "w", encoding="utf-8") as handle:
            json.dump(donnees, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporaire, MANIFEST_PATH)
    except OSError:
        # Le média reste téléchargeable, mais ne sera pas réutilisé dans une
        # prière tant que le manifeste local ne peut pas être écrit.
        return


def media_cache_verifie(chemin: str) -> bool:
    """Les anciens fichiers inconnus ne sont pas réemployés pour une prière."""
    try:
        donnees = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        entry = donnees.get("media", {}).get(str(Path(chemin).resolve()), {})
        return bool(entry.get('safe_for_christian') and entry.get('modesty_policy_version') == MODESTY_POLICY_VERSION
                    and tenue_metadata_acceptee(entry.get('query', '')))
    except (OSError, json.JSONDecodeError):
        return False
