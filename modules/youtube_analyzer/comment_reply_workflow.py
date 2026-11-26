# -*- coding: utf-8 -*-
"""Prepare and publish reviewed replies that link assigned YouTube videos.

The workflow deliberately separates preview from publication. No reply is sent
while parsing a mapping file or finding matching comments.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import secrets
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import DATA_DIR

STATE_DIR = Path(DATA_DIR) / "data" / "youtube_comment_replies"
DRAFT_DIR = STATE_DIR / "drafts"
LEDGER_PATH = STATE_DIR / "sent.json"
MAX_ROWS = 100
MAX_SCAN_VIDEOS = 300


def _norm(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^a-z0-9@]+", "", text)


def parse_mapping(text: str, filename: str = "") -> list[dict[str, str]]:
    """Accept CSV/TSV headers or simple pipe-delimited TXT rows.

    Required columns: video (assigned video title or URL), person (commenter
    handle/name). Optional: source_video, comment (disambiguating excerpt),
    message (custom response body).
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Le fichier est vide.")
    if len(raw) > 500_000:
        raise ValueError("Le fichier dépasse la limite de 500 Ko.")
    if filename.lower().endswith((".csv", ".tsv")) or any(x in raw.splitlines()[0].lower() for x in ("video,", "video\t", "titre,")):
        try:
            dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.DictReader(raw.splitlines(), dialect=dialect))
        normalized = []
        aliases = {"video": ("video", "titre", "titre_video", "video_attribuee", "vidéo"),
                   "person": ("person", "personne", "commenter", "nom", "handle", "compte"),
                   "source_video": ("source_video", "video_commentaire", "commentaire_sur", "source"),
                   "comment": ("comment", "extrait", "commentaire", "texte_commentaire"),
                   "message": ("message", "reponse", "réponse", "message_personnalise")}
        for row in rows:
            row_keys = {_norm(k): v for k, v in row.items() if k}
            item = {}
            for key, names in aliases.items():
                item[key] = next((str(row_keys.get(_norm(n), "") or "").strip() for n in names
                                  if row_keys.get(_norm(n))), "")
            normalized.append(item)
    else:
        normalized = []
        for line_no, line in enumerate(raw.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line_no == 1 and _norm(line).startswith("video"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 2:
                raise ValueError(f"Ligne {line_no}: utilise Titre vidéo | @personne | vidéo source facultative | extrait facultatif | réponse facultative.")
            parts += [""] * (5 - len(parts))
            normalized.append(dict(zip(("video", "person", "source_video", "comment", "message"), parts[:5])))
    normalized = [r for r in normalized if r.get("video") and r.get("person")]
    if not normalized:
        raise ValueError("Aucune ligne valide. Chaque ligne doit contenir la vidéo attribuée et le nom/@handle.")
    if len(normalized) > MAX_ROWS:
        raise ValueError(f"Maximum {MAX_ROWS} attributions par fichier.")
    return normalized


def _youtube(account_id: str):
    from modules.youtube_analyzer.youtube_upload import _get_access_token, _build_credentials
    token = _get_access_token(account_id)
    if not token:
        raise RuntimeError("Compte YouTube non connecté ou autorisation expirée.")
    token_file = _token_file(account_id)
    scopes = []
    try:
        scopes = json.loads(token_file.read_text(encoding="utf-8")).get("scopes", [])
    except Exception:
        pass
    # YouTube's commentThreads/comments endpoints explicitly require
    # youtube.force-ssl. The broader `youtube` grant can appear in token
    # metadata yet still be rejected by these endpoints; verify the exact
    # scope and ask for reconnect instead of silently treating 403 as no hit.
    if "https://www.googleapis.com/auth/youtube.force-ssl" not in scopes:
        raise RuntimeError("Portée YouTube youtube.force-ssl absente : reconnecte le compte pour autoriser la lecture et les réponses aux commentaires.")
    from googleapiclient.discovery import build
    client = build("youtube", "v3", credentials=_build_credentials(token), cache_discovery=False)
    if hasattr(client._http, "timeout"):
        client._http.timeout = 20
    return client


def _token_file(account_id: str) -> Path:
    from modules.youtube_analyzer.youtube_accounts import token_path
    return token_path(account_id)


def _owned_videos(youtube, limit: int = 500) -> tuple[dict[str, Any], list[dict[str, str]]]:
    channels = youtube.channels().list(part="snippet,contentDetails", mine=True, maxResults=1).execute().get("items", [])
    if not channels:
        raise RuntimeError("Aucune chaîne n’est associée à ce compte Google.")
    channel = channels[0]
    uploads = channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    videos = []
    token = None
    while uploads and len(videos) < limit:
        page = youtube.playlistItems().list(part="snippet,contentDetails", playlistId=uploads,
                                            maxResults=min(50, limit-len(videos)), pageToken=token).execute()
        for item in page.get("items", []):
            sn = item.get("snippet", {})
            vid = item.get("contentDetails", {}).get("videoId")
            if vid:
                videos.append({"id": vid, "title": sn.get("title", ""),
                               "url": f"https://www.youtube.com/watch?v={vid}"})
        token = page.get("nextPageToken")
        if not token:
            break
    return channel, videos


def _video_id(value: str, videos: list[dict[str, str]]) -> str | None:
    raw = value.strip()
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/|embed/))([A-Za-z0-9_-]{11})", raw)
    if m:
        return next((v["id"] for v in videos if v["id"] == m.group(1)), None)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
        return next((v["id"] for v in videos if v["id"] == raw), None)
    matches = [v for v in videos if _norm(v["title"]) == _norm(raw)]
    return matches[0]["id"] if len(matches) == 1 else None


