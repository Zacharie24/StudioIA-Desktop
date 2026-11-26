# -*- coding: utf-8 -*-
"""
youtube_upload.py — Upload YouTube automatise (OAuth 2.0)

Utilise OAuth 2.0 pour uploader des videos sur YouTube via l'API v3.

Configuration:
  1. Va sur https://console.cloud.google.com/
  2. Active YouTube Data API v3
  3. Cree un OAuth 2.0 Client ID (Desktop application)
  4. Telecharge le JSON et copie-le dans data/youtube_oauth/client_secret.json
  5. Lance auth_flow() pour generer le token
  6. Utilise upload_video() pour uploader

Le token est sauvegarde localement dans data/youtube_oauth/token.json
et est automatiquement rafraichi si necessaire.
"""

import json
import os
import sys
import time
import socket
import threading
import httplib2
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

# Isolement des chemins (Phase 9) : DATA_DIR = %USERPROFILE%\StudioIA en mode
# installe (via STUDIOIA_DATA_DIR), racine du projet en mode source. Repli sur
# l'ancien chemin si core.paths indisponible (compatibilite).
try:
    from core.paths import DATA_DIR
    CONFIG_PATH = DATA_DIR / "config.json"
    OAUTH_DIR = DATA_DIR / "data" / "youtube_oauth"
except Exception:
    CONFIG_PATH = Path(__file__).parent.parent.parent / "config.json"
    OAUTH_DIR = Path(__file__).parent.parent.parent / "data" / "youtube_oauth"
CLIENT_SECRET_PATH = OAUTH_DIR / "client_secret.json"
TOKEN_PATH = OAUTH_DIR / "token.json"


def _token_path(account_id=""):
    """Retourne le token du compte demandé sans casser le compte historique."""
    try:
        from modules.youtube_analyzer.youtube_accounts import active_account_id, token_path
        if not str(account_id or "").strip():
            account_id = active_account_id()
        return token_path(account_id)
    except Exception:
        return TOKEN_PATH

# Certaines installations Windows annoncent IPv6 alors que la route IPv6 vers
# Google n'est pas utilisable. httplib2 essaie alors cette adresse avant IPv4
# et chaque appel YouTube attend jusqu'au timeout (WinError 10060). Ce client
# ne modifie que la resolution DURANT les appels de l'API Google de StudioIA.
_GOOGLE_DNS_LOCK = threading.RLock()
_GOOGLE_FAMILY_CACHE = {}


class _GoogleIPv4Http(httplib2.Http):
    """httplib2 adapter that prefers the IP family with a working route."""

    def __init__(self, timeout=60):
        super().__init__(timeout=timeout)
        # Les uploads resumables YouTube repondent volontairement HTTP 308
        # entre les morceaux. C'est googleapiclient qui doit interpreter ce
        # statut; httplib2 ne doit pas le prendre pour une redirection web.
        self.follow_redirects = False

    def request(self, *args, **kwargs):
        original_getaddrinfo = socket.getaddrinfo

        def route_first(*resolver_args, **resolver_kwargs):
            addresses = original_getaddrinfo(*resolver_args, **resolver_kwargs)
            if not addresses or getattr(self.proxy_info, 'proxy_host', None):
                return addresses
            host = str(resolver_args[0] if resolver_args else resolver_kwargs.get('host') or '').lower()
            if not host.endswith('googleapis.com'):
                return addresses
            port = resolver_args[1] if len(resolver_args) > 1 else resolver_kwargs.get('port')
            cache_key = (host, port)
            now = time.monotonic()
            preferred = _GOOGLE_FAMILY_CACHE.get(cache_key)
            if preferred and preferred[1] > now:
                family = preferred[0]
            else:
                # Probe one address per family with a short TCP connect. This
                # avoids minutes of IPv4/IPv6 timeouts when the ISP route has
                # changed, while retaining the other family as a fallback.
                family = None
                for candidate_family in (socket.AF_INET6, socket.AF_INET):
                    candidate = next((a for a in addresses if a[0] == candidate_family), None)
                    if not candidate:
                        continue
                    probe = None
                    try:
                        probe = socket.socket(candidate[0], candidate[1], candidate[2])
                        probe.settimeout(1.2)
                        probe.connect(candidate[4])
                        family = candidate_family
                        break
                    except OSError:
                        continue
                    finally:
                        if probe is not None:
                            probe.close()
                if family is not None:
                    _GOOGLE_FAMILY_CACHE[cache_key] = (family, now + 30)
            if family is None:
                # Keep all addresses so create_connection can still try the
                # alternate family if the quick probes were inconclusive.
                family = socket.AF_INET
            preferred_addresses = [a for a in addresses if a[0] == family]
            fallback_addresses = [a for a in addresses if a[0] != family]
            return preferred_addresses + fallback_addresses

        # socket.getaddrinfo est global en Python : le verrou evite qu'un autre
        # appel concurrent soit affecte pendant la requete API.
        with _GOOGLE_DNS_LOCK:
            socket.getaddrinfo = route_first
            try:
                return super().request(*args, **kwargs)
            finally:
                socket.getaddrinfo = original_getaddrinfo


def _youtube_service(access_token):
    """Construit un client YouTube authentifie, resilient au faux IPv6."""
    from googleapiclient.discovery import build
    from google_auth_httplib2 import AuthorizedHttp
    credentials = _build_credentials(access_token)
    http = AuthorizedHttp(credentials, http=_GoogleIPv4Http(timeout=90))
    return build("youtube", "v3", http=http)


