# -*- coding: utf-8 -*-
"""
downloader.py — Téléchargement de vidéos libres de droits

Sources :
- Pexels Video API (clé API existante)
- Pixabay Video API (fallback gratuit)

Fonctionnalités :
- Téléchargement par mot-clé avec cache
- Sélection aléatoire parmi les résultats
- Fallback automatique entre sources
- Limitation de bande passante (fichier max 50 Mo)
"""

import json
import os
import sys
import requests
import random
import time
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, Dict, Tuple
from services.media.christian_safety import (
    est_requete_appropriee, metadata_appropriees, enregistrer_media_verifie, media_cache_verifie,
)
from services.media.ingest import normaliser_video, video_valide
from services.media import local_cache
from services.media.licensing import provenance
from types import SimpleNamespace

# Chemins
MODULES_DIR = Path(__file__).parent.parent.parent / "modules"
sys.path.insert(0, str(MODULES_DIR))

try:
    from api_keys import get_pexels_key, get_pixabay_key
except ImportError:
    def get_pexels_key(): return ""
    def get_pixabay_key(): return ""

# Dossier de destination des vidéos
VIDEOS_DIR = Path(__file__).parent.parent.parent / "assets" / "videos"

# Taille maximale par vidéo (50 Mo)
MAX_FILE_SIZE = 50 * 1024 * 1024

# Timeout
TIMEOUT = 30

# Nombre max de vidéos par thème
MAX_VIDEOS_PER_THEME = 20

# Retry configuration
MAX_RETRIES_PER_PROVIDER = 3
FAILURE_COOLDOWN_MINUTES = 30  # Cooldown après échec d'un provider
INITIAL_BACKOFF = 2  # Secondes
MAX_BACKOFF = 60  # Secondes

# Provider cooldown tracking
_provider_cooldown: Dict[str, datetime] = {}
_provider_failure_count: Dict[str, int] = {}


def log(msg):
    print(f"[MEDIA_DOWNLOADER] {msg}")


def _is_provider_available(provider: str) -> bool:
    """Vérifie si un provider est disponible (pas en cooldown)."""
    if provider not in _provider_cooldown:
        return True
    if datetime.now() >= _provider_cooldown[provider]:
        # Cooldown expiré, nettoyer
        _provider_cooldown.pop(provider, None)
        _provider_failure_count.pop(provider, None)
        return True
    return False


def _mark_provider_failure(provider: str):
    """Marque un échec pour un provider et applique cooldown si nécessaire."""
    _provider_failure_count[provider] = _provider_failure_count.get(provider, 0) + 1
    if _provider_failure_count[provider] >= MAX_RETRIES_PER_PROVIDER:
        cooldown_until = datetime.now() + timedelta(minutes=FAILURE_COOLDOWN_MINUTES)
        _provider_cooldown[provider] = cooldown_until
        log(f"Provider {provider} en cooldown jusqu'à {cooldown_until.strftime('%H:%M:%S')} ({_provider_failure_count[provider]} échecs)")


def _mark_provider_success(provider: str):
    """Remet à zéro le compteur d'échecs pour un provider."""
    if provider in _provider_failure_count:
        _provider_failure_count[provider] = 0
    # Aussi nettoyer le cooldown si présent
    if provider in _provider_cooldown:
        _provider_cooldown.pop(provider, None)
    log(f"Provider {provider} réinitialisé (succès)")


def _is_retryable_error(exception: Exception) -> bool:
    """
    Détermine si une erreur est retryable.
    - DNS/Timeout/ConnectionError = retryable
    - HTTP 4xx = fatal (sauf 429 rate limit)
    - HTTP 5xx = retryable
    """
    if isinstance(exception, requests.exceptions.Timeout):
        return True
    if isinstance(exception, requests.exceptions.ConnectionError):
        return True
    if isinstance(exception, requests.exceptions.HTTPError):
        response = exception.response
        if response is not None:
            status = response.status_code
            if status == 429:  # Rate limit
                return True
            if 400 <= status < 500:
                return False  # Erreur client = fatal
            if 500 <= status < 600:
                return True   # Erreur serveur = retryable
    return False


def _calculate_backoff(attempt: int) -> float:
    """Calcule le backoff exponentiel avec jitter."""
    backoff = min(INITIAL_BACKOFF * (2 ** attempt), MAX_BACKOFF)
    # Ajouter du jitter (±25%)
    import random
    jitter = backoff * 0.25 * (random.random() * 2 - 1)
    return max(0.5, backoff + jitter)


