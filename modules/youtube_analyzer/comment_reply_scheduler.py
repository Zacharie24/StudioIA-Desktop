# -*- coding: utf-8 -*-
"""Persistent, idempotent YouTube replies sent only after a target is public."""
from __future__ import annotations

import json
import hashlib
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import DATA_DIR

ROOT = Path(DATA_DIR) / "data" / "youtube_comment_replies"
QUEUE_PATH = ROOT / "queue.json"
LEDGER_PATH = ROOT / "sent.json"
_LOCK = threading.RLock()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None
POLL_SECONDS = 15 * 60


def _read(path: Path, default: dict | None = None) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else (default or {})
    except (OSError, ValueError, TypeError):
        return default or {}


def _write(path: Path, data: dict) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _sent_key(account_id: str, comment_id: str) -> str:
    # Keep the same ledger key as the reviewed/manual reply workflow.
    return hashlib.sha256(f"{account_id or 'default'}:{comment_id}".encode()).hexdigest()


def queued_or_sent_comment_ids(account_id: str = "") -> set[str]:
    """Used by campaign planning to avoid assigning one request twice."""
    with _LOCK:
        queue = _read(QUEUE_PATH, {"jobs": []}).get("jobs", [])
        sent = _read(LEDGER_PATH, {"sent": {}}).get("sent", {})
    found = {str(j.get("source_comment_id")) for j in queue
             if j.get("source_comment_id") and j.get("status") not in {"cancelled", "failed_permanent"}
             and (not account_id or j.get("account_id") == account_id)}
    found.update(str(v.get("source_comment_id", "")) for k, v in sent.items()
                 if v.get("source_comment_id") and (not account_id or v.get("account_id") == account_id))
    return found


def was_replied(account_id: str, comment_id: str) -> bool:
    """Check the shared reply ledger, including pre-normalization default keys."""
    with _LOCK:
        sent = _read(LEDGER_PATH, {"sent": {}}).get("sent", {})
    if _sent_key(account_id, comment_id) in sent:
        return True
    legacy = hashlib.sha256(f":{comment_id}".encode()).hexdigest()
    return account_id in {"", "default"} and legacy in sent


