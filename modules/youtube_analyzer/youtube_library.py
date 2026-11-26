# -*- coding: utf-8 -*-
"""Bibliothèque de la chaîne YouTube connectée.

Ce module ne supprime jamais une vidéo pendant une analyse. Il centralise la
lecture des vidéos de la chaîne, formule des recommandations explicables et
expose les seules mutations possibles (visibilité / suppression) à travers
des fonctions qui demandent une liste et une confirmation déjà vérifiées par
l'interface web.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Iterable
import unicodedata


def _youtube_client(account_id: str = ""):
    """Retourne un client Data API authentifié ou une erreur lisible."""
    from modules.youtube_analyzer.youtube_upload import _build_credentials, _get_access_token

    token = _get_access_token(account_id)
    if not token:
        return None, "Authentification YouTube requise ou expirée."
    try:
        from googleapiclient.discovery import build
        client = build("youtube", "v3", credentials=_build_credentials(token))
        # Bound read-only statistics requests during automatic script generation.
        if hasattr(client._http, "http"):
            client._http.http.timeout = 15
        return client, None
    except ImportError:
        return None, "Le composant Google API n'est pas installé."


def _number(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _published_days(value: str) -> int | None:
    try:
        published = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return max(0, (datetime.now(timezone.utc) - published).days)
    except (TypeError, ValueError):
        return None


def _is_probably_old_studioia(title: str, description: str) -> bool:
    """Indice faible : jamais une raison unique de supprimer une vidéo."""
    text = f"{title} {description}".lower()
    markers = ("studioia", "studio ia", "généré par ia", "genere par ia", "ai generated")
    return any(marker in text for marker in markers)


def _title_key(title: str) -> str:
    """Clé de comparaison tolérante aux accents, casse et ponctuation."""
    text = unicodedata.normalize("NFKD", str(title or ""))
    text = "".join(char for char in text if not unicodedata.combining(char)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _title_proposal(title: str) -> str | None:
    """Propose uniquement une correction typographique sans changer le sujet."""
    proposed = re.sub(r"\s+", " ", str(title or "").strip())
    proposed = re.sub(r"\bpriere\b", "Prière", proposed, flags=re.IGNORECASE)
    proposed = re.sub(r"\bjesus\b", "Jésus", proposed, flags=re.IGNORECASE)
    proposed = re.sub(r"\bpsaume\s*(\d+)", r"Psaume \1", proposed, flags=re.IGNORECASE)
    proposed = re.sub(r"\bPrière puissant\b", "Prière puissante", proposed)
    proposed = re.sub(r"\bpour mon famille\b", "pour ma famille", proposed, flags=re.IGNORECASE)
    proposed = re.sub(r"\s+([,;:.!?])", r"\1", proposed)
    proposed = re.sub(r"([!?.,;:])\1+", r"\1", proposed)
    return proposed if proposed and proposed != str(title or "").strip() else None


def analyze_titles(videos: list[dict[str, Any]]) -> dict[str, Any]:
    """Analyse explicable des titres, sans jamais décider une suppression.

    Les règles sont volontairement prudentes : un faible nombre de vues est un
    signal à confronter au contenu, jamais une preuve que la vidéo doit partir.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for video in videos:
        key = _title_key(video.get("title", ""))
        if key:
            groups.setdefault(key, []).append(video)

    duplicate_groups = []
    duplicate_ids: set[str] = set()
    for key, items in groups.items():
        if len(items) > 1:
            duplicate_ids.update(str(item.get("id")) for item in items)
            duplicate_groups.append({
                "title": items[0].get("title", "Sans titre"),
                "count": len(items),
                "video_ids": [item.get("id") for item in items],
            })

    issues_count = 0
    review_candidates = 0
    for video in videos:
        title = str(video.get("title") or "").strip()
        key = _title_key(title)
        issues: list[str] = []
        if not title or title.lower() in {"sans titre", "video", "short", "test"}:
            issues.append("titre vide ou trop générique")
        if len(title) < 12:
            issues.append("titre très court : le sujet est difficile à comprendre")
        if len(title) > 100:
            issues.append("titre trop long pour une lecture claire")
        if re.search(r"(?:\bshort\s*\d+\b|\bvideo\s*\d+\b|_{2,}|-{3,})", title, re.IGNORECASE):
            issues.append("nom technique ou formatage inhabituel")
        if str(video.get("id")) in duplicate_ids:
            issues.append("doublon de titre détecté")
        proposal = _title_proposal(title)
        low_performance = (video.get("recommendation") or {}).get("action") == "revoir"
        if low_performance and (issues or str(video.get("id")) in duplicate_ids):
            review_candidates += 1
        if issues:
            issues_count += 1
        video["title_analysis"] = {
            "issues": issues,
            "proposal": proposal,
            "review_candidate": bool(low_performance and (issues or str(video.get("id")) in duplicate_ids)),
        }
    return {
        "duplicate_groups": duplicate_groups,
        "duplicate_videos": len(duplicate_ids),
        "videos_with_issues": issues_count,
        "review_candidates": review_candidates,
    }