def _handle_channel_id(youtube, person: str) -> str:
    handle = person.strip().split()[0]
    if not handle.startswith("@"):
        return ""
    try:
        items = youtube.channels().list(part="id", forHandle=handle.lstrip("@")).execute().get("items", [])
        return items[0].get("id", "") if items else ""
    except Exception:
        return ""


def _archive_video_ids() -> set[str]:
    from modules.youtube_analyzer.comment_analyzer import ARCHIVE_FILE
    try:
        obj = json.loads(Path(ARCHIVE_FILE).read_text(encoding="utf-8"))
        return {str(c.get("video_id")) for c in obj.get("comments", []) if c.get("video_id")}
    except Exception:
        return set()


def _find_comments(youtube, row: dict[str, str], person_channel_id: str,
                   videos: list[dict[str, str]]) -> list[dict[str, str]]:
    from modules.youtube_analyzer.comment_analyzer import ARCHIVE_FILE
    archive = {}
    try:
        archive = json.loads(Path(ARCHIVE_FILE).read_text(encoding="utf-8"))
    except Exception:
        pass
    person_key = _norm(row["person"])
    archived_candidates = []
    for c in archive.get("comments", []):
        author_match = (_norm(c.get("auteur", "")) == person_key or
                        (row["person"].startswith("@") and _norm(c.get("auteur", "")) == person_key.lstrip("@")))
        if author_match and c.get("video_id"):
            archived_candidates.append(str(c["video_id"]))
    if person_channel_id:
        # A handle may differ from the display name stored by the old archive;
        # scan the archived video IDs and use the authoritative channel ID.
        archived_candidates.extend(str(c.get("video_id")) for c in archive.get("comments", []) if c.get("video_id"))
    if row.get("source_video"):
        src = row["source_video"].strip()
        m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/|embed/))([A-Za-z0-9_-]{11})", src)
        source_id = m.group(1) if m else (src if re.fullmatch(r"[A-Za-z0-9_-]{11}", src) else "")
        if not source_id:
            source_id = _video_id(src, videos) or ""
        if source_id:
            archived_candidates = [source_id]
        else:
            raise RuntimeError("VIDEO_SOURCE n’a pas été retrouvée dans cette chaîne. Utilise son URL YouTube complète ou un titre exact.")
    candidate_ids = list(dict.fromkeys(archived_candidates))[:MAX_SCAN_VIDEOS]
    if not candidate_ids:
        raise RuntimeError("Aucun commentaire archivé pour cette personne. Lance d’abord l’audit des commentaires ou précise VIDEO_SOURCE dans le fichier.")
    found = []
    excerpt = _norm(row.get("comment", ""))
    for video_id in candidate_ids:
        token = None
        while True:
            try:
                page = youtube.commentThreads().list(part="snippet", videoId=video_id, maxResults=100,
                                                     textFormat="plainText", pageToken=token).execute()
            except Exception:
                break
            for thread in page.get("items", []):
                comment = thread.get("snippet", {}).get("topLevelComment", {})
                sn = comment.get("snippet", {})
                author_id = sn.get("authorChannelId", {}).get("value", "")
                name = sn.get("authorDisplayName", "")
                match_person = ((person_channel_id and author_id == person_channel_id) or
                                _norm(name) == person_key.lstrip("@"))
                text = sn.get("textOriginal") or sn.get("textDisplay") or ""
                if match_person and (not excerpt or excerpt in _norm(text)):
                    found.append({"comment_id": comment.get("id", ""), "video_id": video_id,
                                  "author": name, "text": text, "published_at": sn.get("publishedAt", "")})
            token = page.get("nextPageToken")
            if not token:
                break
    return found