def log(msg):
    print(f"[YOUTUBE-UPLOAD] {msg}")


def _attendre_traitement_short(youtube, video_id, timeout_seconds=1800):
    """Attend la fin du transcodage YouTube, obligatoire avant thumbnails.set sur Shorts."""
    deadline = time.monotonic() + max(30, int(timeout_seconds))
    delay = 8
    dernier_statut = "inconnu"
    while time.monotonic() < deadline:
        response = youtube.videos().list(
            part="processingDetails,status", id=video_id
        ).execute()
        items = response.get("items") or []
        if not items:
            return False, "YouTube ne retourne pas la vidéo pendant le traitement."
        item = items[0]
        processing = (item.get("processingDetails") or {}).get("processingStatus", "")
        upload_status = (item.get("status") or {}).get("uploadStatus", "")
        dernier_statut = processing or upload_status or "inconnu"
        if processing == "succeeded":
            return True, ""
        if processing == "failed" or upload_status == "failed":
            return False, f"YouTube a échoué au traitement du Short (état : {dernier_statut})."
        time.sleep(min(delay, max(1, deadline - time.monotonic())))
        delay = min(30, delay + 4)
    return False, f"Délai dépassé en attendant le traitement YouTube (état : {dernier_statut})."


def televerser_miniature(video_id, chemin_thumbnail, access_token=None, max_retries=3,
                         account_id="", attendre_traitement=None):
    """Associe une miniature à une vidéo déjà présente sur YouTube.

    ``thumbnails.set`` n'a pas besoin d'un upload resumable. Utiliser un
    upload simple évite que certaines miniatures d'un lot restent en attente
    sans erreur visible.
    """
    if not video_id:
        return {"ok": False, "erreur": "video_id manquant"}
    if not chemin_thumbnail or not os.path.isfile(chemin_thumbnail):
        return {"ok": False, "erreur": f"Miniature introuvable: {chemin_thumbnail}"}
    taille = os.path.getsize(chemin_thumbnail)
    if taille <= 0:
        return {"ok": False, "erreur": "Miniature vide"}
    # La limite API officielle est de 50 Mo.
    if taille > 50 * 1024 * 1024:
        return {"ok": False, "erreur": f"Miniature trop volumineuse ({taille} octets, limite 50 Mo)"}
    access_token = access_token or _get_access_token(account_id)
    if not access_token:
        return {"ok": False, "erreur": "Authentification OAuth requise pour la miniature"}
    try:
        from googleapiclient.http import MediaFileUpload
        from googleapiclient.errors import HttpError
        suffix = Path(chemin_thumbnail).suffix.lower()
        mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(suffix)
        if not mime:
            return {"ok": False, "erreur": f"Format miniature non supporte: {suffix}"}
        youtube = _youtube_service(access_token)
        if attendre_traitement is None:
            # Les miniatures verticales des Shorts ne sont fiables qu'après le
            # transcodage. Les vignettes 16:9 des vidéos longues sont envoyées
            # sans attendre, pour ne pas retarder leur publication.
            try:
                from PIL import Image
                with Image.open(chemin_thumbnail) as image:
                    attendre_traitement = image.height > image.width
            except Exception:
                attendre_traitement = False
        if attendre_traitement:
            ready, wait_error = _attendre_traitement_short(youtube, video_id)
            if not ready:
                return {"ok": False, "erreur": wait_error, "processing_pending": True}
        dernier = None
        for tentative in range(1, max_retries + 1):
            try:
                media = MediaFileUpload(chemin_thumbnail, mimetype=mime, resumable=False)
                response = youtube.thumbnails().set(videoId=video_id, media_body=media).execute()
                if not response.get("items"):
                    return {"ok": False, "erreur": "YouTube n'a pas confirmé l'application de la miniature."}
                log(f"Miniature uploadee: video={video_id} fichier={chemin_thumbnail}")
                return {"ok": True, "video_id": video_id, "response": response}
            except HttpError as exc:
                dernier = exc
                code = getattr(getattr(exc, "resp", None), "status", 0)
                if code not in (429, 500, 502, 503, 504) or tentative >= max_retries:
                    break
            except (ConnectionError, TimeoutError, OSError) as exc:
                dernier = exc
                if tentative >= max_retries:
                    break
            time.sleep(min(5 * tentative, 15))
        return {"ok": False, "erreur": str(dernier or "Echec thumbnails.set")}
    except ImportError as exc:
        return {"ok": False, "erreur": f"googleapiclient indisponible: {exc}"}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