def s_assurer_dossier(theme):
    """Crée le dossier pour un thème si nécessaire"""
    dossier = VIDEOS_DIR / theme
    dossier.mkdir(parents=True, exist_ok=True)
    return dossier


def compter_videos_presentes(theme, exiger_validation=False):
    """Retourne le nombre de vidéos déjà téléchargées pour un thème"""
    dossier = VIDEOS_DIR / theme
    if not dossier.exists():
        return 0
    videos = list(dossier.glob("*.mp4"))
    if exiger_validation:
        videos = [video for video in videos if media_cache_verifie(str(video))]
    return len(videos)


def telecharger_fichier(url, dest_path):
    """
    Télécharge un fichier avec vérification de taille
    Retourne True si réussi, False sinon
    """
    temporaire = None
    try:
        r = requests.get(url, stream=True, timeout=TIMEOUT)
        r.raise_for_status()

        # Vérifier la taille avant de télécharger
        content_length = int(r.headers.get("content-length", 0))
        if content_length > MAX_FILE_SIZE:
            log(f"Fichier trop volumineux ({content_length//1024//1024} Mo) : {url}")
            return False

        # Télécharger d'abord dans un .part : un timeout ou une coupure ne
        # peut jamais laisser un MP4 tronqué dans la bibliothèque locale.
        dest_path = Path(dest_path)
        temporaire = dest_path.with_suffix(dest_path.suffix + ".part")
        if temporaire.exists():
            temporaire.unlink()
        taille_telechargee = 0
        with open(temporaire, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
                    taille_telechargee += len(chunk)
                    if taille_telechargee > MAX_FILE_SIZE:
                        log(f"Téléchargement dépassé la limite, annulé")
                        temporaire.unlink(missing_ok=True)
                        return False
        os.replace(temporaire, dest_path)
        return True
    except requests.exceptions.RequestException as e:
        log(f"Erreur téléchargement : {e}")
        return False
    except Exception as e:
        log(f"Erreur inattendue : {e}")
        return False
    finally:
        if temporaire:
            try:
                temporaire.unlink(missing_ok=True)
            except OSError:
                pass


def _telecharger_avec_retry(provider: str, mot_cle: str, dest_path: str, fetch_func, orientation: str = "landscape") -> bool:
    """
    Wrapper générique pour télécharger avec retry, backoff et cooldown.

    Args:
        provider: Nom du provider ("pexels", "pixabay")
        mot_cle: Mot-clé de recherche
        dest_path: Chemin de destination
        fetch_func: Fonction qui fait la requête API et retourne l'URL vidéo
        orientation: Orientation de la vidéo
    """
    def _validator(path):
        return SimpleNamespace(valid=video_valide(path))

    # Réutilisation 100 % locale avant tout accès réseau. Un média sorti du
    # cache repasse par le même contrat de décodage/normalisation.
    if local_cache.get_by_query("videos", mot_cle, dest_path, _validator):
        if normaliser_video(dest_path):
            enregistrer_media_verifie(dest_path, mot_cle, "local-cache")
            log(f"Cache local réutilisé pour '{mot_cle}'")
            return True

    if not _is_provider_available(provider):
        log(f"Provider {provider} en cooldown, ignoré")
        return False

    last_exception = None
    for attempt in range(MAX_RETRIES_PER_PROVIDER):
        try:
            candidate = fetch_func(mot_cle, orientation)
            if isinstance(candidate, dict):
                video_url = candidate.get("url", "")
                provider_metadata = candidate.get("metadata") or {}
            else:
                video_url = candidate
                provider_metadata = {}
            if not video_url:
                log(f"{provider}: aucune vidéo trouvée pour '{mot_cle}'")
                return False

            ok = telecharger_fichier(video_url, dest_path)
            if ok:
                if not normaliser_video(dest_path):
                    log(f"{provider}: média rejeté (codec/image/horodatage non normalisable)")
                    try:
                        Path(dest_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                    return False
                enregistrer_media_verifie(dest_path, mot_cle, provider)
                local_cache.put(
                    video_url, dest_path, "videos", _validator, query=mot_cle,
                    metadata=provenance(provider, video_url, **provider_metadata),
                )
                _mark_provider_success(provider)
                return True
            else:
                log(f"{provider}: échec téléchargement fichier pour '{mot_cle}'")
                # Échec de téléchargement = pas retryable (fichier trop gros, etc.)
                return False

        except requests.exceptions.RequestException as e:
            last_exception = e
            if _is_retryable_error(e) and attempt < MAX_RETRIES_PER_PROVIDER - 1:
                backoff = _calculate_backoff(attempt)
                log(f"{provider} tentative {attempt+1}/{MAX_RETRIES_PER_PROVIDER} échouée (retryable): {e}. Attente {backoff:.1f}s...")
                time.sleep(backoff)
                continue
            else:
                # Erreur fatale ou dernière tentative
                log(f"{provider} erreur fatale pour '{mot_cle}': {e}")
                break
        except json.JSONDecodeError as e:
            last_exception = e
            log(f"{provider} réponse invalide pour '{mot_cle}': {e}")
            break
        except Exception as e:
            last_exception = e
            log(f"{provider} erreur inattendue pour '{mot_cle}': {e}")
            break

    # Toutes les tentatives ont échoué
    _mark_provider_failure(provider)
    return False


def _fetch_pexels_url(mot_cle: str, orientation: str) -> Optional[str]:
    """Récupère l'URL vidéo depuis Pexels API."""
    if not est_requete_appropriee(mot_cle):
        log(f"Requête Pexels refusée par le filtre éditorial : {mot_cle!r}")
        return None
    pexels_key = get_pexels_key()
    if not pexels_key:
        log("Clé Pexels manquante")
        return None

    headers = {"Authorization": pexels_key}
    url = f"https://api.pexels.com/v1/videos/search?query={mot_cle}&per_page=15&orientation={orientation}"

    r = requests.get(url, headers=headers, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()

    videos = [video for video in data.get("videos", []) if metadata_appropriees(video, mot_cle)]
    if not videos:
        return None

    video = random.choice(videos)
    fichiers = video.get("video_files", [])
    fichier_choisi = None

    for f in fichiers:
        qualité = f.get("quality", "")
        if qualité in ("hd", "sd") and f.get("width", 0) <= 1920:
            fichier_choisi = f
            break

    if not fichier_choisi and fichiers:
        fichier_choisi = fichiers[0]

    if not fichier_choisi or not fichier_choisi.get("link"):
        return None

    log(f"Pexels trouvé : {mot_cle} ({fichier_choisi.get('quality', '?')})")
    return {
        "url": fichier_choisi["link"],
        "metadata": {
            "source_page": video.get("url", ""),
            "author": (video.get("user") or {}).get("name", ""),
            "credit": f"Vidéo fournie par {(video.get('user') or {}).get('name', 'Pexels')} sur Pexels",
        },
    }


def _fetch_pixabay_url(mot_cle: str, orientation: str) -> Optional[str]:
    """Récupère l'URL vidéo depuis Pixabay API."""
    if not est_requete_appropriee(mot_cle):
        log(f"Requête Pixabay refusée par le filtre éditorial : {mot_cle!r}")
        return None
    key = os.environ.get("PIXABAY_KEY", "") or get_pixabay_key()
    if not key:
        return None
    url = f"https://pixabay.com/api/videos/?key={key}&q={mot_cle}&per_page=10&orientation={orientation}"

    r = requests.get(url, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()

    hits = [hit for hit in data.get("hits", []) if metadata_appropriees(hit, mot_cle)]
    if not hits:
        return None

    hit = random.choice(hits)
    videos = hit.get("videos", {})
    fichier_choisi = None

    for qualité in ("large", "medium", "small"):
        if qualité in videos and videos[qualité].get("url"):
            fichier_choisi = videos[qualité]
            break

    if not fichier_choisi or not fichier_choisi.get("url"):
        return None

    largeur = fichier_choisi.get("width", 0)
    log(f"Pixabay trouvé : {mot_cle} ({largeur}px)")
    return {
        "url": fichier_choisi["url"],
        "metadata": {
            "source_page": hit.get("pageURL", ""),
            "author": hit.get("user", ""),
            "credit": f"Vidéo fournie par {hit.get('user', 'Pixabay')} sur Pixabay",
        },
    }


def telecharger_pexels(mot_cle, dest_path, orientation="landscape"):
    """Télécharge une vidéo depuis Pexels avec retry et cooldown."""
    return _telecharger_avec_retry("pexels", mot_cle, dest_path, _fetch_pexels_url, orientation)


def telecharger_pixabay(mot_cle, dest_path, orientation="horizontal"):
    """Télécharge une vidéo depuis Pixabay avec retry et cooldown."""
    return _telecharger_avec_retry("pixabay", mot_cle, dest_path, _fetch_pixabay_url, orientation)


def telecharger_video(mot_cle, dest_path, source="aleatoire", orientation="landscape"):
    """
    Télécharge une vidéo depuis n'importe quelle source disponible
    Avec fallback intelligent : providers disponibles -> retry -> cooldown -> suivant
    """
    sources = ["pexels", "pixabay"] if source == "aleatoire" else [source]
    random.shuffle(sources)

    for src in sources:
        if src == "pexels":
            if telecharger_pexels(mot_cle, dest_path, orientation):
                return True
        elif src == "pixabay":
            if telecharger_pixabay(mot_cle, dest_path, orientation):
                return True

    log(f"Tous les providers ont échoué pour '{mot_cle}'")
    return False


def approvisionner_theme(theme, mots_cles, nombre_min=5, exiger_validation=False):
    """
    Télécharge des vidéos pour un thème jusqu'à atteindre nombre_min
    Utilise plusieurs mots-clés pour enrichir le thème

    Args:
        theme: nom du dossier (ex: "nature", "ocean")
        mots_cles: liste de mots-clés en anglais pour la recherche
        nombre_min: nombre minimum de vidéos souhaité

    Returns:
        int: nombre de vidéos téléchargées
    """
    dossier = s_assurer_dossier(theme)
    deja_present = compter_videos_presentes(theme, exiger_validation=exiger_validation)

    if deja_present >= nombre_min:
        log(f"Thème '{theme}' déjà suffisant ({deja_present} vidéos)")
        return 0

    besoin = min(nombre_min - deja_present, MAX_VIDEOS_PER_THEME - deja_present)
    if besoin <= 0:
        return 0

    log(f"Approvisionnement thème '{theme}' : besoin de {besoin} vidéos")
    telechargees = 0
    tentatives = 0
    max_tentatives = besoin * 3  # Pour éviter les boucles infinies

    while telechargees < besoin and tentatives < max_tentatives:
        mot_cle = random.choice(mots_cles)
        # Ajouter un suffixe aléatoire pour varier les résultats
        suffixes = ["", "nature", "calm", "beautiful", "scenic", "peaceful"]
        mot_recherche = mot_cle
        if random.random() > 0.5:
            mot_recherche = f"{mot_cle} {random.choice(suffixes)}"

        nom_fichier = f"{theme}_{telechargees}_{int(time.time())}.mp4"
        dest = dossier / nom_fichier

        if dest.exists():
            tentatives += 1
            continue

        ok = telecharger_video(mot_recherche, str(dest))
        if ok:
            telechargees += 1
            log(f"  [{telechargees}/{besoin}] {mot_recherche}")
        else:
            log(f"  Échec : {mot_recherche}")

        tentatives += 1
        # Pause pour éviter de saturer l'API
        time.sleep(0.5)

    log(f"Thème '{theme}' : {telechargees} nouvelles vidéos (total: {deja_present + telechargees})")
    return telechargees


def nettoyer_cache(theme=None, limite_mo=500):
    """
    Nettoie les vidéos les moins utilisées si le dossier dépasse la limite

    Args:
        theme: thème spécifique ou None pour tout
        limite_mo: limite en mégaoctets
    """
    if theme:
        dossiers = [VIDEOS_DIR / theme]
    else:
        dossiers = [d for d in VIDEOS_DIR.iterdir() if d.is_dir()]

    total_octets = 0
    fichiers_par_theme = []

    for dossier in dossiers:
        if not dossier.exists():
            continue
        videos = list(dossier.glob("*.mp4"))
        for v in videos:
            taille = v.stat().st_size
            total_octets += taille
            fichiers_par_theme.append((v, taille, v.stat().st_mtime))

    limite_octets = limite_mo * 1024 * 1024
    if total_octets <= limite_octets:
        log(f"Cache sous la limite ({total_octets//1024//1024}/{limite_mo} Mo)")
        return

    # Trier par date (plus ancien en premier)
    fichiers_par_theme.sort(key=lambda x: x[2])

    a_supprimer = total_octets - limite_octets
    supprime = 0
    for fichier, taille, _ in fichiers_par_theme:
        if supprime >= a_supprimer:
            break
        try:
            os.remove(str(fichier))
            supprime += taille
            log(f"Nettoyage : {fichier.name}")
        except OSError:
            continue

    log(f"Nettoyage terminé : {supprime//1024//1024} Mo libérés")


if __name__ == "__main__":
    # Test rapide
    theme_test = "nature"
    approvisionner_theme(theme_test, ["forest", "river", "sunset", "trees"], 2)
    nettoyer_cache()