def recommend_video(video: dict[str, Any], median_views: int) -> dict[str, Any]:
    """Classe une vidéo sans décider à la place du créateur.

    Une recommandation reste un signal de revue. Les vidéos récentes et celles
    ayant des commentaires ne sont pas étiquetées pour suppression sur la base
    des seules vues.
    """
    reasons: list[str] = []
    score = 0
    age_days = video.get("age_days")
    views = _number(video.get("views"))
    comments = _number(video.get("comments"))

    if age_days is not None and age_days >= 90 and median_views >= 20 and views < median_views * 0.20:
        score += 2
        reasons.append("moins de 20 % des vues médianes après 90 jours")
    if age_days is not None and age_days >= 180 and views == 0:
        score += 2
        reasons.append("aucune vue après six mois")
    if _is_probably_old_studioia(video.get("title", ""), video.get("description", "")):
        score += 1
        reasons.append("marquée comme ancienne production StudioIA/IA dans ses métadonnées")
    if comments == 0 and age_days is not None and age_days >= 180:
        score += 1
        reasons.append("aucun commentaire après six mois")

    # La suppression n'est jamais proposée automatiquement. Le niveau "revoir"
    # suggère d'abord une prévisualisation et éventuellement le passage en privé.
    if score >= 3:
        action = "revoir"
        label = "À examiner"
    elif score:
        action = "surveiller"
        label = "À surveiller"
    else:
        action = "conserver"
        label = "À conserver"
    return {"action": action, "label": label, "score": score, "reasons": reasons}


def _chunks(values: list[str], size: int = 50) -> Iterable[list[str]]:
    for index in range(0, len(values), size):
        yield values[index:index + size]


def video_format(detail):
    """An estimate, not an official Shorts flag (not exposed by this API)."""
    duration = detail.get('contentDetails', {}).get('duration', '')
    match = re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?', duration)
    seconds = sum(float(x or 0)*k for x,k in zip(match.groups(), (3600,60,1))) if match else 0
    streams = detail.get('fileDetails', {}).get('videoStreams', [])
    stream = streams[0] if streams else {}
    width, height = stream.get('widthPixels', 0), stream.get('heightPixels', 0)
    if stream.get('rotation') in {'clockwise','counterClockwise'}:
        width, height = height, width
    kind = 'unknown' if seconds <= 0 else 'long' if seconds > 180 or (width and height and width > height) else 'short'
    return {'duration_seconds': seconds, 'video_format': kind,
            'format_label': {'unknown':'Format indéterminé','long':'Vidéo longue / classique','short':'Short probable'}[kind],
            'format_estimated': True}