def _write_json_atomic(path, data):
    """Ecrit un etat d'upload sans pouvoir laisser un JSON tronque."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def initialiser_lot_upload(elements, etat_path, account_id=""):
    """Initialise (ou relit) un lot d'uploads reprenables.

    Un element contient au minimum ``video`` et ``titre``. L'etat est mis a
    jour apres CHAQUE video: une reprise ne renvoie donc jamais une video deja
    confirmee par l'API YouTube.
    """
    etat_path = Path(etat_path)
    if etat_path.exists():
        try:
            state = json.loads(etat_path.read_text(encoding="utf-8"))
            if isinstance(state.get("videos"), list):
                return state
        except (OSError, json.JSONDecodeError):
            # Conserver la trace du fichier invalide et recrer un etat sain.
            backup = etat_path.with_suffix(etat_path.suffix + ".corrupt")
            try:
                os.replace(etat_path, backup)
            except OSError:
                pass

    now = datetime.now().astimezone().isoformat()
    state = {
        "version": 1,
        "account_id": str(account_id or ""),
        "created_at": now,
        "updated_at": now,
        "status": "pending",
        "videos": [],
    }
    for index, element in enumerate(elements, 1):
        state["videos"].append({
            "index": index,
            "video": str(element["video"]),
            "thumbnail": str(element.get("thumbnail") or ""),
            "thumbnail_status": "pending" if element.get("thumbnail") else "ignored",
            "thumbnail_attempts": 0,
            "thumbnail_error": None,
            "title": str(element["title"]),
            "description": str(element.get("description") or ""),
            "tags": list(element.get("tags") or []),
            "publish_at": element.get("publish_at"),
            "status": "pending",
            "attempts": 0,
            "video_id": None,
            "error": None,
            "updated_at": now,
        })
    _write_json_atomic(etat_path, state)
    return state


def executer_lot_upload(etat_path, max_videos=None):
    """Envoie les videos non terminees d'un lot et sauvegarde chaque resultat.

    Les echecs restent ``failed`` avec leur raison, au lieu d'etre consideres
    termines. L'appel suivant reprend uniquement ``pending`` / ``failed``.
    ``max_videos=1`` sert au test de connectivite avant un gros lot.
    """
    etat_path = Path(etat_path)
    try:
        state = json.loads(etat_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "erreur": f"Etat upload illisible: {exc}"}

    account_id = str(state.get("account_id") or "")
    auth = verifier_compte_upload(account_id)
    if not auth.get("ok"):
        now = datetime.now().astimezone().isoformat()
        for item in state.get("videos", []):
            if item.get("status") != "completed":
                item["status"] = "waiting_auth"
                item["error"] = auth.get("erreur", "Reconnexion YouTube requise")
                item["updated_at"] = now
        state["status"] = "waiting_auth"
        state["updated_at"] = now
        _write_json_atomic(etat_path, state)
        return {"ok": False, "status": "waiting_auth", "requires_reconnect": True,
                "account_id": account_id, "erreur": auth.get("erreur")}

    sent_this_run = 0
    for index in range(len(state.get("videos", []))):
        # Le bouton « arrêter les tâches » écrit ce marqueur dans le fichier.
        # Relire à chaque élément évite qu'un upload déjà fini soit renvoyé
        # et laisse le transfert courant se terminer proprement.
        try:
            refreshed = json.loads(etat_path.read_text(encoding="utf-8"))
            if refreshed.get("cancel_requested"):
                refreshed["status"] = "paused"
                refreshed["updated_at"] = datetime.now().astimezone().isoformat()
                _write_json_atomic(etat_path, refreshed)
                return {"ok": False, "state": str(etat_path), "status": "paused",
                        "message": "Upload arrêté après le transfert courant."}
            state = refreshed
        except (OSError, json.JSONDecodeError):
            pass
        item = state["videos"][index]
        if item.get("status") == "completed":
            # Une ancienne file pouvait marquer l'upload vidéo « terminé »
            # alors que thumbnails.set venait d'échouer. On reprend seulement
            # la miniature : jamais la vidéo déjà créée.
            thumbnail = str(item.get("thumbnail") or "")
            if thumbnail and item.get("thumbnail_status") != "completed":
                item["thumbnail_status"] = "running"
                item["thumbnail_attempts"] = int(item.get("thumbnail_attempts") or 0) + 1
                item["thumbnail_error"] = None
                item["updated_at"] = datetime.now().astimezone().isoformat()
                state["status"] = "running"
                state["updated_at"] = item["updated_at"]
                _write_json_atomic(etat_path, state)
                thumbnail_result = televerser_miniature(
                    item.get("video_id"), thumbnail,
                    account_id=str(state.get("account_id") or ""),
                )
                item["thumbnail_status"] = "completed" if thumbnail_result.get("ok") else "failed"
                item["thumbnail_error"] = thumbnail_result.get("erreur", "")
                item["updated_at"] = datetime.now().astimezone().isoformat()
                state["updated_at"] = item["updated_at"]
                _write_json_atomic(etat_path, state)
            continue
        if max_videos is not None and sent_this_run >= max_videos:
            break

        item["status"] = "running"
        item["attempts"] = int(item.get("attempts") or 0) + 1
        item["error"] = None
        item["updated_at"] = datetime.now().astimezone().isoformat()
        # Préserver une demande d'arrêt reçue pendant l'envoi courant.
        try:
            control = json.loads(etat_path.read_text(encoding="utf-8"))
            if control.get("cancel_requested"):
                state["cancel_requested"] = True
        except (OSError, json.JSONDecodeError):
            pass
        state["status"] = "running"
        state["updated_at"] = item["updated_at"]
        _write_json_atomic(etat_path, state)

        result = upload_video(
            item["video"], item["title"], item.get("description", ""),
            privacy_status=state.get('visibility', 'private'),
            tags=item.get("tags") or [], publish_at=item.get("publish_at"),
            chemin_thumbnail=item.get("thumbnail") or None,
            account_id=str(state.get("account_id") or ""),
        )
        sent_this_run += 1
        item["updated_at"] = datetime.now().astimezone().isoformat()
        if result.get("ok"):
            item["status"] = "completed"
            item["video_id"] = result.get("video_id")
            item["url"] = result.get("url")
            item["error"] = None
            if item.get("thumbnail"):
                item["thumbnail_attempts"] = int(item.get("thumbnail_attempts") or 0) + 1
                item["thumbnail_status"] = "completed" if result.get("thumbnail_ok") else "failed"
                item["thumbnail_error"] = result.get("thumbnail_error", "")
            else:
                item["thumbnail_status"] = "ignored"
                item["thumbnail_error"] = None
        else:
            item["status"] = "failed"
            item["error"] = str(result.get("erreur") or "Echec YouTube inconnu")
        state["updated_at"] = item["updated_at"]
        _write_json_atomic(etat_path, state)

    statuses = [item.get("status") for item in state.get("videos", [])]
    thumbnails_ready = all(
        not item.get("thumbnail") or item.get("thumbnail_status") in {"completed", "ignored"}
        for item in state.get("videos", [])
    )
    state["status"] = "completed" if statuses and all(s == "completed" for s in statuses) and thumbnails_ready else "recoverable"
    state["updated_at"] = datetime.now().astimezone().isoformat()
    _write_json_atomic(etat_path, state)
    completed = sum(s == "completed" for s in statuses)
    failed = sum(s == "failed" for s in statuses)
    return {
        "ok": failed == 0 and completed == len(statuses),
        "state": str(etat_path),
        "completed": completed,
        "failed": failed,
        "thumbnails_completed": sum(item.get("thumbnail_status") == "completed" for item in state.get("videos", [])),
        "thumbnails_failed": sum(item.get("thumbnail_status") == "failed" for item in state.get("videos", [])),
        "total": len(statuses),
        "status": state["status"],
    }


def _lire_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}


def client_secret_exists():
    """Verifie si le fichier client_secret.json est present"""
    return CLIENT_SECRET_PATH.exists()


def token_exists(account_id=""):
    """Verifie si le token OAuth est deja present"""
    path = _token_path(account_id)
    if not path.exists():
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            token = json.load(f)
        # Verifier si le token est encore valide
        if token.get("expires_at", 0) > time.time():
            return True
        # Verifier si un refresh token est disponible
        if token.get("refresh_token"):
            return True
        return False
    except:
        return False


def auth_flow(account_id=""):
    """
    Lance le flux OAuth 2.0 pour obtenir un token YouTube.
    Necessite que l'utilisateur autorise dans le navigateur.

    Returns:
        bool: True si l'authentification a reussi
    """
    OAUTH_DIR.mkdir(parents=True, exist_ok=True)

    if not client_secret_exists():
        log("Fichier client_secret.json introuvable")
        log(f"Place le fichier dans: {CLIENT_SECRET_PATH}")
        log("""
