"""Inventorie les exports locaux qui peuvent encore être envoyés sur YouTube."""
from __future__ import annotations

import json
import re
import hashlib
import subprocess
import time
from pathlib import Path

from modules.youtube_analyzer.youtube_upload import initialiser_lot_upload

_LIBRARY_CACHE: dict[str, tuple[float, dict]] = {}


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _video_files(project: Path) -> list[Path]:
    files = []
    for folder in (project / "export", project / "exports"):
        if folder.is_dir():
            files.extend(
                f for f in folder.rglob("*.mp4")
                if "_upload" not in f.stem and ".ffmpeg-source" not in f.stem
                and ".part" not in f.name
            )
    return sorted(set(files), key=lambda f: f.as_posix())


def _short_index(path: Path) -> int | None:
    match = re.search(r"short_(\d+)", path.stem, re.I)
    return int(match.group(1)) if match else None


def _metadata_for(project: Path, video: Path, project_data: dict, plan: dict) -> dict:
    index = _short_index(video)
    titles = plan.get("titres") if isinstance(plan.get("titres"), list) else []
    if index and index <= len(titles):
        title = str(titles[index - 1]).strip()
    else:
        title = str(project_data.get("titre_video") or project_data.get("titre") or
                    project_data.get("sujet") or plan.get("sujet") or video.stem).strip()
    thumb = project / "thumbnails" / f"short_{index:02d}.png" if index else project / "thumbnail" / "thumbnail.png"
    if not thumb.is_file():
        thumb = project / "thumbnail" / "thumbnail.png"
    description = f"{title}\n\n#priere #foi #chretien" if str(plan.get("type_contenu") or project_data.get("type_contenu") or "").lower() == "priere" else title
    overrides = _read_json(project / "youtube_thumbnail_overrides.json")
    override = str(overrides.get(video.relative_to(project).as_posix()) or "")
    if override:
        candidate = (project / override).resolve()
        if project.resolve() in candidate.parents and candidate.is_file() and candidate.suffix.lower() in {".png", ".jpg", ".jpeg"}:
            thumb = candidate
    return {"title": title[:100], "thumbnail": str(thumb) if thumb.is_file() else "", "description": description,
            "tags": ["priere", "foi", "chretien"] if "#priere" in description else [],
            "content_type": "short" if index else "long_video"}


def _queue_files(project: Path) -> list[Path]:
    files = [project / "youtube_upload_queue.json"]
    files.extend(project.glob("youtube_upload_one_*.json"))
    files.extend(project.glob("youtube_scheduled_*.json"))
    files.extend(project.glob("youtube_thumbnail_retry_*.json"))
    return [path for path in files if path.is_file()]


def _queue_items(project: Path) -> list[dict]:
    items = []
    for queue_path in _queue_files(project):
        state = _read_json(queue_path)
        account = str(state.get("account_id") or "")
        for item in state.get("videos", []):
            if isinstance(item, dict) and item.get("video"):
                items.append({**item, "queue_account_id": account, "queue_file": queue_path.name})
    return items


