# -*- coding: utf-8 -*-
"""
channel_audit.py — Audit de chaine YouTube et analyse comparative

Ce module permet de :
1. Auditer sa propre chaine (via OAuth) ou n'importe quelle chaine (via API key)
2. Extraire les PATTERNS GAGNANTS : titres, durees, categories, cadence
3. Comparer sa chaine a d'autres chaines pour identifier les ecarts
4. Apprendre des anciennes videos qui ont bien marche
5. Generer des recommandations concretes a tester

Le resultat d'un audit est sauvegarde dans data/audits/ pour l'historique.
"""

import json
import csv
import io
import re
import sys
import math
import requests
from zoneinfo import ZoneInfo
from modules.network import get as http_get
from pathlib import Path
from datetime import datetime, timedelta
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

# Isolement des chemins (Phase 9) : DATA_DIR en mode installe, repli racine.
try:
    from core.paths import DATA_DIR, lire_config as _lire_config_centrale
    CONFIG_PATH = DATA_DIR / "config.json"
    AUDITS_DIR = DATA_DIR / "data" / "audits"
except Exception:
    _lire_config_centrale = None
    CONFIG_PATH = Path(__file__).parent.parent.parent / "config.json"
    AUDITS_DIR = Path(__file__).parent.parent.parent / "data" / "audits"


def log(msg):
    print(f"[AUDIT] {msg}")


def _lire_config():
    if _lire_config_centrale:
        return _lire_config_centrale()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}


def _api_key():
    config = _lire_config()
    return config.get("youtube_api_key") or None


def _duree_iso_a_secondes(duree_iso):
    """Convertit 'PT1H2M3S' en secondes (ou None si illisible)."""
    if not duree_iso:
        return None
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duree_iso)
    if not m:
        return None
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def _duree_affichage(secondes):
    if not secondes:
        return "?"
    m, s = divmod(int(secondes), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h{m:02d}"
    return f"{m}m{s:02d}"


def _formater_nombre(n):
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}k"
    return str(n)


# ---------------------------------------------------------------
# Identification de la chaine
# ---------------------------------------------------------------