1. Va sur https://console.cloud.google.com/
2. Cree un projet -> Active YouTube Data API v3
3. Dans Credentials -> Cree un OAuth 2.0 Client ID (type: Desktop app)
4. Telecharge le JSON et sauvegarde-le comme """)
        print(f"     {CLIENT_SECRET_PATH}")
        return False

    # Tenter d'utiliser google_auth_oauthlib si disponible
    try:
        _auth_flow_oauthlib(account_id)
        return True
    except ImportError:
        log("google_auth_oauthlib non installe, tentative avec le flux manuel...")
        pass

    # Fallback: flux manuel via l'API REST
    try:
        _auth_flow_manual(account_id)
        return True
    except Exception as e:
        log(f"Erreur authentification: {e}")
        return False


def _auth_flow_oauthlib(account_id=""):
    """Flux OAuth via google_auth_oauthlib (recommande)"""
    from google_auth_oauthlib.flow import InstalledAppFlow

    # Separate upload permission from the explicit moderation/comment scope.
    # The broader `youtube` scope historically worked for replies too, but
    # requesting the narrow force-ssl scope makes Google's consent clear and
    # keeps the requested permissions aligned with the comment workflow.
    SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
              "https://www.googleapis.com/auth/youtube.force-ssl",
              "https://www.googleapis.com/auth/yt-analytics.readonly"]

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_PATH), SCOPES)
    # Google peut renvoyer les portées d'une ancienne autorisation (par ex.
    # `youtube`) en plus des portées demandées ici. oauthlib lève alors un
    # Warning exceptionnel, même si la portée demandée est bien accordée.
    # Son option officielle accepte cette réponse valide.
    previous_relax_scope = os.environ.get("OAUTHLIB_RELAX_TOKEN_SCOPE")
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    try:
        # Ne pas forcer un nouvel écran de consentement si la personne vient
        # déjà d'accorder ces mêmes portées; Google réutilise le consentement.
        credentials = flow.run_local_server(
            port=0, access_type="offline", include_granted_scopes="true")
    finally:
        if previous_relax_scope is None:
            os.environ.pop("OAUTHLIB_RELAX_TOKEN_SCOPE", None)
        else:
            os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = previous_relax_scope

    token_path = _token_path(account_id)
    previous_token = {}
    try:
        previous_token = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    token = {
        "token": credentials.token,
        "refresh_token": credentials.refresh_token or previous_token.get("refresh_token", ""),
        "expires_at": (credentials.expiry.replace(tzinfo=__import__('datetime').timezone.utc).timestamp()
                       if credentials.expiry and credentials.expiry.tzinfo is None else
                       credentials.expiry.timestamp() if credentials.expiry else 0),
        "scopes": list(credentials.scopes or SCOPES)
    }

    token_path.parent.mkdir(parents=True, exist_ok=True)
    with open(token_path, "w", encoding="utf-8") as f:
        json.dump(token, f, ensure_ascii=False, indent=2)

    log("Authentification OAuth reussie !")
    return True


def _auth_flow_manual(account_id=""):
    """
    Flux OAuth manuel sans google_auth_oauthlib.
    Affiche l'URL d'autorisation pour que l'utilisateur la visite.
    """
    import requests

    with open(CLIENT_SECRET_PATH, "r", encoding="utf-8") as f:
        secret = json.load(f)

    client_id = secret.get("installed", {}).get("client_id", "")
    redirect_uri = "urn:ietf:wg:oauth:2.0:oob"

    auth_url = (
        "https://accounts.google.com/o/oauth2/v2/auth?"
        f"client_id={client_id}&"
        "redirect_uri=urn:ietf:wg:oauth:2.0:oob&"
        "response_type=code&"
        "scope=https://www.googleapis.com/auth/youtube.upload%20https://www.googleapis.com/auth/youtube.force-ssl%20https://www.googleapis.com/auth/yt-analytics.readonly&"
        "access_type=offline&prompt=consent"
    )

    print()
    print("=" * 60)
    print("AUTORISATION YOUTUBE REQUISE")
    print("=" * 60)
    print(f"1. Ouvre ce lien dans un navigateur:")
    print(f"   {auth_url}")
    print()
    code = input("2. Colle le code d'autorisation ici: ").strip()

    # Echange le code contre un token
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": client_id,
        "client_secret": secret.get("installed", {}).get("client_secret", ""),
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri
    }, timeout=30)

    if r.status_code != 200:
        log(f"Erreur echange token: {r.text}")
        return False

    data = r.json()
    token = {
        "token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "expires_at": time.time() + data.get("expires_in", 3600),
        "scopes": (str(data.get("scope") or "").split() or [
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.force-ssl",
            "https://www.googleapis.com/auth/yt-analytics.readonly",
        ])
    }

    token_path = _token_path(account_id)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    with open(token_path, "w", encoding="utf-8") as f:
        json.dump(token, f, ensure_ascii=False, indent=2)

    log("Token OAuth sauvegarde !")
    return True


def _refresh_token(account_id="", force=False):
    """Rafraichit le token OAuth si necessaire — avec retry/backoff pour DNS transitoire"""
    path = _token_path(account_id)
    if not path.exists():
        return False

    try:
        with open(path, "r", encoding="utf-8") as f:
            token = json.load(f)
    except:
        return False

    if not force and token.get("expires_at", 0) > time.time() + 120:
        return True  # Encore valide

    if token.get("reauth_required"):
        log("Jeton révoqué déjà identifié — reconnexion Google requise")
        return False

    if not token.get("refresh_token"):
        log("Pas de refresh token, necessite re-authentification")
        return False

    try:
        with open(CLIENT_SECRET_PATH, "r", encoding="utf-8") as f:
            secret = json.load(f)
    except:
        log("client_secret.json introuvable pour rafraichir le token")
        return False

    import requests
    # Retry avec backoff: 2s, 5s, 10s pour DNS transitoire
    for attempt in range(3):
        try:
            r = requests.post("https://oauth2.googleapis.com/token", data={
                "client_id": (secret.get("installed") or secret.get("web") or {}).get("client_id", ""),
                "client_secret": (secret.get("installed") or secret.get("web") or {}).get("client_secret", ""),
                "refresh_token": token["refresh_token"],
                "grant_type": "refresh_token"
            }, timeout=30)

            if r.status_code == 200:
                data = r.json()
                token["token"] = data["access_token"]
                token["expires_at"] = time.time() + data.get("expires_in", 3600)
                token.pop("reauth_required", None)
                token.pop("refresh_error", None)

                with open(path, "w", encoding="utf-8") as f:
                    json.dump(token, f, ensure_ascii=False, indent=2)

                log("Token rafraichi")
                return True
            else:
                log(f"Erreur refresh token (tentative {attempt+1}/3): {r.text}")
                if "invalid_grant" in (r.text or ""):
                    token["reauth_required"] = True
                    token["refresh_error"] = "invalid_grant"
                    _write_json_atomic(path, token)
                    return False

        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            log(f"Erreur réseau refresh token (tentative {attempt+1}/3): {e}")

        if attempt < 2:
            wait = [2, 5, 10][attempt]
            log(f"  Attente {wait}s avant retry...")
            time.sleep(wait)

    log("Echec refresh token apres 3 tentatives")
    return False


def _get_access_token(account_id=""):
    """Retourne le access token actuel (valide)"""
    if not _refresh_token(account_id):
        return None

    try:
        with open(_token_path(account_id), "r", encoding="utf-8") as f:
            token = json.load(f)
        return token.get("token")
    except:
        return None


def verifier_compte_upload(account_id=""):
    """Valide réellement le compte ciblé avant tout envoi YouTube.

    La présence d'un fichier ``token.json`` ne suffit pas : un refresh token
    peut avoir été révoqué, ou appartenir à un compte sans chaîne utilisable.
    Ce contrôle utilise le même ``account_id`` que l'upload, afin qu'un
    changement de profil ne redirige jamais silencieusement un rendu vers la
    chaîne précédente.
    """
    cible = str(account_id or "").strip()
    access_token = _get_access_token(cible)
    if not access_token:
        return {
            "ok": False,
            "account_id": cible,
            "erreur": "Authentification YouTube absente, expirée ou révoquée pour ce profil.",
        }
    try:
        response = _youtube_service(access_token).channels().list(
            part="id,snippet", mine=True
        ).execute()
        channels = response.get("items") or []
        if not channels:
            return {
                "ok": False,
                "account_id": cible,
                "erreur": "Aucune chaîne YouTube n'est associée au compte connecté.",
            }
        channel = channels[0]
        return {
            "ok": True,
            "account_id": cible,
            "channel_id": channel.get("id", ""),
            "channel_name": (channel.get("snippet") or {}).get("title", ""),
        }
    except Exception as exc:
        return {
            "ok": False,
            "account_id": cible,
            "erreur": f"Contrôle de la chaîne YouTube impossible : {type(exc).__name__}: {exc}",
        }


def upload_video(chemin_video, titre, description="", categorie="22",
                 privacy_status="private", tags=None, publish_at=None,
                 chemin_thumbnail=None, account_id="", optimize_for_upload=True):
    """
    Uploade une video sur YouTube.

    Args:
        chemin_video: Chemin vers le fichier video
        titre: Titre de la video
        description: Description (peut contenir des sauts de ligne)
        categorie: ID categorie YouTube (22=People & Blogs, 28=Science, etc.)
        privacy_status: public / private / unlisted
        tags: Liste de mots-cles
        publish_at: datetime ISO (ex. "2026-08-10T18:00:00Z") pour une
            publication PROGRAMMEE. Si fourni, YouTube exige privacyStatus
            "private" + publishAt (la video devient publique automatiquement
            a l'heure choisie). None = publication immediate.
        chemin_thumbnail: Chemin vers l'image de vignette (optionnel)

    Returns:
        dict: Resultat avec video_id ou erreur
    """
    if not os.path.exists(chemin_video):
        return {"ok": False, "erreur": f"Fichier introuvable: {chemin_video}"}
    master_video = str(Path(chemin_video).resolve())

    # L'optimisation est non destructive et echoue sans bloquer l'upload : le
    # master reste utilisable.  Elle rend surtout les longs exports plus fiables
    # sur une connexion lente sans modifier leur resolution.
    optimization = None
    if optimize_for_upload and not str(chemin_video).lower().endswith("_upload.mp4"):
        try:
            from modules.video.upload_optimizer import optimiser_pour_upload
            optimization = optimiser_pour_upload(chemin_video)
            if optimization.get("ok"):
                chemin_video = optimization["chemin"]
                log("Préparation upload : " + optimization.get("message", "version prête"))
            else:
                log("Préparation upload ignorée : " + optimization.get("erreur", "erreur inconnue"))
        except Exception as exc:
            log(f"Préparation upload ignorée : {type(exc).__name__}: {exc}")

    readiness = verifier_compte_upload(account_id)
    if not readiness.get("ok"):
        return {
            "ok": False,
            "erreur": readiness.get("erreur", "Compte YouTube non vérifié."),
            "preflight": readiness,
        }
    access_token = _get_access_token(account_id)
    if not access_token:  # protection contre une révocation entre les deux appels
        return {"ok": False, "erreur": "Authentification OAuth requise. Lance auth_flow() d'abord."}

    # Publication programmee : imposer private + publishAt (exigence API).
    if publish_at:
        privacy_status = "private"

    try:
        from googleapiclient.http import MediaFileUpload
        from googleapiclient.errors import HttpError

        youtube = _youtube_service(access_token)

        body = {
            "snippet": {
                "title": titre[:100],
                "description": description[:5000],
                "categoryId": categorie,
                "tags": tags[:20] if tags else []
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False
            }
        }
        if publish_at:
            body["status"]["publishAt"] = publish_at
            log(f"Publication programmee a: {publish_at}")

        log(f"Upload: {titre[:50]}...")
        media = MediaFileUpload(chemin_video, chunksize=1024*1024,
                                resumable=True)

        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media
        )

        # Upload resumable avec progression visible : request.execute() est
        # muet pendant des heures sur une video longue — l'interface semble
        # « fige » a 95%. next_chunk() rapporte l'avancement en temps reel.
        response = None
        retry = 0
        max_retries = 5
        while response is None:
            try:
                status, response = request.next_chunk(num_retries=0)  # We handle retries manually
                if status:
                    pct_up = int(status.progress() * 100)
                    log(f"Upload: {pct_up}%")
                    try:
                        from modules.automation.progress import etape as progress_etape
                        progress_etape("upload", f"Upload vers YouTube... {pct_up}%",
                                       min(99, 95 + int(pct_up * 0.04)))
                    except Exception:
                        pass
            except HttpError as e:
                if e.resp.status in (500, 502, 503, 504, 429):
                    retry += 1
                    if retry > max_retries:
                        raise
                    wait = min(5 * retry, 30)
                    log(f"HTTP {e.resp.status} - retry {retry}/{max_retries} in {wait}s")
                    time.sleep(wait)
                    continue
                raise
            except (ConnectionError, TimeoutError, OSError) as e:
                # Handle network/socket errors (e.g., WinError 10060)
                retry += 1
                if retry > max_retries:
                    log(f"Network error after {max_retries} retries: {e}")
                    raise
                wait = min(5 * retry, 30)
                log(f"Network error: {e} - retry {retry}/{max_retries} in {wait}s")
                time.sleep(wait)
                continue
        video_id = response.get("id")

        # La miniature est une operation separee : son resultat est conserve
        # explicitement afin qu'un lot puisse la reprendre sans reuploader la
        # video. Une video deja envoyee reste donc identifiee par video_id.
        thumbnail_result = {
            "ok": False,
            "ignoree": True,
            "erreur": "Aucune miniature fournie à l'upload.",
        }
        if chemin_thumbnail:
            log(f"Upload vignette: {chemin_thumbnail}")
            thumbnail_result = televerser_miniature(
                video_id, chemin_thumbnail, access_token=access_token, account_id=account_id
            )
            if not thumbnail_result.get("ok"):
                log(f"Erreur upload vignette: {thumbnail_result.get('erreur', '?')}")

        # La copie compacte ``*_upload.mp4`` ne sert qu'au transfert. Une fois
        # YouTube confirmé, elle ne doit pas rester dans le projet à côté du
        # master : un Short ne doit occuper qu'un seul MP4 local final.
        if optimization and optimization.get("ok") and not optimization.get("utiliser_source"):
            temporary_upload = Path(str(optimization.get("chemin") or ""))
            if temporary_upload.is_file() and temporary_upload.resolve() != Path(master_video):
                try:
                    temporary_upload.unlink()
                    optimization["temporary_removed"] = True
                    optimization["chemin"] = master_video
                    log("Copie d'upload temporaire supprimée ; master conservé.")
                except OSError as cleanup_error:
                    optimization["temporary_removed"] = False
                    optimization["cleanup_error"] = str(cleanup_error)
        try:
            from modules.video.upload_optimizer import nettoyer_copies_intermediaires
            cleanup = nettoyer_copies_intermediaires(master_video)
            if cleanup.get("removed"):
                log(f"Copies intermédiaires supprimées : {len(cleanup['removed'])}")
        except Exception as cleanup_error:
            log(f"Nettoyage non bloquant ignoré : {cleanup_error}")

        log(f"Upload reussi ! Video ID: {video_id}")
        return {
            "ok": True,
            "video_id": video_id,
            "url": f"https://youtu.be/{video_id}",
            "titre": titre,
            "thumbnail_ok": bool(thumbnail_result.get("ok")),
            "thumbnail_error": thumbnail_result.get("erreur", ""),
            "optimization": optimization,
        }

    except ImportError:
        # Fallback: upload via requete HTTP directe
        return _upload_video_http(chemin_video, titre, description,
                                  categorie, privacy_status, tags, access_token,
                                  publish_at, chemin_thumbnail=chemin_thumbnail)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


def _build_credentials(access_token):
    """Cree un objet credentials a partir du token"""
    from google.oauth2.credentials import Credentials
    return Credentials(token=access_token)


def _upload_video_http(chemin_video, titre, description, categorie,
                       privacy_status, tags, access_token, publish_at=None,
                       chemin_thumbnail=None):
    """
    Upload via HTTP direct (sans googleapiclient).
    Necessite le module requests et un fichier video < 50MB.
    Retry/backoff sur erreurs reseau (DNS transitoire).
    """
    import requests

    log("Upload via HTTP direct...")

    # 1: Creer la ressource video
    body = {
        "snippet": {
            "title": titre[:100],
            "description": description[:5000],
            "categoryId": categorie,
            "tags": tags[:20] if tags else []
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False
        }
    }
    if publish_at:
        body["status"]["publishAt"] = publish_at

    # Upload en 2 etapes: d'abord creer la ressource, puis uploader le media
    # Note: cette methode simplifiee fonctionne pour les petits fichiers
    upload_url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }

    # Retry pour creation ressource (DNS transitoire)
    for attempt in range(3):
        try:
            r = requests.post(upload_url, headers=headers, json=body, timeout=30)
            if r.status_code == 200:
                break
            else:
                log(f"Erreur creation ressource (tentative {attempt+1}/3): {r.status_code} {r.text}")
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            log(f"Erreur reseau creation ressource (tentative {attempt+1}/3): {e}")

        if attempt < 2:
            wait = [2, 5, 10][attempt]
            log(f"  Attente {wait}s avant retry...")
            time.sleep(wait)
    else:
        return {"ok": False, "erreur": "Echec creation ressource apres 3 tentatives"}

    upload_endpoint = r.headers.get("Location", "")
    if not upload_endpoint:
        return {"ok": False, "erreur": "Pas d'endpoint d'upload dans la reponse"}

    # Uploader le fichier video
    file_size = os.path.getsize(chemin_video)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "video/*",
        "Content-Length": str(file_size)
    }

    # Retry pour upload media (DNS transitoire)
    for attempt in range(3):
        try:
            with open(chemin_video, "rb") as f:
                r = requests.put(upload_endpoint, headers=headers, data=f, timeout=600)

            if r.status_code in (200, 201):
                data = r.json()
                video_id = data.get("id")
                thumbnail_result = {"ok": False, "erreur": "Aucune miniature fournie à l'upload."}
                if chemin_thumbnail and video_id:
                    thumbnail_result = _televerser_miniature_http(
                        video_id, chemin_thumbnail, access_token
                    )
                return {
                    "ok": True,
                    "video_id": video_id,
                    "url": f"https://youtu.be/{video_id}",
                    "titre": titre,
                    "thumbnail_ok": bool(thumbnail_result.get("ok")),
                    "thumbnail_error": thumbnail_result.get("erreur", ""),
                }
            else:
                log(f"Erreur upload (tentative {attempt+1}/3): {r.status_code} {r.text}")

        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            log(f"Erreur reseau upload (tentative {attempt+1}/3): {e}")

        if attempt < 2:
            wait = [2, 5, 10][attempt]
            log(f"  Attente {wait}s avant retry...")
            time.sleep(wait)

    return {"ok": False, "erreur": "Echec upload apres 3 tentatives"}


def _televerser_miniature_http(video_id, chemin_thumbnail, access_token):
    """Variante REST de thumbnails.set utilisée si googleapiclient est absent."""
    import requests
    if not os.path.isfile(chemin_thumbnail):
        return {"ok": False, "erreur": f"Miniature introuvable: {chemin_thumbnail}"}
    if os.path.getsize(chemin_thumbnail) > 50 * 1024 * 1024:
        return {"ok": False, "erreur": "Miniature trop volumineuse (limite API 50 Mo)."}
    suffix = Path(chemin_thumbnail).suffix.lower()
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(suffix)
    if not mime:
        return {"ok": False, "erreur": f"Format miniature non supporté: {suffix}"}
    try:
        from PIL import Image
        with Image.open(chemin_thumbnail) as image:
            is_short = image.height > image.width
    except Exception:
        is_short = False
    headers = {"Authorization": f"Bearer {access_token}"}
    if is_short:
        deadline = time.monotonic() + 1800
        delay = 8
        while time.monotonic() < deadline:
            try:
                response = requests.get(
                    "https://www.googleapis.com/youtube/v3/videos",
                    params={"part": "processingDetails,status", "id": video_id},
                    headers=headers, timeout=30,
                )
                response.raise_for_status()
                items = response.json().get("items") or []
                if not items:
                    return {"ok": False, "erreur": "YouTube ne retourne pas la vidéo pendant le traitement."}
                item = items[0]
                processing = (item.get("processingDetails") or {}).get("processingStatus", "")
                upload_status = (item.get("status") or {}).get("uploadStatus", "")
                if processing == "succeeded":
                    break
                if processing == "failed" or upload_status == "failed":
                    return {"ok": False, "erreur": f"YouTube a échoué au traitement du Short ({processing or upload_status})."}
            except requests.RequestException as exc:
                log(f"Vérification du traitement Short en reprise: {exc}")
            time.sleep(min(delay, max(1, deadline - time.monotonic())))
            delay = min(30, delay + 4)
        else:
            return {"ok": False, "erreur": "Délai dépassé en attendant le traitement YouTube du Short.", "processing_pending": True}
    try:
        with open(chemin_thumbnail, "rb") as stream:
            response = requests.post(
                "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                params={"videoId": video_id}, headers={**headers, "Content-Type": mime},
                data=stream, timeout=120,
            )
        response.raise_for_status()
        if not (response.json().get("items") or []):
            return {"ok": False, "erreur": "YouTube n'a pas confirmé l'application de la miniature."}
        return {"ok": True, "video_id": video_id}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


def lister_videos_chaine(channel_id=None, max_results=10, account_id=""):
    """Liste les dernieres videos de la chaine authentifiee"""
    access_token = _get_access_token(account_id)
    if not access_token:
        return {"ok": False, "erreur": "Authentification requise"}

    try:
        from googleapiclient.discovery import build
        credentials = _build_credentials(access_token)
        youtube = build("youtube", "v3", credentials=credentials)

        if channel_id:
            request = youtube.search().list(
                part="snippet",
                channelId=channel_id,
                order="date",
                maxResults=max_results
            )
        else:
            request = youtube.channels().list(
                part="contentDetails",
                mine=True
            )
            response = request.execute()
            if not response.get("items"):
                return {"ok": False, "erreur": "Aucune chaine trouvee"}
            uploads = response["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
            request = youtube.playlistItems().list(
                part="snippet",
                playlistId=uploads,
                maxResults=max_results
            )

        response = request.execute()
        videos = []
        for item in response.get("items", []):
            video_id = item.get("snippet", {}).get("resourceId", {}).get("videoId") or item.get("id", {}).get("videoId")
            videos.append({
                "id": video_id,
                "titre": item.get("snippet", {}).get("title", "?"),
                "publiee_le": item.get("snippet", {}).get("publishedAt", "")
            })

        return {"ok": True, "videos": videos}

    except ImportError:
        return {"ok": False, "erreur": "googleapiclient non installe"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


def statut_auth(account_id=""):
    """Retourne le statut de l'authentification OAuth"""
    if not client_secret_exists():
        return {
            "configured": False,
            "etape": "client_secret_manquant",
            "message": "client_secret.json manquant"
        }

    if not token_exists(account_id):
        return {
            "configured": False,
            "etape": "token_manquant",
            "message": "Token OAuth manquant — lance auth_flow()"
        }

    try:
        with open(_token_path(account_id), "r", encoding="utf-8") as f:
            token = json.load(f)
        valide = token.get("expires_at", 0) > time.time()
        refresh = bool(token.get("refresh_token"))
        reauth_required = bool(token.get("reauth_required"))
        return {
            "configured": True,
            "token_valide": valide,
            "refresh_token_present": refresh,
            "reauth_required": reauth_required,
            "message": (
                "Authentification OK" if valide else
                "Reconnexion Google requise : le jeton a été révoqué ou a expiré définitivement" if reauth_required else
                "Token expiré, renouvellement automatique disponible" if refresh else
                "Token expiré, reconnexion Google requise"
            )
        }
    except:
        return {"configured": False, "etape": "token_invalide", "message": "Token corrompu"}


if __name__ == "__main__":
    import json
    print(json.dumps(statut_auth(), ensure_ascii=False, indent=2))
    if not client_secret_exists():
        print(f"\nPlace client_secret.json dans:\n  {CLIENT_SECRET_PATH}")