def discover_uploads(projects_root: Path, account_id: str = "") -> list[dict]:
    """Retourne les exports finaux et leur état d'envoi sans appeler YouTube."""
    records = []
    root = Path(projects_root)
    for project in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True):
        project_data, plan = _read_json(project / "project.json"), _read_json(project / "plan.json")
        queued = {}
        for item in _queue_items(project):
            key = str(Path(item.get("video") or "").resolve())
            previous = queued.get(key)
            # A confirmed upload takes precedence over pending/failed records.
            same_account = account_id and item.get("queue_account_id") == account_id
            previous_same = previous and account_id and previous.get("queue_account_id") == account_id
            if (previous is None or (same_account and not previous_same)
                    or (same_account == previous_same and item.get("status") == "completed")
                    or (same_account == previous_same and item.get("updated_at", "") > previous.get("updated_at", ""))):
                queued[key] = item
        videos = []
        for video in _video_files(project):
            meta = _metadata_for(project, video, project_data, plan)
            item = queued.get(str(video.resolve())) or {}
            state = str(item.get("status") or "ready")
            videos.append({
                "rel": video.relative_to(project).as_posix(), "name": video.name,
                "title": str(item.get("title") or meta["title"]), "thumbnail_rel": (Path(item["thumbnail"]).relative_to(project).as_posix() if item.get("thumbnail") and Path(item["thumbnail"]).is_file() and project in Path(item["thumbnail"]).parents else (Path(meta["thumbnail"]).relative_to(project).as_posix() if meta["thumbnail"] else "")),
                "size": video.stat().st_size, "status": state, "video_id": item.get("video_id"),
                "error": item.get("error"), "attempts": item.get("attempts", 0),
                "queue_account_id": str(item.get("queue_account_id") or ""),
                "thumbnail_status": item.get("thumbnail_status", "pending" if meta["thumbnail"] else "missing"),
                "content_type": meta.get("content_type", "long_video"),
            })
        if videos:
            records.append({"id": project.name, "name": str(project_data.get('titre_video') or project_data.get('titre') or project_data.get('sujet') or plan.get('sujet') or re.sub(r'_\d{9,}$', '', project.name).replace('_', ' ')),
                            "account_id": str(project_data.get("youtube_account_id") or ""),
                            "videos": videos})
    return records


def _title_key(value: str) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _duration_seconds(video: Path) -> float:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(video)],
            capture_output=True, text=True, timeout=12,
        )
        return max(0.0, float((result.stdout or "0").strip() or 0)) if result.returncode == 0 else 0.0
    except Exception:
        return 0.0


def _remote_library(account_id: str) -> dict:
    cached = _LIBRARY_CACHE.get(account_id)
    if cached and time.monotonic() - cached[0] < 180:
        return cached[1]
    from modules.youtube_analyzer.youtube_library import library
    result = library(500, account_id)
    _LIBRARY_CACHE[account_id] = (time.monotonic(), result)
    return result