def _sent_keys() -> set[str]:
    try:
        data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
        return set(data.get("sent", {}).keys())
    except Exception:
        return set()


def _key(account_id: str, comment_id: str, target_id: str) -> str:
    # One public reply maximum per source comment/account, even if a later file
    # maps that same comment to a different target video.
    return hashlib.sha256(f"{account_id or 'default'}:{comment_id}".encode()).hexdigest()


def _response(row: dict[str, str], comment: dict[str, str], target: dict[str, str]) -> str:
    if row.get("message"):
        message = row["message"].strip()
        return message.replace("{titre}", target["title"]).replace("{lien}", target["url"]).replace("{personne}", comment["author"])
    lower = comment["text"].casefold()
    theme = next((label for words, label in [
        (("malad", "guérison", "guerison", "santé", "sante"), "votre demande de guérison"),
        (("famille", "enfant", "mari", "épouse", "epouse"), "votre demande pour votre famille"),
        (("travail", "emploi", "financ", "argent"), "votre demande concernant le travail et les finances"),
        (("peur", "angoisse", "anxiété", "anxiete", "paix", "sommeil"), "votre demande de paix et de réconfort"),
    ] if any(w in lower for w in words)), "votre demande de prière")
    if re.search(r"\b(the|and|please|pray|prayer|god|family|healing)\b", lower):
        return f"Hello {comment['author']}, I kept {theme} in mind while preparing “{target['title']}.” You can watch it here: {target['url']} May God be with you."
    if re.search(r"\b(mwen|tanpri|bondye|lapriyè|fanmi|geri|pitit)\b", lower):
        return f"Bonjou {comment['author']}, mwen te sonje {theme} pandan m t ap prepare « {target['title']} ». Men videyo a: {target['url']} Bondye avèk ou."
    return f"Bonjour {comment['author']}, j’ai pensé à {theme} en préparant « {target['title']} ». Vous pouvez l’écouter ici : {target['url']} Que Dieu vous accompagne."