def enqueue_reply(*, account_id: str, target_video_id: str, target_title: str,
                  not_before: str = "", source_comment_id: str = "",
                  person_handle: str = "", language: str = "fr",
                  reply_text: str = "", source: str = "automation") -> dict[str, Any]:
    """Persist an automatic reply; does not publish it immediately."""
    account_id = str(account_id or "default").strip()
    target_video_id = str(target_video_id or "").strip()
    source_comment_id = str(source_comment_id or "").strip()
    person_handle = str(person_handle or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", target_video_id):
        return {"ok": False, "error": "Identifiant de vidéo cible invalide."}
    if not source_comment_id and not re.fullmatch(r"@?[A-Za-z0-9._-]{2,100}", person_handle):
        return {"ok": False, "error": "Ajoute un @handle exact ou un identifiant de commentaire connu."}
    if len(reply_text) > 1000:
        return {"ok": False, "error": "La réponse dépasse 1 000 caractères."}
    with _LOCK:
        queue = _read(QUEUE_PATH, {"version": 1, "jobs": []})
        ledger = _read(LEDGER_PATH, {"sent": {}}).get("sent", {})
        jobs = queue.setdefault("jobs", [])
        for job in jobs:
            same_source = ((source_comment_id and job.get("source_comment_id") == source_comment_id)
                           or (not source_comment_id and job.get("person_handle", "").casefold() == person_handle.casefold()
                               and job.get("target_video_id") == target_video_id))
            if job.get("account_id") == account_id and same_source and job.get("status") not in {"cancelled", "failed_permanent"}:
                return {"ok": True, "duplicate": True, "job_id": job["job_id"], "status": job.get("status")}
        if source_comment_id and (_sent_key(account_id, source_comment_id) in ledger
                                  or (account_id == "default" and hashlib.sha256(f":{source_comment_id}".encode()).hexdigest() in ledger)):
            return {"ok": True, "duplicate": True, "status": "already_sent"}
        job_id = f"ytreply-{int(time.time() * 1000)}-{len(jobs) + 1}"
        job = {"job_id": job_id, "account_id": account_id, "target_video_id": target_video_id,
               "target_title": str(target_title or "")[:200],
               "target_url": f"https://youtu.be/{target_video_id}",
               "source_comment_id": source_comment_id, "person_handle": person_handle,
               "language": language if language in {"fr", "en", "ht"} else "fr",
               "reply_text": str(reply_text or "").strip(), "source": source,
               "not_before": str(not_before or ""), "status": "waiting_public",
               "attempts": 0, "created_at": _utc_now().isoformat(), "last_checked_at": ""}
        jobs.append(job)
        _write(QUEUE_PATH, queue)
    return {"ok": True, "job_id": job_id, "status": job["status"]}


def _public_video(youtube, video_id: str) -> bool:
    items = youtube.videos().list(part="status", id=video_id, maxResults=1).execute().get("items", [])
    return bool(items and items[0].get("status", {}).get("privacyStatus") == "public")


def _resolve_source_comment(youtube, job: dict) -> str:
    if job.get("source_comment_id"):
        page = youtube.comments().list(part="snippet", id=job["source_comment_id"], maxResults=1).execute()
        return job["source_comment_id"] if page.get("items") else ""
    from modules.youtube_analyzer.comment_reply_workflow import (
        _owned_videos, _handle_channel_id, _find_comments,
    )
    _, videos = _owned_videos(youtube)
    handle = job.get("person_handle", "")
    channel_id = _handle_channel_id(youtube, handle)
    if not channel_id:
        raise RuntimeError("Le @handle n’a pas pu être résolu en un compte YouTube unique.")
    comments = _find_comments(youtube, {"person": handle, "comment": ""}, channel_id, videos)
    comments.sort(key=lambda c: c.get("published_at", ""), reverse=True)
    # Do not reuse comment IDs already queued/sent for this account.
    sent_ids = queued_or_sent_comment_ids(job.get("account_id", ""))
    ledger = _read(LEDGER_PATH, {"sent": {}}).get("sent", {})
    comments = [c for c in comments if _sent_key(job.get("account_id", "default"), c.get("comment_id", "")) not in ledger]
    candidates = [c for c in comments if c.get("comment_id") and c["comment_id"] not in sent_ids]
    if not candidates:
        # The audit archive may not contain every recent upload. Search a
        # bounded set of the channel's newest videos before leaving the job
        # pending; use channel IDs, never display-name guesses.
        for video in videos[:100]:
            try:
                response = youtube.commentThreads().list(
                    part="snippet", videoId=video["id"], maxResults=100,
                    textFormat="plainText").execute()
            except Exception:
                continue
            for thread in response.get("items", []):
                comment = thread.get("snippet", {}).get("topLevelComment", {})
                sn = comment.get("snippet", {})
                comment_id = str(comment.get("id") or "")
                if (sn.get("authorChannelId", {}).get("value") == channel_id and comment_id
                        and comment_id not in sent_ids
                        and _sent_key(job.get("account_id", "default"), comment_id) not in ledger):
                    candidates.append({"comment_id": comment_id,
                                       "text": sn.get("textOriginal") or sn.get("textDisplay") or "",
                                       "published_at": sn.get("publishedAt", "")})
            if candidates:
                break
        candidates.sort(key=lambda c: c.get("published_at", ""), reverse=True)
    if not candidates:
        return ""
    try:
        from modules.youtube_analyzer.comment_analyzer import _est_demande_priere
        prayer_candidates = [c for c in candidates if _est_demande_priere(c.get("text", ""))]
    except Exception:
        prayer_candidates = []
    return (prayer_candidates or candidates)[0]["comment_id"]


def _send_due(job: dict) -> tuple[str, str]:
    if job.get("not_before"):
        try:
            due = datetime.fromisoformat(job["not_before"].replace("Z", "+00:00"))
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            if _utc_now() < due:
                return "waiting_public", "L’heure de publication prévue n’est pas encore arrivée."
        except (ValueError, TypeError):
            pass
    from modules.youtube_analyzer.comment_reply_workflow import _youtube
    youtube = _youtube(job.get("account_id", "default"))
    if not _public_video(youtube, job["target_video_id"]):
        return "waiting_public", "La vidéo cible n’est pas encore publique."
    comment_id = _resolve_source_comment(youtube, job)
    if not comment_id:
        return "waiting_comment", "Commentaire absent, supprimé ou déjà répondu; nouvelle vérification ultérieure."
    # Check again immediately before the public write.
    from modules.youtube_analyzer.comment_reply_workflow import LEDGER_PATH as REPLY_LEDGER
    ledger = _read(REPLY_LEDGER, {"sent": {}}).get("sent", {})
    key = _sent_key(job.get("account_id", "default"), comment_id)
    legacy_default_key = hashlib.sha256(f":{comment_id}".encode()).hexdigest()
    if key in ledger or (job.get("account_id", "default") in {"", "default"} and legacy_default_key in ledger):
        return "sent", "Cette demande a déjà reçu une réponse Studio IA."
    text = job.get("reply_text", "").strip()
    if not text:
        text = generate_reply(job.get("language", "fr"), job.get("target_title", ""), job["target_url"])
    response = youtube.comments().insert(part="snippet", body={"snippet": {
        "parentId": comment_id, "textOriginal": text}}).execute()
    ledger[key] = {"reply_id": response.get("id", ""), "account_id": job.get("account_id", "default"),
                   "source_comment_id": comment_id, "target_id": job["target_video_id"],
                   "sent_at": _utc_now().isoformat(), "source": job.get("source", "")}
    _write(REPLY_LEDGER, {"sent": ledger})
    job["source_comment_id"] = comment_id
    return "sent", "Réponse publiée sous le commentaire ciblé."


def process_once() -> dict[str, int]:
    """Run one bounded queue pass; safe to call from tests or the worker."""
    counts = {"checked": 0, "sent": 0, "waiting": 0, "failed": 0}
    with _LOCK:
        queue = _read(QUEUE_PATH, {"version": 1, "jobs": []})
        jobs = queue.get("jobs", [])
    dirty = False
    for job in jobs:
        if job.get("status") in {"sent", "cancelled", "failed_permanent"}:
            continue
        counts["checked"] += 1
        job["last_checked_at"] = _utc_now().isoformat()
        try:
            status, message = _send_due(job)
            if status == "sent":
                job["status"] = "sent"
                job["sent_at"] = _utc_now().isoformat()
                job["last_message"] = message
                counts["sent"] += 1
            else:
                job["status"] = status
                job["last_message"] = message
                counts["waiting"] += 1
        except Exception as exc:
            if isinstance(exc, RuntimeError) and "youtube.force-ssl" in str(exc):
                # A missing consent scope is an authorization wait, not a
                # failed comment. Preserve the job indefinitely until OAuth is
                # reconnected; do not burn the retry budget every 15 minutes.
                job["status"] = "waiting_authorization"
                job["last_message"] = str(exc)[:500]
                job["last_error"] = ""
                counts["waiting"] += 1
                dirty = True
                continue
            job["attempts"] = int(job.get("attempts", 0)) + 1
            job["status"] = "failed_permanent" if job["attempts"] >= 12 else "retry"
            job["last_error"] = f"{type(exc).__name__}: {exc}"[:500]
            counts["failed"] += 1
        dirty = True
    if dirty:
        with _LOCK:
            _write(QUEUE_PATH, queue)
    return counts


def list_jobs(limit: int = 100) -> list[dict[str, Any]]:
    with _LOCK:
        jobs = _read(QUEUE_PATH, {"jobs": []}).get("jobs", [])
    return [{k: v for k, v in job.items() if k != "reply_text"} for job in jobs[-max(1, min(limit, 500)):]][::-1]


def generate_reply(language: str, target_title: str, target_url: str) -> str:
    """Répond à la demande en reliant vers une prière collective pertinente."""
    language = language if language in {"fr", "en", "ht"} else "fr"
    lang_name = {"fr": "français", "en": "English", "ht": "kreyòl ayisyen"}[language]
    prompt = (f"Rédige une réponse publique YouTube très courte en {lang_name} à une personne ayant demandé une prière. "
              "Ton chaleureux et naturel. Ne mentionne ni nom, ni détail personnel, ni contenu exact de sa demande. "
              "Dis que sa demande a inspiré une prière destinée aussi aux autres personnes vivant une situation semblable; "
              "ne prétends pas que la vidéo a été créée exclusivement pour elle et ne promets aucun résultat. "
              f"Ajoute exactement ce lien à la fin : {target_url}. Titre facultatif à ne pas recopier: {target_title}. "
              "Réponds uniquement avec le texte final, 2 phrases maximum.")
    try:
        from modules.llm import appeler_llm
        value = str(appeler_llm(prompt, temperature=0.55, max_tokens=120, timeout=60)).strip()
        value = re.sub(r"https?://\S+", "", value).strip().strip('"“” ')
        value = re.sub(r"\s+", " ", value)
        if value and len(value) <= 500:
            return f"{value} {target_url}"
    except Exception:
        pass
    templates = {
        "fr": "Ta demande a inspiré cette prière, qui peut aussi accompagner d’autres personnes vivant une situation semblable. Que Dieu t’accompagne.",
        "en": "Your request inspired this prayer, which may also encourage others facing a similar situation. May God be with you.",
        "ht": "Demann ou te enspire priyè sa a, ki kapab ankouraje lòt moun k ap travèse yon sitiyasyon menm jan an tou. Bondye avèk ou.",
    }
    return f"{templates[language]} {target_url}"


def _worker() -> None:
    while not _STOP.is_set():
        try:
            process_once()
        except Exception:
            pass
        _STOP.wait(POLL_SECONDS)


def start_worker() -> None:
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return
    _STOP.clear()
    _THREAD = threading.Thread(target=_worker, name="youtube-comment-replies", daemon=True)
    _THREAD.start()


def stop_worker() -> None:
    _STOP.set()