def reconcile_youtube_status(projects: list[dict], account_id: str) -> dict:
    """Mark local exports against the chosen channel, with cautious title+duration matching."""
    account_id = str(account_id or "")
    try:
        remote = _remote_library(account_id)
    except Exception as exc:
        return {"ok": False, "erreur": str(exc), "projects": projects, "account_id": account_id}
    if not remote.get("ok"):
        return {"ok": False, "erreur": remote.get("erreur", "Bibliothèque YouTube indisponible."), "projects": projects,
                "account_id": account_id}
    channel = remote.get("channel") or {}
    library_videos = remote.get("videos") or []
    by_id = {str(v.get("id")): v for v in library_videos if v.get("id")}
    by_title: dict[str, list[dict]] = {}
    for v in library_videos:
        by_title.setdefault(_title_key(v.get("title", "")), []).append(v)
    from core import paths
    root = Path(paths.PROJECTS_DIR).resolve()
    for project in projects:
        project_path = (root / project["id"]).resolve()
        for item in project.get("videos", []):
            item["youtube_status"] = "not_found"
            item["youtube_status_label"] = "Non repérée sur cette chaîne"
            item["youtube_url"] = ""
            item["youtube_match"] = "none"
            queue_account = str(item.get("queue_account_id") or "")
            uploaded_id = str(item.get("video_id") or "")
            if queue_account == account_id and item.get("status") == "completed" and uploaded_id:
                remote_item = by_id.get(uploaded_id)
                item["youtube_status"] = "uploaded"
                thumb_state = str(item.get("thumbnail_status") or "pending")
                if thumb_state == "completed" and remote_item and remote_item.get("thumbnail_present"):
                    item["thumbnail_status_label"] = "Miniature envoyée et visible sur YouTube"
                    item["thumbnail_status"] = "completed"
                elif thumb_state == "completed":
                    item["thumbnail_status"] = "missing"
                    item["thumbnail_status_label"] = "Envoi accepté, miniature non visible dans l’audit YouTube"
                elif thumb_state in {"failed", "missing"}:
                    item["thumbnail_status_label"] = "Miniature à envoyer ou à réparer"
                elif remote_item and remote_item.get("thumbnail_present"):
                    item["thumbnail_status"] = "present"
                    item["thumbnail_status_label"] = "Image présente; envoi de la miniature personnalisée non confirmé"
                else:
                    item["thumbnail_status_label"] = "État de miniature à vérifier"
                item["youtube_status_label"] = "Déjà envoyée sur cette chaîne"
                item["youtube_url"] = str((remote_item or {}).get("url") or f"https://www.youtube.com/watch?v={uploaded_id}")
                item["youtube_match"] = "upload_id"
                item["remote_video_id"] = uploaded_id
                continue
            if queue_account == account_id and item.get("status") in {"running", "starting"}:
                item["youtube_status"] = "uploading"
                item["youtube_status_label"] = "Upload en cours"
                continue
            if queue_account == account_id and item.get("status") == "failed":
                item["youtube_status"] = "failed"
                item["youtube_status_label"] = "Échec précédent — tu peux réessayer"
                continue
            local_path = (project_path / str(item.get("rel") or "")).resolve()
            if project_path not in local_path.parents or not local_path.is_file():
                item["youtube_status"] = "unknown"
                item["youtube_status_label"] = "Fichier local introuvable"
                continue
            matches = by_title.get(_title_key(item.get("title", "")), [])
            if not matches:
                if int(channel.get("video_count") or 0) > len(library_videos) and len(library_videos) >= 500:
                    item["youtube_status"] = "outside_window"
                    item["youtube_status_label"] = "Absente des 500 dernières vidéos — à vérifier"
                else:
                    item["youtube_status"] = "not_uploaded"
                    item["youtube_status_label"] = "Pas encore envoyée sur cette chaîne"
                continue
            duration = _duration_seconds(local_path)
            close = [v for v in matches if duration and abs(float(v.get("duration_seconds") or 0) - duration) <= 2.0]
            if len(close) == 1:
                item["youtube_status"] = "possible"
                item["youtube_status_label"] = "Correspondance probable — vérifier avant renvoi"
                item["youtube_url"] = str(close[0].get("url") or "")
                item["youtube_match"] = "title_duration"
                item["remote_video_id"] = str(close[0].get("id") or "")
                item["thumbnail_status"] = "present" if close[0].get("thumbnail_present") else "missing"
                item["thumbnail_status_label"] = ("Miniature présente sur YouTube" if close[0].get("thumbnail_present")
                                                   else "Miniature absente sur YouTube")
            elif matches:
                item["youtube_status"] = "ambiguous"
                item["youtube_status_label"] = "Titre déjà présent — vérifie pour éviter un doublon"
                item["youtube_url"] = str(matches[0].get("url") or "")
                item["youtube_match"] = "title"
    return {"ok": True, "account_id": account_id, "channel": channel, "projects": projects,
            "checked_videos": len(library_videos), "library_complete": int(channel.get("video_count") or 0) <= len(library_videos)}


def retry_thumbnail_only(project: Path, relative_video: str, account_id: str,
                         video_id: str) -> dict:
    """Renvoie la miniature d'un MP4 déjà sur cette chaîne; ne renvoie jamais la vidéo."""
    project = Path(project).resolve()
    video = (project / str(relative_video or "")).resolve()
    if project not in video.parents or not video.is_file() or video.suffix.lower() != ".mp4":
        return {"ok": False, "erreur": "Vidéo locale introuvable."}
    if video not in _video_files(project):
        return {"ok": False, "erreur": "Seuls les exports finaux du projet sont acceptés."}
    safe_id = str(video_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,}", safe_id):
        return {"ok": False, "erreur": "Identifiant YouTube invalide."}
    try:
        remote = _remote_library(account_id)
    except Exception as exc:
        return {"ok": False, "erreur": f"Impossible de vérifier la chaîne : {exc}"}
    match = next((item for item in remote.get("videos", []) if str(item.get("id") or "") == safe_id), None)
    if not match:
        return {"ok": False, "erreur": "Cette vidéo n’a pas été confirmée dans la bibliothèque de la chaîne sélectionnée."}
    project_data, plan = _read_json(project / "project.json"), _read_json(project / "plan.json")
    meta = _metadata_for(project, video, project_data, plan)
    thumbnail = Path(meta.get("thumbnail") or "")
    if not thumbnail.is_file():
        return {"ok": False, "erreur": "Miniature locale introuvable."}
    if thumbnail.stat().st_size > 50 * 1024 * 1024:
        return {"ok": False, "erreur": "La miniature dépasse la limite YouTube de 50 Mo."}
    from modules.youtube_analyzer.youtube_upload import executer_lot_upload, _write_json_atomic
    state_path = project / f"youtube_thumbnail_retry_{_title_key(account_id)[:18]}_{safe_id}.json"
    item = {
        "index": 1, "video": str(video), "thumbnail": str(thumbnail),
        "thumbnail_status": "pending", "thumbnail_attempts": 0,
        "title": str(match.get("title") or meta["title"]),
        "description": "", "tags": [], "publish_at": None,
        "status": "completed", "attempts": 0, "video_id": safe_id,
        "url": str(match.get("url") or f"https://www.youtube.com/watch?v={safe_id}"),
        "error": None, "updated_at": "",
    }
    _write_json_atomic(state_path, {
        "version": 1, "account_id": str(account_id), "status": "recoverable",
        "created_at": "", "updated_at": "", "videos": [item],
    })
    result = executer_lot_upload(state_path)
    status = result.get("thumbnails_completed", 0) == 1
    return {"ok": status, "thumbnail_ok": status, "video_uploaded": False,
            "video_id": safe_id, "url": item["url"], "state": str(state_path),
            "erreur": "" if status else "La miniature n’a pas été confirmée. Consulte l’état de reprise.",
            "upload": result}