def library(max_results: int = 100, account_id: str = "") -> dict[str, Any]:
    """Retourne la bibliothèque complète de la chaîne actuellement connectée."""
    youtube, error = _youtube_client(account_id)
    if error:
        return {"ok": False, "erreur": error}
    max_results = max(1, min(int(max_results or 100), 500))
    try:
        mine = youtube.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
        if not mine.get("items"):
            return {"ok": False, "erreur": "Aucune chaîne YouTube n'est associée à cette autorisation."}
        channel = mine["items"][0]
        uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]
        raw: list[dict[str, Any]] = []
        page_token = None
        while len(raw) < max_results:
            response = youtube.playlistItems().list(
                part="snippet,contentDetails", playlistId=uploads,
                maxResults=min(50, max_results - len(raw)), pageToken=page_token,
            ).execute()
            raw.extend(response.get("items", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                break

        ids = [item.get("contentDetails", {}).get("videoId") for item in raw]
        ids = [video_id for video_id in ids if video_id]
        details: dict[str, dict[str, Any]] = {}
        for group in _chunks(ids):
            response = youtube.videos().list(part="snippet,statistics,status,contentDetails,fileDetails", id=",".join(group)).execute()
            details.update({item["id"]: item for item in response.get("items", [])})

        videos: list[dict[str, Any]] = []
        seen = set()
        for item in raw:
            video_id = item.get("contentDetails", {}).get("videoId")
            if not video_id or video_id in seen or video_id not in details:
                continue
            seen.add(video_id)
            detail = details.get(video_id, {})
            snippet = detail.get("snippet") or item.get("snippet", {})
            statistics = detail.get("statistics", {})
            status = detail.get("status", {})
            published = snippet.get("publishedAt", "")
            videos.append({
                **video_format(detail),
                "id": video_id,
                "title": snippet.get("title", "Sans titre"),
                "description": snippet.get("description", ""),
                "language": snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage") or "",
                "published_at": published,
                "age_days": _published_days(published),
                "views": _number(statistics.get("viewCount")),
                "likes": _number(statistics.get("likeCount")),
                "comments": _number(statistics.get("commentCount")),
                "privacy": status.get("privacyStatus", "unknown"),
                "thumbnail_keys": sorted((snippet.get("thumbnails") or {}).keys()),
                "thumbnail_present": bool(snippet.get("thumbnails")),
                "url": f"https://www.youtube.com/watch?v={video_id}",
            })
        ordered_views = sorted(item["views"] for item in videos)
        median_views = ordered_views[len(ordered_views) // 2] if ordered_views else 0
        for video in videos:
            video["recommendation"] = recommend_video(video, median_views)
        title_audit = analyze_titles(videos)
        total = channel.get("statistics", {})
        return {
            "ok": True,
            "channel": {
                "id": channel.get("id"), "title": channel.get("snippet", {}).get("title", "Ma chaîne"),
                "subscribers": _number(total.get("subscriberCount")), "views": _number(total.get("viewCount")),
                "video_count": _number(total.get("videoCount")),
            },
            "summary": {"listed": len(videos), "median_views": median_views,
                        "to_review": sum(v["recommendation"]["action"] == "revoir" for v in videos)},
            "title_audit": title_audit,
            "videos": videos,
        }
    except Exception as exc:
        return {"ok": False, "erreur": f"Lecture de la bibliothèque impossible : {exc}"}


def set_privacy(video_ids: list[str], privacy: str, account_id: str = "") -> dict[str, Any]:
    """Passe explicitement une sélection en privé/non répertorié/public."""
    if privacy not in {"private", "unlisted", "public"}:
        return {"ok": False, "erreur": "Visibilité invalide."}
    youtube, error = _youtube_client(account_id)
    if error:
        return {"ok": False, "erreur": error}
    changed, errors = [], []
    for video_id in video_ids:
        try:
            current = youtube.videos().list(part="status", id=video_id).execute().get("items", [])
            if not current:
                errors.append({"id": video_id, "erreur": "Vidéo introuvable ou non accessible"})
                continue
            status = current[0].get("status", {})
            status["privacyStatus"] = privacy
            youtube.videos().update(part="status", body={"id": video_id, "status": status}).execute()
            changed.append(video_id)
        except Exception as exc:
            errors.append({"id": video_id, "erreur": str(exc)})
    return {"ok": not errors, "changed": changed, "errors": errors}


def delete_videos(video_ids: list[str], account_id: str = "") -> dict[str, Any]:
    """Supprime seulement les identifiants explicitement sélectionnés."""
    youtube, error = _youtube_client(account_id)
    if error:
        return {"ok": False, "erreur": error}
    deleted, errors = [], []
    for video_id in video_ids:
        try:
            youtube.videos().delete(id=video_id).execute()
            deleted.append(video_id)
            try:
                from .project_library import record_deleted
                from .youtube_accounts import active_account_id
                record_deleted(account_id or active_account_id(), video_id)
            except Exception as exc:
                errors.append({'id':video_id,'erreur':f'Supprimée sur YouTube, classement local à reprendre : {exc}'})
        except Exception as exc:
            errors.append({"id": video_id, "erreur": str(exc)})
    return {"ok": not errors, "deleted": deleted, "errors": errors}


def update_titles(updates: list[dict[str, str]], account_id: str = "") -> dict[str, Any]:
    """Met à jour les titres explicitement validés, en préservant le reste."""
    youtube, error = _youtube_client(account_id)
    if error:
        return {"ok": False, "erreur": error}
    changed, errors = [], []
    for update in updates:
        video_id, title = str(update.get("id") or ""), str(update.get("title") or "").strip()
        if not video_id or not title or len(title) > 100:
            errors.append({"id": video_id, "erreur": "Titre invalide (1 à 100 caractères requis)."})
            continue
        try:
            current = youtube.videos().list(part="snippet", id=video_id).execute().get("items", [])
            if not current:
                errors.append({"id": video_id, "erreur": "Vidéo introuvable ou non accessible"})
                continue
            snippet = current[0].get("snippet", {})
            snippet["title"] = title
            youtube.videos().update(part="snippet", body={"id": video_id, "snippet": snippet}).execute()
            changed.append({"id": video_id, "title": title})
        except Exception as exc:
            errors.append({"id": video_id, "erreur": str(exc)})
    return {"ok": not errors, "changed": changed, "errors": errors}