def prepare_batch(text: str, filename: str, account_id: str = "") -> dict[str, Any]:
    rows = parse_mapping(text, filename)
    youtube = _youtube(account_id)
    channel, videos = _owned_videos(youtube)
    sent = _sent_keys()
    results = []
    for index, row in enumerate(rows):
        target_id = _video_id(row["video"], videos)
        target = next((v for v in videos if v["id"] == target_id), None)
        item = {"row": index, "target": row["video"], "person": row["person"], "status": "error"}
        if not target:
            title_matches = [v for v in videos if _norm(v["title"]) == _norm(row["video"])]
            item["reason"] = "Vidéo cible introuvable dans cette chaîne." if not title_matches else "Plusieurs vidéos ont ce titre : utilise son URL YouTube pour lever l’ambiguïté."
            results.append(item); continue
        person_id = _handle_channel_id(youtube, row["person"])
        try:
            comments = _find_comments(youtube, row, person_id, videos)
        except Exception as exc:
            item["reason"] = str(exc); results.append(item); continue
        if len(comments) != 1:
            item["status"] = "ambiguous" if comments else "not_found"
            item["reason"] = (f"{len(comments)} commentaires correspondent. Ajoute VIDEO_SOURCE ou un extrait de commentaire pour identifier le bon." if comments else "Aucun commentaire correspondant trouvé.")
            item["matches"] = [{"source_video": c["video_id"], "date": c["published_at"], "excerpt": c["text"][:240]} for c in comments[:10]]
            results.append(item); continue
        comment = comments[0]
        ledger_key = _key(account_id, comment["comment_id"], target["id"])
        legacy_default_key = hashlib.sha256(f":{comment['comment_id']}".encode()).hexdigest()
        if ledger_key in sent or (account_id in {"", "default"} and legacy_default_key in sent):
            item.update(status="already_sent", reason="Réponse déjà envoyée par Studio IA.")
            results.append(item); continue
        item.update(status="ready", source_video=comment["video_id"], source_comment=comment["text"],
                    author=comment["author"], target_id=target["id"], target_title=target["title"],
                    target_url=target["url"], comment_id=comment["comment_id"],
                    reply=_response(row, comment, target))
        results.append(item)
    batch_id = secrets.token_urlsafe(18)
    DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    draft = {"batch_id": batch_id, "account_id": account_id, "channel_id": channel.get("id"),
             "channel_title": channel.get("snippet", {}).get("title", ""), "created_at": datetime.now(timezone.utc).isoformat(),
             "items": results}
    (DRAFT_DIR / f"{batch_id}.json").write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "batch_id": batch_id, "channel": draft["channel_title"], "items": results,
            "ready": sum(x["status"] == "ready" for x in results)}


def publish_batch(batch_id: str, rows: list[int], confirm: bool,
                  replies: dict[str, str] | None = None) -> dict[str, Any]:
    if not confirm:
        return {"ok": False, "erreur": "Confirme explicitement l’envoi public des réponses."}
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,40}", str(batch_id or "")):
        return {"ok": False, "erreur": "Identifiant de préparation invalide."}
    draft_path = DRAFT_DIR / f"{batch_id}.json"
    try:
        draft = json.loads(draft_path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "erreur": "Préparation introuvable ou expirée."}
    youtube = _youtube(draft.get("account_id", ""))
    sent = {}
    try:
        sent = json.loads(LEDGER_PATH.read_text(encoding="utf-8")).get("sent", {})
    except Exception:
        pass
    results = []
    for index in sorted(set(int(i) for i in rows)):
        if index < 0 or index >= len(draft["items"]):
            continue
        item = draft["items"][index]
        if item.get("status") != "ready":
            results.append({"row": index, "ok": False, "erreur": "Cette ligne n’est pas publiable."}); continue
        key = _key(draft.get("account_id", ""), item["comment_id"], item["target_id"])
        legacy_default_key = hashlib.sha256(f":{item['comment_id']}".encode()).hexdigest()
        if key in sent or (draft.get("account_id", "") in {"", "default"} and legacy_default_key in sent):
            results.append({"row": index, "ok": False, "erreur": "Déjà envoyé."}); continue
        try:
            edited = (replies or {}).get(str(index))
            if edited is not None:
                edited = str(edited).strip()
                if not edited or len(edited) > 10000:
                    results.append({"row": index, "ok": False, "erreur": "Réponse vide ou supérieure à 10 000 caractères."})
                    continue
                item["reply"] = edited
            response = youtube.comments().insert(part="snippet", body={"snippet": {
                "parentId": item["comment_id"], "textOriginal": item["reply"]}}).execute()
            sent[key] = {"reply_id": response.get("id", ""), "account_id": draft.get("account_id"),
                         "target_id": item["target_id"], "sent_at": datetime.now(timezone.utc).isoformat()}
            results.append({"row": index, "ok": True, "author": item["author"], "target_title": item["target_title"]})
        except Exception as exc:
            results.append({"row": index, "ok": False, "erreur": str(exc)[:400]})
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LEDGER_PATH.write_text(json.dumps({"sent": sent}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": all(r["ok"] for r in results) if results else False, "results": results}