def prepare_single_upload(project: Path, relative_video: str, account_id: str,
                          force_possible_duplicate: bool = False, thumbnail_rel: str = "") -> dict:
    """Create/reuse a resumable single-video queue, including its project thumbnail."""
    project = Path(project).resolve()
    video = (project / str(relative_video or "")).resolve()
    if project not in video.parents or not video.is_file() or video.suffix.lower() != ".mp4":
        return {"ok": False, "erreur": "Vidéo finale introuvable dans ce projet."}
    if video not in _video_files(project):
        return {"ok": False, "erreur": "Seuls les exports finaux de l’Atelier peuvent être envoyés."}
    project_data, plan = _read_json(project / "project.json"), _read_json(project / "plan.json")
    meta = _metadata_for(project, video, project_data, plan)
    if thumbnail_rel:
        chosen = (project / str(thumbnail_rel)).resolve()
        if project not in chosen.parents or not chosen.is_file() or chosen.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            return {"ok": False, "thumbnail_missing": True, "erreur": "La miniature choisie est introuvable ou son format n’est pas accepté."}
        meta["thumbnail"] = str(chosen)
    thumb = Path(meta.get("thumbnail") or "")
    if not thumb.is_file():
        return {"ok": False, "thumbnail_missing": True, "erreur": "Miniature introuvable. Génère ou ajoute la miniature au projet avant l’envoi."}
    if thumb.stat().st_size > 50 * 1024 * 1024:
        return {"ok": False, "thumbnail_missing": True, "erreur": "La miniature dépasse 50 Mo. Réexporte-la plus légère avant l’envoi."}
    current = _queue_items(project)
    for item in current:
        if str(Path(item.get("video") or "").resolve()) == str(video) and item.get("queue_account_id") == account_id:
            if item.get("status") == "completed":
                return {"ok": False, "already_uploaded": True, "url": item.get("url"),
                        "erreur": "Cette vidéo est déjà marquée comme envoyée sur le compte sélectionné."}
            if item.get("status") == "running":
                return {"ok": False, "already_running": True, "erreur": "L’envoi de cette vidéo est déjà en cours."}
    if not force_possible_duplicate:
        remote = _remote_library(account_id)
        if remote.get("ok"):
            key = _title_key(meta["title"])
            candidates = [v for v in remote.get("videos", []) if _title_key(v.get("title", "")) == key]
            duration = _duration_seconds(video)
            same = [v for v in candidates if duration and abs(float(v.get("duration_seconds") or 0) - duration) <= 2]
            if same:
                return {"ok": False, "possible_duplicate": True, "url": same[0].get("url"),
                        "matches": len(same),
                        "erreur": "Une vidéo avec le même titre et une durée proche existe déjà sur cette chaîne. Vérifie-la avant de forcer un nouvel envoi."}
            if int((remote.get("channel") or {}).get("video_count") or 0) > len(remote.get("videos") or []) and len(remote.get("videos") or []) >= 500:
                return {"ok": False, "possible_duplicate": True,
                        "erreur": "La chaîne contient plus de 500 vidéos : l’historique complet n’a pas pu être contrôlé. Vérifie le titre sur YouTube avant de forcer l’envoi."}
    signature = hashlib.sha256(f"{account_id}|{video.relative_to(project).as_posix()}".encode("utf-8")).hexdigest()[:16]
    queue_path = project / f"youtube_upload_one_{signature}.json"
    state = initialiser_lot_upload([{"video": str(video), **meta}], queue_path, account_id=account_id)
    if str(state.get("account_id") or "") != account_id:
        return {"ok": False, "erreur": "La file existante est liée à un autre compte YouTube."}
    return {"ok": True, "queue": str(queue_path), "title": meta["title"],
            "thumbnail": thumb.relative_to(project).as_posix(), "account_id": account_id}