def identifier_ma_chaine():
    """
    Retrouve l'ID de la chaine de l'utilisateur via OAuth.

    Returns:
        dict: {"ok": True, "channel_id": "...", "titre": "..."} ou {"ok": False, "erreur": "..."}
    """
    try:
        from modules.youtube_analyzer.youtube_upload import _get_access_token, statut_auth
        access_token = _get_access_token()
        if not access_token:
            # Ne pas faire croire que le compte n'a jamais été configuré :
            # Google peut révoquer un refresh token existant. L'interface doit
            # alors proposer une reconnexion du compte concerné, pas une
            # obscure commande Python.
            status = statut_auth()
            detail = str(status.get("message") or "Jeton OAuth indisponible")
            return {
                "ok": False,
                "erreur": f"Connexion YouTube à renouveler : {detail}. Ouvre Chaînes puis reconnecte le compte YouTube actif.",
                "oauth_status": status,
            }

        try:
            from googleapiclient.discovery import build
            from google.oauth2.credentials import Credentials
            credentials = Credentials(token=access_token)
            youtube = build("youtube", "v3", credentials=credentials)
            response = youtube.channels().list(part="id,snippet,statistics", mine=True).execute()
            if not response.get("items"):
                return {"ok": False, "erreur": "Aucune chaine associee a ce compte"}
            item = response["items"][0]
            return {
                "ok": True,
                "channel_id": item["id"],
                "titre": item.get("snippet", {}).get("title", ""),
                "abonnes": int(item.get("statistics", {}).get("subscriberCount", 0)),
                "vues_total": int(item.get("statistics", {}).get("viewCount", 0)),
                "videos_total": int(item.get("statistics", {}).get("videoCount", 0))
            }
        except ImportError:
            return {"ok": False, "erreur": "googleapiclient non installe"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Recuperation des donnees via API key
# ---------------------------------------------------------------

def _get_chaine(channel_id):
    cle = _api_key()
    if not cle:
        return None
    try:
        r = http_get("https://www.googleapis.com/youtube/v3/channels", params={
            "part": "snippet,statistics", "id": channel_id, "key": cle
        }, timeout=15)
        if r.status_code != 200:
            return None
        items = r.json().get("items", [])
        if not items:
            return None
        item = items[0]
        st = item.get("statistics", {})
        sn = item.get("snippet", {})
        return {
            "id": channel_id,
            "titre": sn.get("title", "?"),
            "description": sn.get("description", "")[:200],
            "thumbnail": sn.get("thumbnails", {}).get("medium", {}).get("url", ""),
            "abonnes": int(st.get("subscriberCount", 0)),
            "videos_total": int(st.get("videoCount", 0)),
            "vues_total": int(st.get("viewCount", 0)),
            "date_creation": sn.get("publishedAt", "")[:10]
        }
    except Exception as e:
        log(f"Erreur chaine {channel_id}: {e}")
        return None


def _chercher_id_chaine(nom):
    cle = _api_key()
    if not cle:
        return None
    try:
        r = http_get("https://www.googleapis.com/youtube/v3/search", params={
            "part": "snippet", "q": nom, "type": "channel", "maxResults": 1, "key": cle
        }, timeout=15)
        if r.status_code != 200:
            return None
        items = r.json().get("items", [])
        return items[0]["snippet"]["channelId"] if items else None
    except Exception:
        return None


def _get_videos_detail(ids):
    """Recupere les details publics et classe chaque video par format probable."""
    cle = _api_key()
    if not cle or not ids:
        return []
    resultats = []
    # API limite a 50 ids par requete
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        try:
            r = http_get("https://www.googleapis.com/youtube/v3/videos", params={
                "part": "statistics,snippet,contentDetails,liveStreamingDetails",
                "id": ",".join(batch), "key": cle
            }, timeout=15)
            if r.status_code != 200:
                continue
            for item in r.json().get("items", []):
                sn = item.get("snippet", {})
                st = item.get("statistics", {})
                vues = int(st.get("viewCount", 0))
                likes = int(st["likeCount"]) if st.get("likeCount") not in (None, "") else None
                commentaires = int(st["commentCount"]) if st.get("commentCount") not in (None, "") else None
                duree = _duree_iso_a_secondes(item.get("contentDetails", {}).get("duration", ""))
                live = item.get("liveStreamingDetails") or {}
                hashtags = " ".join([sn.get("title", ""), sn.get("description", ""),
                                     " ".join(sn.get("tags", []) or [])]).lower()
                format_video, confiance = _classify_video_format(
                    duree, is_live=bool(live or sn.get("liveBroadcastContent") in {"live", "upcoming"}),
                    shorts_marker="#shorts" in hashtags)
                resultats.append({
                    "id": item["id"],
                    "titre": sn.get("title", "?"),
                    "date_publication": sn.get("publishedAt", ""),
                    "duree_secondes": duree,
                    "format": format_video,
                    "confiance_format": confiance,
                    "vues": vues,
                    "likes": likes,
                    "commentaires": commentaires,
                    "tags": sn.get("tags", [])[:15],
                    "categorie": sn.get("categoryId", "?"),
                    "description": sn.get("description", "")[:500],
                    "engagement": (round((likes + commentaires) / max(vues, 1) * 100, 2)
                                   if likes is not None and commentaires is not None else None)
                })
                retrieved_at = datetime.now().astimezone().isoformat()
                for metric, unit in (("vues", "count"), ("likes", "count"),
                                     ("commentaires", "count"), ("duree_secondes", "seconds"),
                                     ("engagement", "percent")):
                    resultats[-1].setdefault("metric_meta", {})[metric] = {
                        "status": "available" if resultats[-1].get(metric) is not None else "unavailable",
                        "unit": unit, "period": {"type": "since_publication", "start": sn.get("publishedAt", ""),
                                                   "end": retrieved_at},
                        "source": "YouTube Data API v3", "retrieved_at": retrieved_at,
                        **({"reason": "La statistique n’est pas renvoyée pour cette vidéo."}
                           if resultats[-1].get(metric) is None else {})
                    }
        except Exception as e:
            log(f"Erreur detail videos: {e}")
    return resultats


YT_ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"


def _analytics_request(access_token, params):
    """Requête bornée vers YouTube Analytics API, sans exposer le jeton."""
    response = requests.get(
        "https://youtubeanalytics.googleapis.com/v2/reports",
        params=params,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=25,
    )
    if response.status_code >= 400:
        try:
            detail = response.json().get("error", {}).get("message") or response.reason
        except Exception:
            detail = response.reason
        raise RuntimeError(f"YouTube Analytics ({response.status_code}) : {detail}")
    return response.json()


def _report_rows(payload):
    headers = [item.get("name") for item in payload.get("columnHeaders", [])]
    rows = [dict(zip(headers, row)) for row in payload.get("rows", [])]
    # YouTube Analytics names its daily time dimension ``day``. Keep the
    # internal ``date`` key used by the age comparisons and audit UI.
    for row in rows:
        if "day" in row and "date" not in row:
            row["date"] = row["day"]
    return rows


def _parse_metric(row, key, convert=float):
    value = row.get(key) if isinstance(row, dict) else None
    if value in (None, ""):
        return None
    try:
        parsed = convert(float(value))
        return parsed if math.isfinite(float(parsed)) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _classify_video_format(duration_seconds, is_live=False, shorts_marker=False):
    """Public API lacks orientation; short-duration classification stays explicit as probable."""
    if is_live:
        return "live", "élevée"
    if duration_seconds is not None and duration_seconds <= 180:
        return "shorts", "élevée" if shorts_marker else "probable (durée ≤ 3 min; orientation non exposée par l’API publique)"
    return "longue", "élevée"


def _equal_age_video_metrics(published, daily_rows, latest_processed, windows=(1, 2, 7, 28)):
    """Sum daily rows inside fixed post-publication windows only when fully observed."""
    if not published or not latest_processed or not daily_rows:
        return {}
    observed_age = (latest_processed - published).days
    result = {}
    for days in windows:
        if observed_age < days - 1 or observed_age > 365:
            continue
        view_values, minute_values = [], []
        for row in daily_rows or []:
            day = _date_only(row.get("date"))
            age = (day - published).days if day else None
            if age is not None and 0 <= age < days:
                view_values.append(_parse_metric(row, "views", int))
                minute_values.append(_parse_metric(row, "estimatedMinutesWatched"))
        views = int(sum(view_values)) if view_values and all(v is not None for v in view_values) else None
        hours = round(sum(minute_values) / 60, 2) if minute_values and all(v is not None for v in minute_values) else None
        result[days] = {"vues": views, "heures_regardees": hours,
                        "data_through": latest_processed.isoformat(), "days_observed": len(view_values),
                        "status": "available" if views is not None or hours is not None else "metric_missing"}
    return result


def _date_only(value):
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00")).date()
    except (TypeError, ValueError):
        return None


def _analytics_today():
    """YouTube Analytics daily reports use the channel reporting timezone (Pacific)."""
    try:
        return datetime.now(ZoneInfo("America/Los_Angeles")).date()
    except Exception:
        return datetime.utcnow().date()


def _analytics_window(period="28j", start_date=None, end_date=None, today=None):
    """Resolve explicit daily Analytics ranges; never pretend these are rolling hours."""
    today = today or _analytics_today()
    period = str(period or "28j").lower()
    if period in {"personnalisee", "custom"}:
        start, end = _date_only(start_date), _date_only(end_date)
        if not start or not end or start > end:
            raise ValueError("La période personnalisée exige des dates valides et un début antérieur à la fin.")
        if start > today:
            raise ValueError("La date de début ne peut pas être dans le futur.")
        if (end - start).days > 364:
            raise ValueError("La période personnalisée est limitée à 365 jours.")
        return start, min(end, today), "personnalisee"
    if period in {"tout", "all", "toute"}:
        return today - timedelta(days=364), today, "depuis_publication"
    days = {"24h": 1, "24": 1, "48h": 2, "48": 2, "7j": 7, "28j": 28}.get(period, 28)
    # The Analytics API is day-granular; 24h/48h mean the most recent one/two
    # processed calendar days, not rolling hour windows.
    return today - timedelta(days=days - 1), today, f"{days}_jours_calendaires"


def _formats_summary(videos):
    result = {}
    for name, label in (("shorts", "Shorts"), ("longue", "Vidéos longues"), ("live", "Lives")):
        group = [v for v in videos if v.get("format") == name]
        with_analytics = [v for v in group if v.get("heures_regardees") is not None]
        result[name] = {
            "label": label, "count": len(group),
            "vues": sum(v.get("vues", 0) for v in group),
            "heures_regardees": (round(sum(v.get("heures_regardees", 0) or 0 for v in with_analytics), 2)
                                  if with_analytics else None),
            "meilleures_vues": sorted(group, key=lambda v: v.get("vues", 0), reverse=True)[:5],
            "videos": group,
        }
    return result


def _summarize_retention_curve(rows, duration_seconds, period, retrieved_at=None):
    """Keep YouTube's per-segment playback ratio distinct from audience retention."""
    retrieved_at = retrieved_at or datetime.now().astimezone().isoformat()
    duration = int(duration_seconds or 0)
    curve, anomalies = [], []
    for row in rows or []:
        try:
            fraction = float(row.get("elapsedVideoTimeRatio"))
            watch = float(row.get("audienceWatchRatio"))
            relative = row.get("relativeRetentionPerformance")
            relative = float(relative) if relative not in (None, "") else None
        except (TypeError, ValueError):
            anomalies.append("non_numeric_point")
            continue
        if not all(math.isfinite(x) for x in (fraction, watch)) or (relative is not None and not math.isfinite(relative)):
            anomalies.append("non_finite_point")
            continue
        if not 0 <= fraction <= 1 or watch < 0:
            anomalies.append("out_of_range_point")
            continue
        curve.append({"fraction": fraction, "watch_ratio": watch, "relative": relative})
        if watch > 1:
            anomalies.append("rewatch_possible")
    curve.sort(key=lambda item: item["fraction"])
    if len({point["fraction"] for point in curve}) != len(curve):
        anomalies.append("duplicate_segment_positions")
    retention, point_meta = {}, {}
    for seconds in (30, 60, 180, 300):
        if duration < seconds or not curve:
            retention[str(seconds)] = None
            point_meta[str(seconds)] = {"status": "unavailable", "reason": "Durée insuffisante ou courbe absente."}
            continue
        fraction = seconds / duration
        point = min(curve, key=lambda p: abs(p["fraction"] - fraction))
        sampled_seconds = point["fraction"] * duration
        retention[str(seconds)] = round(point["watch_ratio"] * 100, 1)
        point_meta[str(seconds)] = {"status": "available", "requested_seconds": seconds,
            "sampled_fraction": point["fraction"], "sampled_seconds": round(sampled_seconds, 2),
            "offset_seconds": round(abs(sampled_seconds-seconds), 2), "unit": "segment_playback_ratio_percent",
            "source": "YouTube Analytics API audienceWatchRatio", "period": period,
            "retrieved_at": retrieved_at}
    positions = [point_meta.get(str(seconds), {}).get("sampled_fraction") for seconds in (30,60,180,300)]
    duplicates = len([x for x in positions if x is not None]) != len(set(x for x in positions if x is not None))
    if duplicates:
        anomalies.append("multiple_targets_share_segment")
    return {"curve": curve, "points": retention, "point_meta": point_meta,
            "status": "resolution_limited" if duplicates else "available" if curve else "unavailable",
            "anomalies": sorted(set(anomalies))}


def _reporting_reach_28j(access_token, video_ids, start_date, end_date=None):
    """Charge les impressions/CTR via le rapport quotidien officiel Reporting API.

    Les rapports Reach de chaîne sont des rapports bulk et non des requêtes
    ciblées Analytics. YouTube les génère de façon asynchrone; aucune heure
    fixe n'est garantie.
    """
    api = "https://youtubereporting.googleapis.com/v1"
    headers = {"Authorization": f"Bearer {access_token}"}
    jobs = []
    page = None
    while True:
        params = {"pageSize": 100}
        if page:
            params["pageToken"] = page
        response = requests.get(f"{api}/jobs", params=params, headers=headers, timeout=20)
        if response.status_code >= 400:
            raise RuntimeError(f"Reporting jobs ({response.status_code}) : {response.text[:300]}")
        payload = response.json()
        jobs.extend(payload.get("jobs", []))
        page = payload.get("nextPageToken")
        if not page:
            break
    job = next((item for item in jobs if item.get("reportTypeId") == "channel_reach_basic_a1"), None)
    job_started = False
    if not job:
        response = requests.post(f"{api}/jobs", json={
            "reportTypeId": "channel_reach_basic_a1",
            "name": "Studio IA - impressions et CTR des miniatures",
        }, headers={**headers, "Content-Type": "application/json"}, timeout=20)
        if response.status_code == 409:
            # Une autre instance a pu créer le même job au même moment.
            response = requests.get(f"{api}/jobs", params={"pageSize": 100}, headers=headers, timeout=20)
            if response.status_code >= 400:
                raise RuntimeError(f"Liste du rapport CTR ({response.status_code}) : {response.text[:300]}")
            job = next((item for item in response.json().get("jobs", [])
                        if item.get("reportTypeId") == "channel_reach_basic_a1"), None)
            if not job:
                raise RuntimeError("YouTube indique que le rapport existe déjà, mais ne le retourne pas encore.")
        elif response.status_code >= 400:
            raise RuntimeError(f"Création du rapport CTR ({response.status_code}) : {response.text[:300]}")
        else:
            job = response.json()
            job_started = True

    reports = []
    page = None
    while True:
        params = {"jobId": job["id"], "pageSize": 100}
        if page:
            params["pageToken"] = page
        response = requests.get(f"{api}/jobs/{job['id']}/reports", params=params, headers=headers, timeout=20)
        if response.status_code >= 400:
            raise RuntimeError(f"Rapports CTR ({response.status_code}) : {response.text[:300]}")
        payload = response.json()
        reports.extend(payload.get("reports", []))
        page = payload.get("nextPageToken")
        if not page:
            break

    ids = set(map(str, video_ids))
    impressions = {}
    weighted_ctr = {}
    report_days = []
    rows_read = 0
    lower_bound = start_date.isoformat()
    for report in reports:
        # Le rapport est quotidien et conserve un historique limité par YouTube.
        report_day = str(report.get("startTime", ""))[:10]
        if report_day and (report_day < lower_bound or (end_date and report_day > end_date.isoformat())):
            continue
        if report_day:
            report_days.append(report_day)
        response = requests.get(report.get("downloadUrl", ""), headers={
            **headers, "Accept-Encoding": "gzip"
        }, timeout=45)
        if response.status_code >= 400:
            continue
        try:
            reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")))
            for row in reader:
                rows_read += 1
                video_id = str(row.get("video_id", ""))
                if video_id not in ids:
                    continue
                count = int(float(row.get("video_thumbnail_impressions") or 0))
                ctr = float(row.get("video_thumbnail_impressions_ctr") or 0)
                impressions[video_id] = impressions.get(video_id, 0) + count
                weighted_ctr[video_id] = weighted_ctr.get(video_id, 0.0) + (ctr * count)
        except (UnicodeDecodeError, csv.Error, ValueError):
            continue
    return {
        "impressions": impressions,
        "ctr": {key: (weighted_ctr[key] / impressions[key]) for key in impressions if impressions[key]},
        "job_started": job_started,
        "report_count": len(reports),
        "latest_report_day": max(report_days) if report_days else None,
        "rows_read": rows_read,
    }


def _enrichir_avec_youtube_analytics(videos, channel_id, periode="28j", date_debut=None, date_fin=None):
    """Ajoute métriques privées si le compte actif a accordé le scope Analytics."""
    status = {"available": False, "reason": "authorization_required", "message":
              "Reconnecte le compte YouTube actif pour autoriser la lecture des statistiques Analytics."}
    if not videos:
        return {"status": status, "formats": {}, "comparison_age": {}, "channel_progress": []}
    try:
        from modules.youtube_analyzer.youtube_upload import _get_access_token, _token_path
        access_token = _get_access_token()
        if not access_token:
            status.update(reason="oauth_unavailable", message="Le compte YouTube actif doit être reconnecté.")
            return {"status": status, "formats": _formats_summary(videos), "comparison_age": {}, "channel_progress": []}
        token = json.loads(_token_path().read_text(encoding="utf-8"))
        scopes = set(token.get("scopes") or [])
        if YT_ANALYTICS_SCOPE not in scopes:
            return {"status": status, "formats": _formats_summary(videos), "comparison_age": {}, "channel_progress": []}
    except Exception as exc:
        status.update(reason="oauth_unavailable", message=f"Connexion Analytics indisponible : {exc}")
        return {"status": status, "formats": _formats_summary(videos), "comparison_age": {}, "channel_progress": []}

    today = _analytics_today()
    try:
        selected_start, selected_end, selected_period = _analytics_window(
            periode, date_debut, date_fin, today=today)
    except ValueError as exc:
        status.update(reason="invalid_period", message=str(exc))
        return {"status": status, "formats": _formats_summary(videos), "comparison_age": {}, "channel_progress": []}
    recent_start = today - timedelta(days=27)
    videos = sorted(videos, key=lambda v: v.get("date_publication", ""), reverse=True)
    video_ids = [str(v["id"]) for v in videos if v.get("id")]
    if not video_ids:
        return {"status": status, "formats": _formats_summary(videos), "comparison_age": {}, "channel_progress": []}
    start_dates = [_date_only(v.get("date_publication")) for v in videos]
    valid_dates = [d for d in start_dates if d]
    earliest = max(min(valid_dates) if valid_dates else recent_start, today - timedelta(days=365))
    start_date = earliest.isoformat()
    end_date = today.isoformat()
    video_filter = "video==" + ",".join(video_ids[:500])
    base = {"ids": "channel==MINE", "startDate": start_date, "endDate": end_date}
    base_recent = {**base, "startDate": selected_start.isoformat(),
                   "endDate": min(selected_end, today).isoformat()}
    period_meta = {"key": selected_period, "start": base_recent["startDate"],
                   "end": base_recent["endDate"], "granularity": "day",
                   "requested": periode, "source": "YouTube Analytics API"}
    try:
        performance = _report_rows(_analytics_request(access_token, {
            **base_recent, "dimensions": "video",
            "metrics": "views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,likes,comments",
            "filters": video_filter,
        }))
        returned_video_ids = set()
        for row in performance:
            video = next((v for v in videos if str(v["id"]) == str(row.get("video"))), None)
            if video:
                returned_video_ids.add(str(video["id"]))
                video.update({
                    "vues_analytics_periode": _parse_metric(row, "views", int),
                    "heures_regardees": (round(_parse_metric(row, "estimatedMinutesWatched") / 60, 2) if _parse_metric(row, "estimatedMinutesWatched") is not None else None),
                    "vues_engagees": _parse_metric(row, "engagedViews", int),
                    "duree_moyenne_vue_sec": _parse_metric(row, "averageViewDuration", lambda x: round(x, 1)),
                    "pourcentage_moyen_vu": _parse_metric(row, "averageViewPercentage", lambda x: round(x, 1)),
                    "abonnements_gagnes": _parse_metric(row, "subscribersGained", int),
                    "likes_analytics": _parse_metric(row, "likes", int),
                    "commentaires_analytics": _parse_metric(row, "comments", int),
                })
                engagement_parts=(video["likes_analytics"],video["commentaires_analytics"],video["vues_analytics_periode"])
                video["engagement_analytics_28j"] = (round((engagement_parts[0]+engagement_parts[1]) / max(1,engagement_parts[2])*100,2) if all(x is not None for x in engagement_parts) else None)
                video["engagement_analytics_periode"] = video["engagement_analytics_28j"]
                for metric in ("vues_analytics_periode", "heures_regardees", "vues_engagees",
                               "duree_moyenne_vue_sec", "pourcentage_moyen_vu", "abonnements_gagnes",
                               "likes_analytics", "commentaires_analytics", "engagement_analytics_28j"):
                    video.setdefault("metric_meta", {})[metric] = {
                        "status": "available" if video.get(metric) is not None else "not_returned_in_row", "unit": "hours" if metric == "heures_regardees" else "percent" if "pourcentage" in metric or "engagement" in metric else "seconds" if "sec" in metric else "count",
                        "period": period_meta, "source": "YouTube Analytics API", "retrieved_at": datetime.now().astimezone().isoformat()
                    }
        # A successful report can omit a video because no row was returned.
        # Omission alone is not evidence of a measured zero.
        for video in videos:
            if str(video.get("id")) not in returned_video_ids:
                video["metric_meta"] = video.get("metric_meta") or {}
                for metric in ("vues_analytics_periode", "heures_regardees", "vues_engagees",
                               "duree_moyenne_vue_sec", "pourcentage_moyen_vu", "abonnements_gagnes",
                               "likes_analytics", "commentaires_analytics", "engagement_analytics_28j"):
                    video[metric] = None
                    video["metric_meta"][metric] = {
                        "status": "not_returned", "unit": "unknown", "period": period_meta,
                        "source": "YouTube Analytics API", "retrieved_at": datetime.now().astimezone().isoformat(),
                        "reason": "Aucune ligne renvoyée pour cette vidéo; cela ne prouve pas une valeur égale à zéro."
                    }
        status["period"] = period_meta
    except Exception as exc:
        status.update(reason="analytics_query_failed", message=str(exc))
        return {"status": status, "formats": _formats_summary(videos), "comparison_age": {}, "channel_progress": []}

    # Les impressions/CTR de chaîne sont fournis par le rapport quotidien
    # bulk YouTube Reporting, distinct des rapports Analytics ciblés.
    try:
        reach = _reporting_reach_28j(access_token, video_ids[:500], selected_start,
                                     selected_end if selected_end < today else today)
        status["reach_report"] = {"source": "YouTube Reporting API channel_reach_basic_a1",
            "reports_seen": reach["report_count"], "latest_report_day": reach["latest_report_day"],
            "videos_with_impressions": len(reach["impressions"]), "download_rows": reach["rows_read"],
            "retrieved_at": datetime.now().astimezone().isoformat()}
        for video in videos:
            key = str(video.get("id"))
            if key in reach["impressions"]:
                video["impressions"] = reach["impressions"][key]
                video["ctr"] = round(reach["ctr"][key] * 100, 2) if key in reach["ctr"] else None
                video["metric_meta"] = video.get("metric_meta") or {}
                video["metric_meta"]["impressions"] = {"status": "available" if reach["impressions"][key] > 0 else "no_impressions", "unit": "count", "period": period_meta, "source": "YouTube Reporting API channel_reach_basic_a1", "retrieved_at": datetime.now().astimezone().isoformat()}
                video["metric_meta"]["ctr"] = {"status": "available" if video["ctr"] is not None else "no_impressions", "unit": "percent", "period": period_meta, "source": "YouTube Reporting API channel_reach_basic_a1", "retrieved_at": datetime.now().astimezone().isoformat()}
            else:
                video["impressions"] = None
                video["ctr"] = None
                video["metric_meta"] = video.get("metric_meta") or {}
                for metric, unit in (("impressions", "count"), ("ctr", "percent")):
                    video["metric_meta"][metric] = {"status": "pending_or_not_in_report", "unit": unit, "period": period_meta, "source": "YouTube Reporting API channel_reach_basic_a1", "retrieved_at": datetime.now().astimezone().isoformat(), "reason": "Aucune ligne disponible pour cette vidéo et cette période."}
        if reach["job_started"]:
            status["reach_message"] = "Rapport quotidien CTR activé. Les rapports sont asynchrones et leur disponibilité varie; les dates les plus récentes peuvent manquer. Relance l’audit pour actualiser."
        elif not reach["report_count"]:
            status["reach_message"] = "Rapport CTR planifié, mais aucun rapport quotidien n'est encore disponible. YouTube ne garantit pas une heure précise de génération; les données restent en attente."
    except Exception as exc:
        status["reach_message"] = f"Impressions/CTR indisponibles via YouTube Reporting : {exc}"

    # Données quotidiennes : comparaison à âge comparable, sans comparer les
    # vues cumulées d'une vidéo ancienne à celles d'une vidéo récente.
    daily_by_video = {}
    try:
        daily = _report_rows(_analytics_request(access_token, {
            **base, "dimensions": "video,day",
            "metrics": "views,engagedViews,estimatedMinutesWatched",
            "filters": video_filter,
        }))
        for row in daily:
            daily_by_video.setdefault(str(row.get("video")), []).append(row)
    except Exception as exc:
        status["daily_message"] = str(exc)

    windows = (1, 2, 7, 28)
    age_results = {
        format_name: {str(days): {"videos": [], "moyenne_vues": None, "moyenne_heures": None}
                      for days in windows}
        for format_name in ("shorts", "longue", "live")
    }
    processed_days = [_date_only(row.get("date")) for rows in daily_by_video.values() for row in rows]
    latest_processed = max((d for d in processed_days if d), default=None)
    status["daily_data"] = {"source": "YouTube Analytics API", "rows": sum(map(len, daily_by_video.values())),
        "days": len({d for d in processed_days if d}),
        "first_day": min((d for d in processed_days if d), default=None).isoformat() if any(processed_days) else None,
        "latest_day": latest_processed.isoformat() if latest_processed else None,
        "retrieved_at": datetime.now().astimezone().isoformat()}
    for video in videos:
        published = _date_only(video.get("date_publication"))
        rows = daily_by_video.get(str(video["id"]), [])
        last7_start = (latest_processed - timedelta(days=6)) if latest_processed else None
        last7 = [row for row in rows if _date_only(row.get("date")) and last7_start and _date_only(row.get("date")) >= last7_start]
        watched7 = sum(float(row.get("estimatedMinutesWatched") or 0) for row in last7)
        views7 = sum(int(float(row.get("views") or 0)) for row in last7)
        try:
            published_at = datetime.fromisoformat(str(video.get("date_publication") or "").replace("Z", "+00:00"))
            now_at = datetime.now(published_at.tzinfo) if published_at.tzinfo else datetime.now()
            elapsed_hours = max(1.0, (now_at - published_at).total_seconds() / 3600)
        except (TypeError, ValueError):
            elapsed_hours = 1.0
        elapsed_days = max(1.0, elapsed_hours / 24)
        observed_days_7 = max(1, min(7, (latest_processed - published).days + 1)) if published and latest_processed else None
        video["vues_par_heure_depuis_publication"] = round(int(video.get("vues") or 0) / elapsed_hours, 3) if elapsed_hours else None
        video["heures_regardees_par_jour_depuis_publication"] = (round(float(video["heures_regardees"]) / elapsed_days, 2) if video.get("heures_regardees") is not None else None)
        video["vues_par_heure_7j"] = round(views7 / (observed_days_7 * 24), 3) if observed_days_7 else None
        video["heures_regardees_par_jour_7j"] = round(watched7 / 60 / observed_days_7, 2) if observed_days_7 else None
        video["analytics_period"] = period_meta
        video["analytics_last_processed_day"] = latest_processed.isoformat() if latest_processed else None
        for days, observed in _equal_age_video_metrics(published, rows, latest_processed, windows).items():
            metric_retrieved_at = datetime.now().astimezone().isoformat()
            item = {"id": video["id"], "titre": video["titre"], **observed,
                "metric_meta": {
                    "vues": {"status": "available" if observed.get("vues") is not None else "not_returned_in_window", "unit": "count", "period": {"age_days": days, "publication_date": video.get("date_publication")}, "source": "YouTube Analytics API daily rows", "retrieved_at": metric_retrieved_at},
                    "heures_regardees": {"status": "available" if observed.get("heures_regardees") is not None else "not_returned_in_window", "unit": "hours", "period": {"age_days": days, "publication_date": video.get("date_publication")}, "source": "YouTube Analytics API daily rows", "retrieved_at": metric_retrieved_at}}
                }
            age_results[video.get("format", "longue")][str(days)]["videos"].append(item)
    for format_results in age_results.values():
        for result in format_results.values():
            rows = result["videos"]
            known_views = [v["vues"] for v in rows if v.get("vues") is not None]
            known_hours = [v["heures_regardees"] for v in rows if v.get("heures_regardees") is not None]
            result["moyenne_vues"] = round(sum(known_views) / len(known_views), 1) if known_views else None
            result["moyenne_heures"] = round(sum(known_hours) / len(known_hours), 2) if known_hours else None
            result["status"] = "available" if known_views or known_hours else "no_metric_rows"
            result["latest_processed_day"] = latest_processed.isoformat() if latest_processed else None

    # Courbe détaillée : le rapport de fidélisation exige un seul ID par appel.
    # On limite aux deux vidéos les plus récentes de chaque format.
    retention_videos = []
    for format_name in ("shorts", "longue", "live"):
        retention_videos.extend([v for v in videos if v.get("format") == format_name][:2])
    for video in retention_videos[:6]:
        published = _date_only(video.get("date_publication")) or recent_start
        retention_start = max(published, today - timedelta(days=365)).isoformat()
        try:
            rows = _report_rows(_analytics_request(access_token, {
                **base, "startDate": retention_start, "dimensions": "elapsedVideoTimeRatio",
                "metrics": "audienceWatchRatio,relativeRetentionPerformance",
                "filters": "video==" + str(video["id"]),
            }))
            retention_data = _summarize_retention_curve(rows, video.get("duree_secondes"),
                {"start": retention_start, "end": end_date, "granularity": "video_segment"})
            curve = retention_data["curve"]
            video["retention_curve"] = curve
            video["retention_points"] = retention_data["points"]
            video["retention_point_meta"] = retention_data["point_meta"]
            video["retention_data_status"] = retention_data["status"]
            video["retention_anomalies"] = retention_data["anomalies"]
            video["retention_note"] = "Ratio de lectures par segment YouTube (pas la part exacte des personnes encore présentes); peut dépasser 100 % si un segment est rejoué. Les points affichés utilisent le segment disponible le plus proche."
        except Exception as exc:
            video["retention_error"] = str(exc)

    # Diagnostic CTR/rétention = pistes à vérifier, jamais une causalité établie.
    for video in videos:
        ctr, avg = video.get("ctr"), video.get("pourcentage_moyen_vu")
        impressions = video.get("impressions")
        video["diagnostic_hypothese"] = None
        video["diagnostic_levels"] = {
            "observed": {"title": "Constat vérifié", "views_lifetime": video.get("vues"),
                         "period": period_meta, "source": "YouTube Data API + Analytics API"},
            "hypothesis": None,
            "blocked_reason": None,
        }
        if ctr is None or avg is None or impressions is None or impressions < 100:
            missing = [name for name, val in (("CTR", ctr), ("impressions", impressions), ("durée moyenne de visionnage", avg)) if val is None]
            reason = ("Mesures manquantes : " + ", ".join(missing) + "." if missing else "Moins de 100 impressions : échantillon faible.")
            video["diagnostic_levels"]["blocked_reason"] = reason
            video["diagnostic_hypothese"] = reason
        else:
            seuil_fort, seuil_faible = {
                "shorts": (70, 40), "longue": (40, 20), "live": (30, 15)
            }.get(video.get("format"), (40, 20))
            if ctr < 3 and avg >= seuil_fort:
                video["diagnostic_hypothese"] = "CTR bas avec visionnage moyen soutenu : tester titre/miniature; hypothèse à confirmer."
            elif ctr >= 5 and avg < seuil_faible:
                video["diagnostic_hypothese"] = "CTR élevé avec visionnage moyen faible : vérifier l’écart entre promesse et contenu; hypothèse."
            elif ctr < 3 and avg < seuil_faible:
                video["diagnostic_hypothese"] = "CTR et visionnage moyens bas : examiner présentation et contenu; hypothèse."
            elif ctr >= 5 and avg >= seuil_fort:
                video["diagnostic_hypothese"] = "Signaux encourageants; vérifier aussi impressions, sources de trafic et taille de l’échantillon."
            else:
                video["diagnostic_hypothese"] = "Résultat intermédiaire : comparer aux vidéos du même format et du même âge."
            video["diagnostic_levels"]["hypothesis"] = video["diagnostic_hypothese"]

    channel_progress = []
    try:
        channel_progress = _report_rows(_analytics_request(access_token, {
            "ids": "channel==MINE", "startDate": (today - timedelta(days=27)).isoformat(),
            "endDate": end_date, "dimensions": "day",
            "metrics": "views,engagedViews,estimatedMinutesWatched,subscribersGained",
        }))
        progress_retrieved_at = datetime.now().astimezone().isoformat()
        for row in channel_progress:
            for metric, unit in (("views", "count"), ("engagedViews", "count"),
                                 ("estimatedMinutesWatched", "minutes"), ("subscribersGained", "count")):
                present = _parse_metric(row, metric) is not None
                row.setdefault("metric_meta", {})[metric] = {
                    "status": "available" if present else "not_returned_in_row", "unit": unit,
                    "period": {"start": row.get("date"), "end": row.get("date"), "granularity": "day"},
                    "source": "YouTube Analytics API", "retrieved_at": progress_retrieved_at,
                }
    except Exception as exc:
        status["channel_progress_message"] = str(exc)

    status.update(available=True, reason="ok", message=f"Statistiques Analytics chargées pour {period_meta['start']}–{period_meta['end']} (grain quotidien). Les vues publiques du tableau restent cumulées depuis publication. Impressions/CTR proviennent d’un rapport Reporting asynchrone.")
    warnings = [status[key] for key in ("reach_message", "daily_message", "channel_progress_message") if status.get(key)]
    if warnings:
        status["message"] += " Certaines métriques sont restées indisponibles : " + " | ".join(warnings)
    formats = _formats_summary(videos)
    for group in formats.values():
        group["period"] = period_meta
    experiences = []
    for name, label in (("shorts", "Shorts"), ("longue", "Vidéos longues"), ("live", "Lives")):
        group = [v for v in videos if v.get("format") == name and v.get("ctr") is not None
                 and v.get("pourcentage_moyen_vu") is not None and v.get("impressions", 0) >= 100]
        if not group:
            continue
        strong, weak = {"shorts": (70, 40), "longue": (40, 20), "live": (30, 15)}[name]
        low_click_good_watch = [v for v in group if v["ctr"] < 3 and v["pourcentage_moyen_vu"] >= strong]
        high_click_weak_watch = [v for v in group if v["ctr"] >= 5 and v["pourcentage_moyen_vu"] < weak]
        low_both = [v for v in group if v["ctr"] < 3 and v["pourcentage_moyen_vu"] < weak]
        good_both = [v for v in group if v["ctr"] >= 5 and v["pourcentage_moyen_vu"] >= strong]
        if low_click_good_watch:
            v = min(low_click_good_watch, key=lambda item: item["ctr"])
            kind = "Tester le titre et la miniature"
            detail = (f"{v['titre']} : CTR {v['ctr']} % avec {v['pourcentage_moyen_vu']} % de visionnage moyen. "
                      "Hypothèse : la présentation mérite un essai. Pour les trois prochaines vidéos comparables, teste une seule variante à la fois.")
        elif high_click_weak_watch:
            v = max(high_click_weak_watch, key=lambda item: item["ctr"])
            kind = "Vérifier l’ouverture et la promesse"
            detail = (f"{v['titre']} : CTR {v['ctr']} % et {v['pourcentage_moyen_vu']} % de visionnage moyen. "
                      "Hypothèse : vérifier si les premières secondes répondent à la promesse du titre/miniature.")
        elif low_both:
            v = min(low_both, key=lambda item: item["ctr"] + item["pourcentage_moyen_vu"] / 10)
            kind = "Tester séparément présentation et contenu"
            detail = (f"{v['titre']} : CTR {v['ctr']} % et {v['pourcentage_moyen_vu']} % de visionnage moyen. "
                      "Hypothèse : essayer une nouvelle présentation, puis examiner l’introduction si le signal persiste.")
        elif good_both:
            v = max(good_both, key=lambda item: item["ctr"] + item["pourcentage_moyen_vu"] / 10)
            kind = "Documenter les éléments qui semblent fonctionner"
            detail = (f"{v['titre']} : CTR {v['ctr']} % et {v['pourcentage_moyen_vu']} % de visionnage moyen. "
                      "Garde la structure comme référence et teste un nouvel angle; les données ne prouvent pas quel élément a causé le résultat.")
        else:
            continue
        experiences.append({"format": name, "video_id": v["id"], "titre_video": v["titre"],
                            "titre": f"{label} · {kind}", "priorite": "moyenne", "detail": detail})
    return {"status": status, "period": period_meta, "formats": formats, "comparison_age": age_results,
            "channel_progress": channel_progress, "experiences": experiences}


def _vider_videos_recentes(channel_id, max_results=50):
    """Liste les IDs des vidéos récentes avec pagination YouTube.

    ``max_results`` peut dépasser 50 : l'API est alors parcourue page par
    page, ce qui permet à l'apprentissage d'inclure l'historique complet.
    """
    cle = _api_key()
    if not cle:
        return []
    try:
        ids, token = [], None
        limite = max(1, int(max_results or 50))
        while len(ids) < limite:
            params = {"part": "snippet", "channelId": channel_id, "order": "date",
                      "maxResults": min(50, limite - len(ids)), "type": "video", "key": cle}
            if token:
                params["pageToken"] = token
            r = http_get("https://www.googleapis.com/youtube/v3/search", params=params, timeout=15)
            if r.status_code != 200:
                break
            payload = r.json()
            ids.extend(item["id"]["videoId"] for item in payload.get("items", [])
                       if item.get("id", {}).get("videoId"))
            token = payload.get("nextPageToken")
            if not token or not payload.get("items"):
                break
        return ids[:limite]
    except Exception:
        return []


def _vider_top_videos(channel_id, max_results=10):
    """Liste les IDs des videos les plus vues de tous les temps."""
    cle = _api_key()
    if not cle:
        return []
    try:
        r = http_get("https://www.googleapis.com/youtube/v3/search", params={
            "part": "snippet", "channelId": channel_id, "order": "viewCount",
            "maxResults": max_results, "type": "video", "key": cle
        }, timeout=15)
        if r.status_code != 200:
            return []
        return [item["id"]["videoId"] for item in r.json().get("items", [])
                if item.get("id", {}).get("videoId")]
    except Exception:
        return []


# ---------------------------------------------------------------
# Analyse des patterns
# ---------------------------------------------------------------

MOTS_VIDE_STRIP = {
    "la", "le", "les", "de", "des", "du", "un", "une", "et", "ou", "au",
    "aux", "en", "pour", "que", "qui", "dans", "avec", "sur", "ce", "cette",
    "ces", "sa", "son", "ses", "ma", "mon", "mes", "ton", "ta", "tes",
    "the", "a", "an", "of", "to", "in", "for", "and", "on", "with", "is",
    "vs", "par", "ne", "pas", "plus", "moins", "se", "s'", "j'", "l'", "d'",
    "pourquoi", "comment", "quand", "est", "sont", "il", "elle", "ils",
    "priere", "priere", "the", "to", "i", "you", "we", "it"
}


def _mots_titre(titre):
    """Extrait les mots significatifs d'un titre."""
    t = titre.lower().replace("'", " ").replace("-", " ")
    t = re.sub(r"[^a-z0-9àâäéèêëîïôöùûüç ]", "", t)
    mots = [m for m in t.split() if len(m) > 3 and m not in MOTS_VIDE_STRIP]
    return mots


def extraire_patterns(videos):
    """
    Analyse les videos pour en extraire les patterns gagnants.

    Compare le tiers superieur (par vues) au tiers inferieur.
    """
    if len(videos) < 4:
        return {
            "motifs_gagnants": [],
            "duree_optimale": None,
            "titre_longueur_moyenne": None,
            "cadence_jours": None,
            "engagement_moyen": (round(sum(float(v["engagement"]) for v in videos if v.get("engagement") is not None) / len([v for v in videos if v.get("engagement") is not None]), 2) if any(v.get("engagement") is not None for v in videos) else None),
            "vues_moyennes": round(sum(int(v.get("vues") or 0) for v in videos) / max(1, len(videos)), 1),
            "nb_videos": len(videos)
        }

    videos_triees = sorted(videos, key=lambda v: v["vues"], reverse=True)
    n_tier = max(1, len(videos_triees) // 3)
    top = videos_triees[:n_tier]
    bas = videos_triees[-n_tier:]

    # Mots les plus frequents dans les titres du top
    compteur_top = Counter()
    compteur_bas = Counter()
    for v in top:
        compteur_top.update(_mots_titre(v["titre"]))
    for v in bas:
        compteur_bas.update(_mots_titre(v["titre"]))

    motifs = []
    for mot, freq in compteur_top.most_common(10):
        if freq >= 2 and compteur_bas.get(mot, 0) <= freq - 1:
            motifs.append({"mot": mot, "frequence_top": freq, "frequence_bas": compteur_bas.get(mot, 0)})

    # Duree moyenne top vs bas
    durees_top = [v["duree_secondes"] for v in top if v.get("duree_secondes")]
    durees_bas = [v["duree_secondes"] for v in bas if v.get("duree_secondes")]
    duree_top = sum(durees_top) / len(durees_top) if durees_top else None
    duree_bas = sum(durees_bas) / len(durees_bas) if durees_bas else None

    # Cadence de publication (jours entre videos)
    dates = sorted([v["date_publication"] for v in videos if v.get("date_publication")])
    cadence = None
    if len(dates) > 1:
        ecarts = []
        for i in range(1, len(dates)):
            try:
                d1 = datetime.fromisoformat(dates[i - 1].replace("Z", "+00:00"))
                d2 = datetime.fromisoformat(dates[i].replace("Z", "+00:00"))
                ecarts.append((d2 - d1).days)
            except:
                pass
        if ecarts:
            cadence = round(sum(ecarts) / len(ecarts), 1)

    return {
        "motifs_gagnants": motifs,
        "duree_top": round(duree_top / 60, 1) if duree_top else None,
        "duree_bas": round(duree_bas / 60, 1) if duree_bas else None,
        "duree_optimale": round(duree_top / 60, 1) if duree_top else None,
        "titre_longueur_top": round(sum(len(v["titre"]) for v in top) / len(top), 0),
        "titre_longueur_bas": round(sum(len(v["titre"]) for v in bas) / len(bas), 0),
        "engagement_moyen": (round(sum(v["engagement"] for v in videos if v.get("engagement") is not None) / len([v for v in videos if v.get("engagement") is not None]), 2) if any(v.get("engagement") is not None for v in videos) else None),
        "cadence_jours": cadence,
        "vues_moyennes": round(sum(v["vues"] for v in videos) / len(videos), 0),
        "nb_videos": len(videos)
    }


def _age_jours_video(video):
    """Age prudent d'une vidéo, ou ``None`` si sa date est inutilisable."""
    try:
        published = datetime.fromisoformat(str(video.get("date_publication") or "").replace("Z", "+00:00"))
        now = datetime.now(published.tzinfo) if published.tzinfo else datetime.now()
        return max(0, (now - published).days)
    except (TypeError, ValueError):
        return None


def analyser_decisions_contenu(videos, analyse_comments=None):
    """Sépare les signaux positifs, faibles et les besoins de l'audience.

    Ce sont des indicateurs observés, pas une affirmation sur l'algorithme
    YouTube. Une vidéo récente n'est jamais classée à revoir.
    """
    videos = [v for v in (videos or []) if isinstance(v, dict)]
    if not videos:
        return {"a_reproduire": [], "a_revoir": [], "signaux_youtube": [], "attentes_audience": []}

    vues_ordonnees = sorted(max(0, int(v.get("vues") or 0)) for v in videos)
    mediane_vues = vues_ordonnees[len(vues_ordonnees) // 2]
    engagements = sorted(float(v["engagement"]) for v in videos if v.get("engagement") is not None)
    mediane_engagement = engagements[len(engagements) // 2] if engagements else None
    enrichies = []
    for video in videos:
        age = _age_jours_video(video)
        vues = max(0, int(video.get("vues") or 0))
        enrichies.append({**video, "age_jours": age, "vues_par_jour": round(vues / max(age or 0, 7), 2)})

    a_reproduire = [{
        "id": v.get("id", ""), "titre": v.get("titre", "Sans titre"), "vues": v["vues"],
        "engagement": v.get("engagement", 0),
        "raison": "Fait partie des contenus les plus regardés de la chaîne."
    } for v in sorted(enrichies, key=lambda v: (v["vues"], float(v.get("engagement") or 0)), reverse=True)[:5]]

    a_revoir = []
    for v in enrichies:
        faible_vues = mediane_vues >= 10 and v["vues"] < mediane_vues * 0.35
        faible_engagement = (mediane_engagement is not None and mediane_engagement > 0
                             and v.get("engagement") is not None
                             and float(v["engagement"]) < mediane_engagement * 0.55)
        if v["age_jours"] is not None and v["age_jours"] >= 45 and faible_vues and (faible_engagement or v.get("commentaires", 0) == 0):
            detail = f"{_formater_nombre(v['vues'])} vues, médiane {_formater_nombre(mediane_vues)}"
            if faible_engagement:
                detail += f" · engagement {v.get('engagement', 0)}% sous la médiane"
            a_revoir.append({
                "id": v.get("id", ""), "titre": v.get("titre", "Sans titre"), "vues": v["vues"],
                "age_jours": v["age_jours"], "raison": detail,
                "action": "À examiner : retravailler titre/miniature, passer en privé ou arrêter ce format si le test reste faible."
            })
    a_revoir.sort(key=lambda v: (v["vues"], -v["age_jours"]))

    signaux_youtube = [{
        "id": v.get("id", ""), "titre": v.get("titre", "Sans titre"), "vues": v["vues"], "age_jours": v["age_jours"],
        "vues_par_jour": v["vues_par_jour"],
        "raison": "Bon rythme de vues observé ; ce type de contenu semble actuellement mieux distribué."
    } for v in sorted(enrichies, key=lambda v: (v["vues_par_jour"], float(v.get("engagement") or 0)), reverse=True)[:5]
       if v["age_jours"] is not None]

    analyse = analyse_comments or {}
    attentes = [{
        "type": "besoin", "theme": b.get("theme", "besoin"), "nb": int(b.get("nb") or 0),
        "detail": f"{int(b.get('nb') or 0)} mention(s) relevée(s) dans les commentaires."
    } for b in (analyse.get("besoins") or [])[:6]]
    for demande in (analyse.get("demandes_priere") or [])[:5]:
        texte = str(demande.get("demande_exacte") or "").strip()
        if texte:
            attentes.append({"type": "demande", "auteur": demande.get("auteur", ""), "detail": texte[:280]})
    return {"mediane_vues": mediane_vues, "a_reproduire": a_reproduire,
            "a_revoir": a_revoir[:10], "signaux_youtube": signaux_youtube,
            "attentes_audience": attentes}


def generer_recommandations(chaine, patterns, videos, comparaisons=None):
    """
    Transforme les patterns et comparaisons en recommandations actionnables.
    """
    reco = []
    top_vues = sorted(videos, key=lambda v: v["vues"], reverse=True)

    # 1. Ce qui a marche chez nous
    if top_vues:
        meilleure = top_vues[0]
        reco.append({
            "priorite": "haute",
            "titre": "Replique ta meilleure video",
            "source_video_id": meilleure['id'],
            "detail": (f"'{meilleure['titre'][:60]}' a fait {_formater_nombre(meilleure['vues'])} vues. "
                       f"Explore un autre angle sur ce thème avec un texte et un montage réellement nouveaux, pas une copie renommée.")
        })

    # 2. Duree optimale
    if patterns.get("duree_optimale") and patterns.get("duree_top"):
        reco.append({
            "priorite": "haute" if patterns.get("duree_bas") else "moyenne",
            "titre": "Cible cette duree de video",
            "detail": (f"Tes videos qui marchent font ~{patterns['duree_top']} min "
                       f"({patterns.get('duree_bas', '?')} min pour celles qui marchent moins). "
                       f"Teste la fourchette {max(1, patterns['duree_top'] - 2)}-{patterns['duree_top'] + 3} min.")
        })

    # 3. Mots-clés gagnants
    if patterns.get("motifs_gagnants"):
        mots = ", ".join(f"'{m['mot']}'" for m in patterns["motifs_gagnants"][:5])
        reco.append({
            "priorite": "haute",
            "titre": "Utilise ces mots dans tes prochains titres",
            "detail": f"Les mots qui reviennent dans tes videos performantes : {mots}. Integre-les naturellement."
        })

    # 4. Cadence
    if patterns.get("cadence_jours"):
        reco.append({
            "priorite": "moyenne",
            "titre": "Cadence de publication",
            "detail": f"Tu publies en moyenne toutes les {patterns['cadence_jours']} jours. Une cadence reguliere aide l'algorithme a comprendre ta chaine."
        })

    # 5. Comparaisons avec d'autres chaines
    if comparaisons:
        for comp in comparaisons[:3]:
            if comp.get("ratio_vues") and comp["ratio_vues"] > 1.5:
                reco.append({
                    "priorite": "moyenne",
                    "titre": f"Ispire-toi de {comp.get('chaine', {}).get('titre', 'cette chaine')}",
                    "detail": (f"Ils font en moyenne {_formater_nombre(comp.get('vues_moyennes', 0))} vues/video "
                               f"({comp['ratio_vues']:.1f}x plus que toi). Analyse leurs tops pour trouver des angles.")
                })

    # 6. Engagement faible -> ameliorer les vignettes/description
    if patterns.get("engagement_moyen") is not None and patterns["engagement_moyen"] < 2:
        reco.append({
            "priorite": "moyenne",
            "titre": "Boost l'engagement",
            "detail": f"Engagement moyen de {patterns['engagement_moyen']}% (faible). Ajoute des appels a commenter et des questions dans la description."
        })

    # 7. Si aucune video assez performante
    if not reco:
        reco.append({
            "priorite": "haute",
            "titre": "Continue de publier et analyse",
            "detail": "Pas encore assez de donnees. Publie 3-5 videos supplementaires puis relance l'audit."
        })

    return reco[:8]


def generer_idees_a_tester(chaine, patterns, videos, comparaisons=None):
    """
    Genere des idees concretes de contenu a tester, basees sur les patterns
    et les tops des chaines comparees.
    """
    idees = []

    # Idees depuis les tops de notre chaine
    top_vues = sorted(videos, key=lambda v: v["vues"], reverse=True)[:3]
    for v in top_vues[:2]:
        idees.append({
            "source": "ta chaine",
            "source_video_id": v['id'],
            "idee": f"Revisite '{v['titre'][:55]}' en version {patterns.get('duree_top', 5) or 5} min, "
                    f"avec un titre court et un visuel fort.",
            "vues": v["vues"]
        })

    # Idees depuis les chaines comparees
    if comparaisons:
        for comp in comparaisons:
            for v in comp.get("top_videos", [])[:2]:
                sujet = v["titre"][:50]
                idees.append({
                    "source": comp.get("chaine", {}).get("titre", "autre chaine"),
                    "idee": f"Adapte le sujet '{sujet}' a ton format priere/profil actif. "
                            f"C'est un theme qui marche chez eux ({_formater_nombre(v['vues'])} vues).",
                    "vues": v["vues"]
                })
                if len(idees) >= 5:
                    break
            if len(idees) >= 5:
                break

    # Idees depuis les mots gagnants
    for m in (patterns.get("motifs_gagnants") or [])[:2]:
        idees.append({
            "source": "patterns",
            "idee": f"Creer une video dont le titre inclut '{m['mot']}' (mot gagnant dans tes tops).",
            "vues": 0
        })

    return idees[:6]


# ---------------------------------------------------------------
# Audit principal
# ---------------------------------------------------------------

def auditer_chaine(channel_id, max_videos=50, periode_jours=None):
    """
    Audit complet d'une chaine YouTube.

    Returns:
        dict ou None: chaine, videos, top_historique, patterns,
                      meilleure, pire, recommandations, idees
    """
    chaine = _get_chaine(channel_id)
    if not chaine:
        return None

    ids_recentes = _vider_videos_recentes(channel_id, max_results=max_videos)
    ids_top = _vider_top_videos(channel_id, max_results=10)

    videos = _get_videos_detail(ids_recentes)
    top_historique = _get_videos_detail(ids_top)

    # Les statistiques et décisions doivent correspondre exactement au filtre
    # demandé par l'utilisateur. Les tops historiques restent affichés à part,
    # mais ne faussent plus la vue « 28 derniers jours ».
    if periode_jours is not None:
        try:
            limite = max(1, int(periode_jours))
            videos = [v for v in videos if (_age_jours_video(v) is not None
                                            and _age_jours_video(v) <= limite)]
        except (TypeError, ValueError):
            pass

    # Les décisions sont basées sur la sélection temporelle, pas sur une
    # vieille vidéo virale ajoutée artificiellement aux données récentes.
    toutes = list({v["id"]: v for v in videos}.values())

    if not toutes:
        return {
            "chaine": chaine,
            "videos": [],
            "top_historique": [],
            "patterns": {"nb_videos": 0},
            "meilleure": None,
            "pire": None,
            "recommandations": [],
            "idees_a_tester": [],
            "date_analyse": datetime.now().isoformat()
        }

    videos_par_format = {
        format_name: [v for v in toutes if v.get("format") == format_name]
        for format_name in ("shorts", "longue", "live")
    }
    patterns_par_format = {
        format_name: extraire_patterns(videos_format)
        for format_name, videos_format in videos_par_format.items()
    }
    # Les tendances de durée ne sont jamais calculées en mélangeant Shorts,
    # vidéos longues et lives. Le résumé conserve seulement des volumes globaux.
    patterns = {
        "nb_videos": len(toutes),
        "formats": {name: len(items) for name, items in videos_par_format.items()},
        "engagement_moyen": (round(sum(v["engagement"] for v in toutes if v.get("engagement") is not None) / len([v for v in toutes if v.get("engagement") is not None]), 2) if any(v.get("engagement") is not None for v in toutes) else None),
        "vues_moyennes": round(sum(v.get("vues", 0) for v in toutes) / max(1, len(toutes)), 1),
        # La cadence de publication est une statistique de chaîne, pas une
        # comparaison de performance entre formats.
        "cadence_jours": extraire_patterns(toutes).get("cadence_jours"),
    }
    triees = sorted(toutes, key=lambda v: v["vues"], reverse=True)
    meilleure = triees[0]
    pire = triees[-1]
    recommandations = generer_recommandations(chaine, patterns, toutes)
    idees = generer_idees_a_tester(chaine, patterns, toutes)

    audit = {
        "chaine": chaine,
        "videos": sorted(toutes, key=lambda v: v.get("date_publication", ""), reverse=True),
        "top_historique": top_historique,
        "patterns": patterns,
        "patterns_par_format": patterns_par_format,
        "videos_par_format": videos_par_format,
        "meilleure": meilleure,
        "pire": pire,
        "recommandations": recommandations,
        "idees_a_tester": idees,
        "date_analyse": datetime.now().isoformat()
    }
    return audit


# ---------------------------------------------------------------
# Comparaison
# ---------------------------------------------------------------

def comparer_chaines(ids_chaines):
    """
    Audite plusieurs chaines et les compare a la premiere (la reference).

    Returns:
        dict: comparaisons = liste de {"chaine", "vues_moyennes", "ratio_vues", "tops"...}
    """
    if not ids_chaines:
        return {"reference": None, "comparaisons": []}

    audits = []
    for cid in ids_chaines:
        a = auditer_chaine(cid)
        if a:
            audits.append(a)

    if not audits:
        return {"reference": None, "comparaisons": []}

    reference = audits[0]
    ref_vues = reference.get("patterns", {}).get("vues_moyennes", 0) or 0

    comparaisons = []
    for a in audits[1:]:
        vues_moy = a.get("patterns", {}).get("vues_moyennes", 0) or 0
        comparaisons.append({
            "chaine": a["chaine"],
            "vues_moyennes": vues_moy,
            "ratio_vues": round(vues_moy / max(ref_vues, 1), 1),
            "abonnes": a["chaine"].get("abonnes", 0),
            "engagement": a.get("patterns", {}).get("engagement_moyen"),
            "cadence_jours": a.get("patterns", {}).get("cadence_jours"),
            "duree_top": a.get("patterns", {}).get("duree_top"),
            "top_videos": (a.get("top_historique") or [])[:5],
            "motifs_gagnants": a.get("patterns", {}).get("motifs_gagnants", [])[:5],
            "meilleure": a.get("meilleure")
        })

    return {
        "reference": reference,
        "comparaisons": comparaisons
    }


def audit_ma_chaine_avec_concurrents(noms_concurrents=None, periode="28j", date_debut=None, date_fin=None):
    """
    Audit complet de SA chaine + comparaison avec des concurrents.

    Args:
        noms_concurrents: liste de noms (ou handles) de chaines concurrentes

    Returns:
        dict: {"ok": bool, "audit": ..., "comparaison": ..., "erreur": ...}
    """
    ma = identifier_ma_chaine()
    if not ma.get("ok"):
        return {"ok": False, "erreur": ma.get("erreur", "Impossible d'identifier ta chaine")}

    # « Toute la chaîne » parcourt l'historique connu. Le plafond protège la
    # machine et le quota YouTube pour les très grandes chaînes.
    periode = str(periode or "28j").lower()
    if periode in {"tout", "all", "toute"}:
        periode_jours = None
        max_videos = min(max(int(ma.get("videos_total") or 50), 50), 500)
    elif periode in {"personnalisee", "custom"}:
        if not date_debut or not date_fin:
            raise ValueError("La période personnalisée exige une date de début et une date de fin.")
        start, end, _ = _analytics_window(periode, date_debut, date_fin)
        periode_jours = min(max((_analytics_today() - start).days + 1, 1), 365)
        max_videos = 500
    else:
        periode_jours = {"24h": 1, "48h": 2, "7j": 7, "28j": 28}.get(periode, 28)
        max_videos = 100
    mon_audit = auditer_chaine(ma["channel_id"], max_videos=max_videos,
                                periode_jours=periode_jours)

    comparaisons = []
    if noms_concurrents:
        ids = []
        for nom in noms_concurrents:
            cid = _chercher_id_chaine(nom)
            if cid:
                ids.append(cid)
        if ids:
            cmp = comparer_chaines([ma["channel_id"]] + ids)
            comparaisons = cmp.get("comparaisons", [])

    # Analyse des commentaires (besoins / prieres des spectateurs)
    analyse_comments = None
    try:
        from modules.youtube_analyzer.comment_analyzer import analyser_comments_chaine
        res = analyser_comments_chaine(ma["channel_id"])
        if res.get("ok"):
            analyse_comments = {
                "nb_commentaires": res.get("nb_commentaires", 0),
                "besoins": res.get("analyse", {}).get("besoins", []),
                "nb_prieres": res.get("analyse", {}).get("nb_prieres", 0),
                "prieres": res.get("analyse", {}).get("prieres", [])[:5],
                "demandes_priere": res.get("analyse", {}).get("demandes_priere", []),
                "commentateurs_actifs": res.get("analyse", {}).get("commentateurs_actifs", []),
                "intentions": res.get("analyse", {}).get("intentions", []),
                "personnes_uniques_par_besoin": res.get("analyse", {}).get("personnes_uniques_par_besoin", []),
                "synthese": res.get("synthese")
            }
    except Exception as e:
        log(f"Analyse commentaires ignoree: {e}")

    # Recommandations enrichies avec les comparaisons
    recommandations = []
    idees = []
    if mon_audit:
        # Fusionner videos recentes + top historique pour des reco completes
        vues_par_id = {v["id"]: v for v in mon_audit.get("videos", [])}
        for v in mon_audit.get("top_historique", []):
            if v["id"] not in vues_par_id:
                vues_par_id[v["id"]] = v
        toutes = list(vues_par_id.values())

        recommandations = []
        idees = []
        formats = (("shorts", "Shorts"), ("longue", "Vidéos longues"), ("live", "Lives"))
        for format_name, label in formats:
            videos_format = [v for v in toutes if v.get("format") == format_name]
            patterns_format = (mon_audit.get("patterns_par_format") or {}).get(format_name, {})
            if not videos_format:
                continue
            for recommendation in generer_recommandations(
                    mon_audit.get("chaine"), patterns_format, videos_format, comparaisons):
                recommendation = dict(recommendation)
                recommendation["titre"] = f"{label} · {recommendation.get('titre', 'Piste à examiner')}"
                recommendation["format"] = format_name
                recommandations.append(recommendation)
            for idea in generer_idees_a_tester(
                    mon_audit.get("chaine"), patterns_format, videos_format, comparaisons):
                idea = dict(idea)
                idea["idee"] = f"{label} : {idea.get('idee', '')}"
                idea["format"] = format_name
                idees.append(idea)
        # Les idées redondantes entre plusieurs formats sont retirées, sans
        # fusionner leurs données de performance.
        seen_ideas = set()
        idees = [idea for idea in idees if not (idea.get("idee") in seen_ideas or seen_ideas.add(idea.get("idee")))]
        mon_audit["recommandations"] = recommandations
        mon_audit["idees_a_tester"] = idees

        # Predictions statistiques + plan de rythme (moyennes passees)
        mon_audit["plan_rythme"] = generer_plan_rythme(
            mon_audit.get("chaine"), mon_audit.get("patterns", {}), toutes, comparaisons)
        mon_audit["plan_rythme_par_format"] = {}
        for format_name, label in formats:
            videos_format = [v for v in toutes if v.get("format") == format_name]
            if videos_format:
                mon_audit["plan_rythme_par_format"][format_name] = generer_plan_rythme(
                    mon_audit.get("chaine"), (mon_audit.get("patterns_par_format") or {}).get(format_name, {}),
                    videos_format, comparaisons)
        # Enrichir les recommandations avec les besoins des commentaires
        if analyse_comments:
            mon_audit["commentaires"] = analyse_comments
            besoins = analyse_comments.get("besoins", [])
            if besoins:
                top_besoins = ", ".join(b["theme"] for b in besoins[:4])
                reco_comments = {
                    "priorite": "haute",
                    "titre": "Reponds aux besoins ecrits dans les commentaires",
                    "detail": f"Les spectateurs demandent surtout : {top_besoins}. "
                              f"Fais une video de priere qui repond directement au besoin "
                              f"le plus frequent (voir aussi les prieres laissees en commentaire)."
                }
                # Inserer en premiere position
                mon_audit["recommandations"] = [reco_comments] + mon_audit.get("recommandations", [])

            if analyse_comments.get("nb_prieres", 0) > 0:
                mon_audit["recommandations"].append({
                    "priorite": "moyenne",
                    "titre": "Réponds aux besoins sans exposer les personnes",
                    "detail": "Les commentaires contiennent des demandes de prière. "
                              "Tu peux en reprendre les thèmes de façon collective et anonymisée, "
                              "sans nom, identifiant ni détail personnel dans le script public."
                })

        mon_audit["diagnostic_contenu"] = analyser_decisions_contenu(toutes, analyse_comments)
        videos_par_format = {
            format_name: [video for video in toutes if video.get("format") == format_name]
            for format_name, _label in formats
        }
        mon_audit["diagnostic_par_format"] = {
            format_name: analyser_decisions_contenu(videos_format, analyse_comments)
            for format_name, videos_format in videos_par_format.items()
        }
        mon_audit["periode"] = "toute_la_chaine" if periode_jours is None else f"{periode_jours}_derniers_jours"
        mon_audit["analytics"] = _enrichir_avec_youtube_analytics(
            mon_audit.get("videos") or [], ma["channel_id"], periode=periode,
            date_debut=date_debut, date_fin=date_fin)
        mon_audit["predictions"] = predire_croissance(
            mon_audit.get("chaine"), mon_audit.get("patterns", {}), toutes,
            channel_progress=mon_audit["analytics"].get("channel_progress") or [])
        try:
            from core.paths import PROJECTS_DIR
            from modules.youtube_analyzer.youtube_accounts import active_account_id
            from modules.youtube_analyzer.audit_script_analysis import analyze_uploaded_scripts
            mon_audit["analytics"]["script_analysis"] = analyze_uploaded_scripts(
                PROJECTS_DIR, active_account_id(), mon_audit.get("videos") or [])
        except Exception as exc:
            mon_audit["analytics"]["script_analysis"] = {
                "available": False, "matched_count": 0, "scripts": [],
                "status": "unavailable", "reason": str(exc)[:300]
            }
        mon_audit["videos_par_format"] = {
            format_name: [v for v in mon_audit.get("videos", []) if v.get("format") == format_name]
            for format_name in ("shorts", "longue", "live")
        }
        for experience in (mon_audit["analytics"].get("experiences") or []):
            mon_audit["recommandations"].append({
                "priorite": experience.get("priorite", "moyenne"),
                "titre": experience.get("titre", "Expérience à tester"),
                "detail": experience.get("detail", ""),
                "source_video_id": experience.get("video_id"),
                "format": experience.get("format"),
            })

    resultat = {
        "ok": True,
        "ma_chaine": ma,
        "audit": mon_audit,
        "comparaisons": comparaisons,
        "predictions": (mon_audit or {}).get("predictions"),
        "plan_rythme": (mon_audit or {}).get("plan_rythme"),
        "date_analyse": datetime.now().isoformat()
    }

    sauvegarder_audit(ma["channel_id"], resultat)
    return resultat


# ---------------------------------------------------------------
# Persistance des audits
# ---------------------------------------------------------------

def sauvegarder_audit(channel_id, data):
    """Sauvegarde un audit pour l'historique et l'apprentissage."""
    try:
        AUDITS_DIR.mkdir(parents=True, exist_ok=True)
        nom = f"audit_{channel_id.replace('UC', '').replace(':', '_')}.json"
        audit = data.get("audit") or data
        from .audit_actions import reconcile
        reconcile(AUDITS_DIR, channel_id, audit)
        try:
            from .analytics_history import save_snapshot
            save_snapshot(AUDITS_DIR, channel_id, audit.get("analytics") or {})
        except Exception as snapshot_error:
            log(f"Snapshot Analytics ignoré : {snapshot_error}")
        # Garder seulement l'essentiel pour eviter des fichiers trop gros
        reduit = {
            "channel_id": channel_id,
            "chaine": audit.get("chaine"),
            "patterns": audit.get("patterns"),
            "meilleure": audit.get("meilleure"),
            "recommandations": audit.get("recommandations") or data.get("recommandations"),
            "idees_a_tester": audit.get("idees_a_tester"),
            "memoire_actions": audit.get("memoire_actions"),
            "comparaisons": data.get("comparaisons"),
            "date_analyse": data.get("date_analyse") or audit.get("date_analyse") or datetime.now().isoformat()
        }
        # Historique léger : il permet au prochain audit de vérifier les
        # progrès, au lieu de réafficher des conseils figés.
        history_path = AUDITS_DIR / f"history_{channel_id.replace('UC', '').replace(':', '_')}.json"
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
            history = history if isinstance(history, list) else []
        except (OSError, ValueError, TypeError):
            history = []
        snapshot = {
            "date": reduit["date_analyse"],
            "video_count": len(audit.get("videos") or []),
            "vues_moyennes": float((audit.get("patterns") or {}).get("vues_moyennes") or 0),
            "engagement": float((audit.get("patterns") or {}).get("engagement_moyen") or 0),
            "cadence_jours": (audit.get("patterns") or {}).get("cadence_jours"),
        }
        history.append(snapshot)
        history = history[-12:]
        reduit["suivi_actions"] = evaluer_suivi_actions(audit, history[:-1])
        audit["suivi_actions"] = reduit["suivi_actions"]
        history_path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        with open(AUDITS_DIR / nom, "w", encoding="utf-8") as f:
            json.dump(reduit, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        log(f"Erreur sauvegarde audit: {e}")
        return False


def evaluer_suivi_actions(audit, history):
    """Compare des mesures réelles au précédent audit, sans prétendre lire
    une action humaine qu'aucune donnée YouTube ne peut prouver."""
    patterns = audit.get("patterns") or {}
    current_videos = len(audit.get("videos") or [])
    views = float(patterns.get("vues_moyennes") or 0)
    engagement = float(patterns.get("engagement_moyen") or 0)
    if not history:
        return {"etat": "baseline", "resume": "Premier point de référence enregistré. Publie ou modifie ce que tu choisis, puis relance l’audit pour mesurer le résultat.", "actions": []}
    previous = history[-1]
    delta_videos = current_videos - int(previous.get("video_count") or 0)
    delta_views = views - float(previous.get("vues_moyennes") or 0)
    delta_engagement = engagement - float(previous.get("engagement") or 0)
    actions = []
    if delta_videos > 0:
        actions.append({"etat": "verifie", "titre": f"{delta_videos} nouvelle(s) vidéo(s) détectée(s)", "detail": "Les nouvelles publications sont prises en compte. Attends quelques jours de données avant de conclure sur leur performance."})
    if delta_views > 0:
        actions.append({"etat": "ameliore", "titre": "Portée moyenne en hausse", "detail": f"La moyenne est passée de {previous.get('vues_moyennes', 0):.0f} à {views:.0f} vues par vidéo. Continue les éléments qui ont changé."})
    elif delta_views < 0:
        actions.append({"etat": "a_revoir", "titre": "Portée moyenne en baisse", "detail": f"La moyenne est passée de {previous.get('vues_moyennes', 0):.0f} à {views:.0f}. Garde le rythme, mais teste un titre, une miniature ou un angle différent."})
    if delta_engagement > 0.15:
        actions.append({"etat": "ameliore", "titre": "Engagement en hausse", "detail": f"L’engagement progresse de {delta_engagement:.1f} point(s). Conserve les appels à commenter et les sujets qui ont déclenché des réactions."})
    if not actions:
        actions.append({"etat": "attendre", "titre": "Pas de signal suffisant pour changer de stratégie", "detail": "Les métriques n’ont pas encore assez évolué. Continue le plan actuel et relance l’audit après de nouvelles publications ou 7 jours."})
    return {"etat": "suivi", "resume": "Comparaison avec l’audit précédent : les conseils sont réévalués à partir des données actuelles.", "actions": actions}


def lister_audits():
    """Liste les audits sauvegardes (historique)."""
    if not AUDITS_DIR.exists():
        return []
    resultats = []
    for f in sorted(AUDITS_DIR.glob("audit_*.json"), reverse=True):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            resultats.append({
                "fichier": f.name,
                "chaine": data.get("chaine", {}).get("titre", "?"),
                "date_analyse": data.get("date_analyse", ""),
                "recommandations": (data.get("recommandations") or [])[:3],
                "motifs": (data.get("patterns") or {}).get("motifs_gagnants", [])[:5],
                "duree_top": (data.get("patterns") or {}).get("duree_top")
            })
        except:
            pass
    return resultats[:10]


# ---------------------------------------------------------------
# Apprentissage croise (multi-audits)
# ---------------------------------------------------------------

def apprentissage_croise():
    """
    Combine tous les audits sauvegardes pour extraire des lecons generales.

    Returns:
        dict: lecons, themes_gagnants, durees_gagnantes
    """
    # Lire les audits complets, pas seulement leur aperçu UI. L'ancien code
    # cherchait ``patterns`` dans l'aperçu produit par lister_audits(), donc
    # perdait notamment la durée optimale.
    try:
        audit_files = sorted(AUDITS_DIR.glob("audit_*.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        audit_files = []
    audits = []
    for audit_file in audit_files:
        try:
            audits.append(json.loads(audit_file.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    motifs_globaux = Counter()
    durees = []
    recommandations_globales = []

    for a in audits:
        for m in (a.get("motifs") or []):
            motifs_globaux[m.get("mot", "")] += m.get("frequence_top", 1)
        d = (a.get("patterns") or {}).get("duree_top")
        if d:
            durees.append(d)
        for r in (a.get("recommandations") or []):
            if r.get("titre") not in [x.get("titre") for x in recommandations_globales]:
                recommandations_globales.append(r)

    duree_moyenne = round(sum(durees) / len(durees), 1) if durees else None

    # Les commentaires sont une source d'apprentissage distincte. On expose
    # uniquement les tendances anonymisées : jamais de nom ou de texte brut
    # d'un spectateur dans le contexte de génération.
    commentaires = {"nb_commentaires": 0, "besoins": [], "mots": [], "date_analyse": None}
    try:
        comments_path = AUDITS_DIR / "comments_analysis.json"
        raw_comments = json.loads(comments_path.read_text(encoding="utf-8"))
        analysis = raw_comments.get("analyse", {})
        commentaires = {
            "nb_commentaires": int(raw_comments.get("nb_commentaires") or analysis.get("nb_commentaires") or 0),
            "besoins": [
                {"theme": str(item.get("theme", "")), "nb": int(item.get("nb") or 0)}
                for item in analysis.get("besoins", [])[:8] if item.get("theme")
            ],
            "mots": [
                {"mot": str(item.get("mot", "")), "nb": int(item.get("nb") or 0)}
                for item in analysis.get("mots_frequents", [])[:10] if item.get("mot")
            ],
            "date_analyse": raw_comments.get("date_analyse"),
        }
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass

    return {
        "themes_gagnants": [{"mot": m, "frequence": f} for m, f in motifs_globaux.most_common(10)],
        "duree_gagnante_moyenne": duree_moyenne,
        "nb_audits": len(audits),
        "recommandations_globales": recommandations_globales[:5],
        "commentaires": commentaires,
    }


# ---------------------------------------------------------------
# Predictions statistiques
# ---------------------------------------------------------------

def _calculer_croissance(chaine, patterns, videos, channel_progress=None):
    """Estimate current daily pace only from actual daily Analytics rows.

    Requires at least 7 reported dates and 70% date coverage in the observed
    span. No guessed view tail or fixed view-to-subscriber conversion is used.
    """
    rows = [r for r in (channel_progress or []) if isinstance(r, dict) and _date_only(r.get("date"))]
    by_day = {}
    for row in rows:
        day = _date_only(row.get("date"))
        if day:
            by_day[day] = row
    dates = sorted(by_day)
    views_total = int(chaine.get("vues_total") or 0)
    subs = int(chaine.get("abonnes") or 0)
    if not dates:
        return {"abonnes": subs, "vues_total": views_total,
                "vues_par_jour": None, "abonnes_par_jour": None,
                "taux_conversion_estime_pct": None, "cadence_jours": patterns.get("cadence_jours"),
                "observation": {"status": "insufficient_data", "days_with_data": 0,
                                "reason": "Aucune série quotidienne Analytics disponible."}}
    span = (dates[-1] - dates[0]).days + 1
    coverage = len(dates) / span
    enough = len(dates) >= 7 and span >= 7 and coverage >= 0.7
    if not enough:
        return {"abonnes": subs, "vues_total": views_total,
                "vues_par_jour": None, "abonnes_par_jour": None,
                "taux_conversion_estime_pct": None, "cadence_jours": patterns.get("cadence_jours"),
                "observation": {"status": "insufficient_data", "days_with_data": len(dates),
                                "span_days": span, "coverage": round(coverage, 3),
                                "latest_day": dates[-1].isoformat(),
                                "reason": "Il faut au moins 7 jours et 70 % de couverture quotidienne."}}
    views = [_parse_metric(r, "views", int) for r in by_day.values()]
    subs_gained = [_parse_metric(r, "subscribersGained", int) for r in by_day.values()]
    if any(x is None for x in views):
        views_per_day = None
    else:
        views_per_day = round(sum(views) / span, 2)
    subs_per_day = (round(sum(subs_gained) / span, 3)
                    if all(x is not None for x in subs_gained) else None)
    conversion = round(sum(subs_gained) / sum(views) * 100, 3) if subs_per_day is not None and sum(views) > 0 else None
    return {"abonnes": subs, "vues_total": views_total,
            "vues_par_jour": views_per_day, "abonnes_par_jour": subs_per_day,
            "taux_conversion_estime_pct": conversion,
            "cadence_jours": patterns.get("cadence_jours"),
            "observation": {"status": "available", "days_with_data": len(dates),
                            "span_days": span, "coverage": round(coverage, 3),
                            "first_day": dates[0].isoformat(), "latest_day": dates[-1].isoformat(),
                            "source": "YouTube Analytics API daily rows"}}


def predire_croissance(chaine, patterns, videos, horizons=(30, 90, 180, 365), channel_progress=None):
    """Build broad illustrative scenarios from actual channel daily data only."""
    croissance = _calculer_croissance(chaine, patterns, videos, channel_progress)
    observation = croissance["observation"]
    projections, scenarios, jalons = [], [], []
    enough = observation.get("status") == "available" and croissance.get("vues_par_jour") is not None
    if enough:
        for jours in horizons:
            add_views = round(croissance["vues_par_jour"] * jours)
            add_subs = (round(croissance["abonnes_par_jour"] * jours)
                        if croissance.get("abonnes_par_jour") is not None else None)
            videos_predites = int(chaine.get("videos_total") or 0)
            cadence = croissance.get("cadence_jours")
            if cadence and cadence > 0:
                videos_predites += int(jours / cadence)
            projections.append({"horizon_jours": jours, "horizon": f"{jours // 30} mois",
                "abonnes_predits": croissance["abonnes"] + add_subs if add_subs is not None else None,
                "vues_predites": croissance["vues_total"] + add_views, "videos_predites": videos_predites,
                "abonnes_gagnes": add_subs, "vues_gagnees": add_views})
        scenarios = [{"nom": label, "hypothese": hypothesis,
            "projections": [{"horizon": p["horizon"],
                "abonnes_predits": (croissance["abonnes"] + round((p["abonnes_gagnes"] or 0)*factor) if p["abonnes_predits"] is not None else None),
                "vues_predites": croissance["vues_total"] + round(p["vues_gagnees"]*factor)} for p in projections]}
            for label, hypothesis, factor in (("Prudent","rythme observé réduit de moitié",0.5),
                ("Central","rythme récent prolongé",1.0),("Favorable","rythme observé augmenté de moitié",1.5))]
        if croissance.get("abonnes_par_jour") and croissance["abonnes_par_jour"] > 0:
            current = croissance["abonnes"]
            for milestone in range((current // 1000 + 1)*1000, current + 5000, 1000):
                days = round((milestone-current)/croissance["abonnes_par_jour"])
                jalons.append({"palier": milestone, "jours": days, "mois": round(days/30,1)})
                if len(jalons) == 4: break
    return {"croissance": croissance, "projections": projections, "scenarios": scenarios,
        "hypotheses_scenarios": ("Scénarios illustratifs calculés à partir du rythme quotidien Analytics observé; ils ne prédisent pas l’algorithme YouTube et ne prouvent pas une causalité." if enough else "Projection masquée : la série quotidienne réelle est trop courte ou trop incomplète."),
        "jalons": jalons, "confiance": "faible" if not enough else "moyenne",
        "nb_videos_analysees": len(videos), "date": datetime.now().isoformat()}


def generer_plan_rythme(chaine, patterns, videos, comparaisons=None):
    """
    Plan de rythme de production : garde la cadence qui a deja marche,
    reproduit les formats gagnants, et propose un programme hebdomadaire.

    Returns:
        dict: cadence, videos a reproduire, programme hebdo, idees prioritaires, objectif
    """
    cadence_jours = patterns.get("cadence_jours")
    videos_par_semaine = round(7 / cadence_jours, 1) if cadence_jours and cadence_jours > 0 else 1.0

    top_vues = sorted(videos, key=lambda v: v["vues"], reverse=True)[:3]
    a_reproduire = [{
        "titre": v["titre"],
        "vues": v["vues"],
        "duree_min": round(v["duree_secondes"] / 60, 0) if v.get("duree_secondes") else None,
        "mots_cles": _mots_titre(v["titre"])[:3]
    } for v in top_vues]

    duree_top = patterns.get("duree_top")

    # Programme hebdomadaire suggere
    programme = []
    jours_semaine = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
    nb_publications = max(1, min(7, int(round(videos_par_semaine))))
    pas = 7 / nb_publications
    for i in range(nb_publications):
        jour = jours_semaine[min(6, int(i * pas))]
        theme = a_reproduire[i % len(a_reproduire)]["mots_cles"] if a_reproduire else []
        programme.append({
            "jour": jour,
            "type": f"Video sur {' / '.join(theme) if theme else 'le theme gagnant'}",
            "duree_cible_min": duree_top
        })

    idees = generer_idees_a_tester(chaine, patterns, videos, comparaisons)

    objectif_mensuel = {
        "videos_par_mois": round(30 / cadence_jours, 0) if cadence_jours else 4,
        "vues_estimees": round(videos_par_semaine * 4.3 * (patterns.get("vues_moyennes") or 0), 0)
    }

    return {
        "cadence_actuelle_jours": cadence_jours,
        "videos_par_semaine": videos_par_semaine,
        "duree_gagnante_min": duree_top,
        "a_reproduire": a_reproduire,
        "programme_hebdo": programme,
        "idees_prioritaires": idees[:5],
        "objectif_mensuel": objectif_mensuel
    }


# ---------------------------------------------------------------
# Surveillance de la chaine cible
# ---------------------------------------------------------------

def _fichier_surveillance():
    return AUDITS_DIR / "surveillance.json"


def get_chaine_cible():
    """Retourne la chaine sous surveillance (config)."""
    config = _lire_config()
    return config.get("chaine_cible") or {}


def definir_chaine_cible(nom_ou_id):
    """
    Definit la chaine cible a surveiller (par nom, handle @ ou ID UC...).

    Returns:
        dict: {"ok": bool, "chaine": {...}, "erreur": str}
    """
    nom_ou_id = (nom_ou_id or "").strip()
    if not nom_ou_id:
        return {"ok": False, "erreur": "Nom ou ID de chaine requis"}

    cid = nom_ou_id if nom_ou_id.startswith("UC") else _chercher_id_chaine(nom_ou_id)
    if not cid:
        return {"ok": False, "erreur": f"Chaine '{nom_ou_id}' introuvable"}

    chaine = _get_chaine(cid)
    if not chaine:
        return {"ok": False, "erreur": "Impossible de recuperer les stats de cette chaine"}

    config = _lire_config()
    config["chaine_cible"] = {
        "channel_id": cid,
        "nom": chaine.get("titre"),
        "definie_le": datetime.now().isoformat()
    }
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

    # Premier snapshot + audit complet
    surveiller_chaine()
    return {"ok": True, "chaine": chaine}


def _lire_snapshots():
    f = _fichier_surveillance()
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def _sauver_snapshot(snapshot):
    snapshots = _lire_snapshots()
    snapshots.insert(0, snapshot)
    snapshots = snapshots[:20]
    f = _fichier_surveillance()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(snapshots, ensure_ascii=False, indent=2), encoding="utf-8")


def _evaluer_chaine_ia(chaine, patterns, evolution):
    """L'IA resume comment la chaine avance et quoi faire (fallback heuristique)."""
    try:
        from modules.brain.generate_script import appeler_ollama
        evol_txt = ""
        if evolution:
            evol_txt = (f"- Evolution depuis le dernier controle ({evolution.get('jours', 0)} j) : "
                        f"+{evolution.get('abonnes_gagnes', 0)} abonnes, "
                        f"+{_formater_nombre(evolution.get('vues_gagnees', 0))} vues")
        prompt = f"""
Tu es un expert YouTube specialise dans les chaines de priere/relaxation.
Stats actuelles de la chaine :
- Abonnes : {chaine.get('abonnes', 0)}
- Vues totales : {_formater_nombre(chaine.get('vues_total', 0))}
- Videos : {chaine.get('videos_total', 0)}
- Vues moyennes/video : {_formater_nombre(patterns.get('vues_moyennes', 0))}
- Cadence : {patterns.get('cadence_jours', '?')} jours entre videos
- Duree qui marche : {patterns.get('duree_top', '?')} min
- Mots gagnants : {', '.join(m['mot'] for m in (patterns.get('motifs_gagnants') or [])[:5])}
{evol_txt}

En 5 lignes maximum : comment la chaine avance, 1 point fort, 1 point a ameliorer,
et 1 action concrete pour la semaine prochaine.
"""
        texte, modele = appeler_ollama(prompt, modele="qwen2.5:7b", temperature=0.4)
        return {"texte": texte.strip(), "modele": modele}
    except Exception as e:
        return {"texte": None, "erreur": str(e)}


def statut_surveillance():
    """
    Etat LEGER de la surveillance (1 seul appel API) — pour le dashboard.
    """
    cible = get_chaine_cible()
    if not cible:
        return {"ok": False, "erreur": "Aucune chaine cible definie"}
    chaine = _get_chaine(cible["channel_id"])
    snapshots = _lire_snapshots()
    return {
        "ok": True,
        "cible": cible,
        "chaine": chaine,
        "snapshots": snapshots[:5],
        "nb_snapshots": len(snapshots)
    }


def surveiller_chaine():
    """
    Rapport complet de surveillance : stats actuelles + evolution depuis le
    dernier controle + predictions statistiques + plan de rythme + evaluation IA.
    """
    cible = get_chaine_cible()
    if not cible:
        return {"ok": False, "erreur": "Aucune chaine cible definie. Utilise /api/surveillance/cible"}

    chaine = _get_chaine(cible["channel_id"])
    if not chaine:
        return {"ok": False, "erreur": "Impossible de recuperer la chaine cible"}

    audit = auditer_chaine(cible["channel_id"])
    patterns = (audit or {}).get("patterns") or {}
    videos = (audit or {}).get("videos") or []

    predictions = predire_croissance(chaine, patterns, videos)
    plan = generer_plan_rythme(chaine, patterns, videos)

    # Evolution depuis le dernier snapshot
    snapshots = _lire_snapshots()
    dernier = snapshots[0] if snapshots else None
    evolution = None
    if dernier:
        try:
            jours = (datetime.now() - datetime.fromisoformat(dernier["date"])).days
        except Exception:
            jours = 0
        evolution = {
            "jours": jours,
            "abonnes_gagnes": int(chaine.get("abonnes") or 0) - int(dernier.get("abonnes") or 0),
            "vues_gagnees": int(chaine.get("vues_total") or 0) - int(dernier.get("vues_total") or 0),
            "videos_gagnees": int(chaine.get("videos_total") or 0) - int(dernier.get("videos_total") or 0)
        }

    evaluation = _evaluer_chaine_ia(chaine, patterns, evolution)

    # Analyse des commentaires (besoins, prieres) — seulement si API key presente
    commentaires = None
    try:
        from modules.youtube_analyzer.comment_analyzer import analyser_comments_chaine
        res = analyser_comments_chaine(cible["channel_id"])
        if res.get("ok"):
            commentaires = {
                "nb_commentaires": res.get("nb_commentaires", 0),
                "besoins": res.get("analyse", {}).get("besoins", []),
                "prieres_recents": res.get("analyse", {}).get("prieres", [])[:5],
                "synthese": res.get("synthese")
            }
    except Exception as e:
        log(f"Commentaires surveillance ignoree: {e}")

    snapshot = {
        "date": datetime.now().isoformat(),
        "abonnes": int(chaine.get("abonnes") or 0),
        "vues_total": int(chaine.get("vues_total") or 0),
        "videos_total": int(chaine.get("videos_total") or 0)
    }
    _sauver_snapshot(snapshot)

    return {
        "ok": True,
        "chaine": chaine,
        "cible": cible,
        "evolution": evolution,
        "predictions": predictions,
        "plan_rythme": plan,
        "evaluation_ia": evaluation,
        "commentaires": commentaires,
        "dernier_controle": snapshot
    }


if __name__ == "__main__":
    # Test: identifier sa chaine
    ma = identifier_ma_chaine()
    if ma.get("ok"):
        print(f"Ma chaine: {ma['titre']} ({ma['channel_id']})")
        print(f"  Abonnes: {ma['abonnes']}, Videos: {ma['videos_total']}, Vues: {ma['vues_total']}")
        audit = auditer_chaine(ma["channel_id"])
        if audit:
            print(f"\nAudit de {audit['chaine']['titre']}")
            print(f"  Videos analysees: {len(audit['videos'])}")
            print(f"  Meilleure: {audit['meilleure']['titre']} ({_formater_nombre(audit['meilleure']['vues'])} vues)")
            print(f"  Patterns: {json.dumps(audit['patterns'].get('motifs_gagnants', []), ensure_ascii=False)[:300]}")
            for r in audit["recommandations"]:
                print(f"  [{r['priorite']}] {r['titre']}")
    else:
        print("OAuth non configure:", ma.get("erreur"))