def prepare_upload_queue(project: Path, account_id: str) -> dict:
    """Crée une file atomique pour les exports du projet, sans les envoyer."""
    project = Path(project)
    data, plan = _read_json(project / "project.json"), _read_json(project / "plan.json")
    from modules.video.exact_duration import project_timing_error
    if project_timing_error(data):
        return {"ok": False, "erreur": project_timing_error(data)}
    queue_path = project / "youtube_upload_queue.json"
    elements = []
    for video in _video_files(project):
        meta = _metadata_for(project, video, data, plan)
        elements.append({"video": str(video), **meta})
    if not elements:
        return {"ok": False, "erreur": "Aucune vidéo finale trouvée."}
    state = initialiser_lot_upload(elements, queue_path, account_id=account_id)
    # Une file ancienne sans compte est mise à niveau explicitement.
    if not state.get("account_id"):
        state["account_id"] = account_id
        from modules.youtube_analyzer.youtube_upload import _write_json_atomic
        _write_json_atomic(queue_path, state)
    return {"ok": True, "queue": str(queue_path), "total": len(state.get("videos", [])), "account_id": state.get("account_id")}


def prepare_scheduled_upload(project: Path, account_id: str, relative_video: str, publish_at: str,
                             thumbnail_rel: str = "") -> dict:
    """Prépare une seule vidéo pour publication YouTube à une date précise.

    La planification est confiée à YouTube après l'envoi immédiat en privé :
    le PC peut donc être éteint une fois l'upload confirmé.
    """
    project = Path(project).resolve()
    candidate = (project / relative_video).resolve()
    if project not in candidate.parents or not candidate.is_file() or candidate.suffix.lower() != ".mp4":
        return {"ok": False, "erreur": "Vidéo finale introuvable."}
    try:
        from datetime import datetime
        when = datetime.fromisoformat(str(publish_at).replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.astimezone()
        if when <= datetime.now(when.tzinfo):
            return {"ok": False, "erreur": "Choisis une heure future."}
        publish_iso = when.astimezone().isoformat()
    except (TypeError, ValueError):
        return {"ok": False, "erreur": "Date de programmation invalide."}
    data, plan = _read_json(project / "project.json"), _read_json(project / "plan.json")
    queue = project / f"youtube_scheduled_{candidate.stem}.json"
    from modules.video.exact_duration import project_timing_error
    if project_timing_error(data):
        return {"ok": False, "erreur": project_timing_error(data)}
    meta = _metadata_for(project, candidate, data, plan)
    if thumbnail_rel:
        chosen = (project / str(thumbnail_rel)).resolve()
        if project not in chosen.parents or not chosen.is_file() or chosen.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            return {"ok": False, "thumbnail_missing": True, "erreur": "La miniature choisie est introuvable ou son format n’est pas accepté."}
        meta["thumbnail"] = str(chosen)
    state = initialiser_lot_upload([{ "video": str(candidate), **meta, "publish_at": publish_iso}], queue, account_id=account_id)
    return {"ok": True, "queue": str(queue), "publish_at": publish_iso, "title": meta["title"]}
