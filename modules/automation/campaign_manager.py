"""Campagnes multi-chaînes, volontairement séquentielles et persistantes.

Ce module ne lit jamais le profil actif pendant une campagne. Chaque ligne est
figée avec son profil de chaîne, ses comptes de destination et sa planification.
Cela évite qu'un changement de chaîne dans l'interface envoie une vidéo vers le
mauvais compte.

La génération reste une par une : c'est indispensable sur le PC local et rend
les projets récupérables après un arrêt de Studio IA.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from core import paths
from core.channels.context import active_channel, channel_content_type, publication_targets
from modules.automation.job_state import atomic_write_json


STORE_PATH = paths.DATA_DIR / "campaigns" / "campaigns.json"
_LOCK = threading.RLock()
_WORKER: threading.Thread | None = None


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat(timespec="seconds")


def _load() -> dict[str, Any]:
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
        if isinstance(data.get("campaigns"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 1, "campaigns": {}}


def _save(data: dict[str, Any]) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(STORE_PATH, data)


def _number(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(maximum, int(value)))
    except (TypeError, ValueError):
        return default


def _when(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone() if parsed.tzinfo else parsed.replace(tzinfo=_now().tzinfo)
    except (TypeError, ValueError):
        return None


def _project_folder(project_ref: str | Path) -> Path:
    candidate = Path(project_ref)
    return candidate if candidate.is_dir() else paths.PROJECTS_DIR / str(project_ref)


def _video_in_project(project_ref: str | Path) -> Path | None:
    project = _project_folder(project_ref)
    try:
        data = json.loads((project / "project.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        data = {}
    final = str(data.get("fichier_final") or "")
    if final:
        candidate = project / final
        if candidate.is_file():
            return candidate
    for folder in (project / "export", project / "exports"):
        if folder.is_dir():
            candidates = [item for item in folder.rglob("*.mp4") if "_upload" not in item.stem]
            if candidates:
                return max(candidates, key=lambda item: item.stat().st_mtime)
    return None


def _title_for(project_ref: str | Path) -> str:
    try:
        data = json.loads((_project_folder(project_ref) / "project.json").read_text(encoding="utf-8"))
        return str(data.get("titre_video") or data.get("titre") or data.get("sujet") or _project_folder(project_ref).name)
    except (OSError, ValueError, TypeError):
        return _project_folder(project_ref).name.replace("_", " ")


class CampaignManager:
    """Stocke et exécute les campagnes avec une seule génération lourde à la fois."""

    def list(self) -> list[dict[str, Any]]:
        data = _load()
        items = list(data["campaigns"].values())
        return sorted(items, key=lambda item: item.get("updated_at", ""), reverse=True)

    def get(self, campaign_id: str) -> dict[str, Any] | None:
        return _load()["campaigns"].get(str(campaign_id or ""))

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        rows = payload.get("rows") if isinstance(payload.get("rows"), list) else []
        start_at = _when(payload.get("start_at")) or _now()
        cadence_hours = _number(payload.get("cadence_hours"), 24, 1, 720)
        visual_mode = str(payload.get("visual_mode") or "hf_images")
        tts_engine = "xtts" if str(payload.get("tts_engine") or "").lower() == "xtts" else "huggingface"
        tts_voice_id = str(payload.get("tts_voice_id") or "").strip()
        hf_wait_for_network = bool(payload.get("hf_wait_for_network", False))
        directives = str(payload.get("directives") or "").strip()[:4000]
        jobs: list[dict[str, Any]] = []
        slot = 0

        for row in rows:
            if not isinstance(row, dict) or not row.get("enabled"):
                continue
            count = _number(row.get("count"), 0, 0, 30)
            channel_id = str(row.get("channel_id") or "").strip()
            channel = active_channel(channel_id)
            if not channel or not count:
                continue
            kind = str(row.get("content_type") or "short")
            if kind not in {"short", "long_video"}:
                kind = "short"
            duration = _number(row.get("duration_minutes"), 10, 3, 180)
            targets = publication_targets(row.get("targets"), channel, default_youtube=False)
            for number in range(count):
                publish_at = start_at + timedelta(hours=cadence_hours * slot)
                jobs.append({
                    "id": f"job_{uuid.uuid4().hex[:12]}",
                    "channel_id": str(channel.get("id") or channel_id),
                    "channel_name": str(channel.get("name") or channel_id),
                    "content_type": kind,
                    "duration_minutes": duration,
                    "visual_mode": visual_mode,
                    "tts_engine": tts_engine,
                    "tts_voice_id": tts_voice_id,
                    "hf_wait_for_network": hf_wait_for_network,
                    "directives": directives,
                    # On génère sans upload dans le pipeline : le livrable est
                    # traité ensuite par la stratégie propre à la plateforme.
                    "targets": targets,
                    "publish_at": _iso(publish_at),
                    "slot": slot + 1,
                    "status": "queued",
                    "delivery": {},
                    "created_at": _iso(),
                })
                slot += 1

        if not jobs:
            raise ValueError("Choisis au moins une chaîne et une quantité supérieure à zéro.")
        campaign_id = f"campaign_{uuid.uuid4().hex[:10]}"
        campaign = {
            "id": campaign_id,
            "name": str(payload.get("name") or f"Campagne {datetime.now().strftime('%d/%m %H:%M')}").strip()[:120],
            "status": "ready",
            "start_at": _iso(start_at),
            "cadence_hours": cadence_hours,
            "created_at": _iso(),
            "updated_at": _iso(),
            "jobs": jobs,
            "summary": {
                "total": len(jobs), "queued": len(jobs), "running": 0,
                "completed": 0, "failed": 0, "manual": 0,
            },
        }
        with _LOCK:
            data = _load()
            data["campaigns"][campaign_id] = campaign
            _save(data)
        return campaign

    def _write_campaign(self, campaign: dict[str, Any]) -> None:
        campaign["updated_at"] = _iso()
        statuses = [job.get("status") for job in campaign.get("jobs", [])]
        campaign["summary"] = {
            "total": len(statuses), "queued": statuses.count("queued"),
            "running": statuses.count("running"), "completed": statuses.count("completed"),
            "failed": statuses.count("failed"), "manual": statuses.count("manual"),
        }
        with _LOCK:
            data = _load()
            data["campaigns"][campaign["id"]] = campaign
            _save(data)

    def start(self, campaign_id: str) -> dict[str, Any]:
        global _WORKER
        from modules.automation.progress import get as progress_get
        if progress_get().get("en_cours"):
            raise RuntimeError("Un pipeline est déjà en cours. Attends sa fin avant de démarrer une campagne.")
        campaign = self.get(campaign_id)
        if not campaign:
            raise KeyError("Campagne introuvable.")
        if _WORKER and _WORKER.is_alive():
            raise RuntimeError("Une campagne est déjà en cours. Studio IA génère une seule vidéo à la fois.")
        if not any(job.get("status") == "queued" for job in campaign.get("jobs", [])):
            raise RuntimeError("Cette campagne ne contient plus de vidéo à générer.")
        campaign["status"] = "running"
        self._write_campaign(campaign)
        _WORKER = threading.Thread(target=self._run, args=(campaign_id,), daemon=True, name=f"campaign-{campaign_id[-8:]}")
        _WORKER.start()
        return self.get(campaign_id) or campaign

    def _run(self, campaign_id: str) -> None:
        while True:
            campaign = self.get(campaign_id)
            if not campaign:
                return
            job = next((item for item in campaign.get("jobs", []) if item.get("status") == "queued"), None)
            if not job:
                campaign["status"] = "completed"
                self._write_campaign(campaign)
                return
            job["status"] = "running"
            job["started_at"] = _iso()
            self._write_campaign(campaign)
            try:
                self._generate_job(job)
                job["status"] = "completed" if job.get("delivery", {}).get("ok", True) else "manual"
            except Exception as exc:  # Un échec d'une chaîne ne bloque pas le reste.
                job["status"] = "failed"
                job["error"] = str(exc)
            job["finished_at"] = _iso()
            self._write_campaign(campaign)

    def _generate_job(self, job: dict[str, Any]) -> None:
        """Génère le projet puis remet chaque plateforme dans son mode sûr."""
        channel = active_channel(str(job.get("channel_id") or ""))
        if not channel:
            raise RuntimeError("Le profil de chaîne de cette campagne n'existe plus.")
        profile = channel_content_type(channel, "general")
        targets = {name: {"enabled": False, "account_id": ""} for name in ("youtube", "tiktok", "facebook")}
        if job.get("content_type") == "short":
            # Les Shorts utilisent leur générateur dédié. Une entrée de
            # campagne = une vidéo : cela rend possible une heure précise par
            # vidéo et évite les lots imbriqués difficiles à reprendre.
            from core.channels.context import channel_language
            from modules.automation.pipeline import PipelineAutomation, automation_tts_voice_id
            from modules.edition.web_edition import generer_shorts_via_web
            tts_engine = str(job.get("tts_engine") or "huggingface")
            voice_id = automation_tts_voice_id(
                tts_engine, channel_language(channel, "fr"), requested_voice_id=job.get("tts_voice_id")
            )
            analysis = PipelineAutomation(
                profil_id=profile, directives=str(job.get("directives") or "") or None,
                channel_profile_id=str(channel.get("id") or ""), publish_targets=targets,
                tts_engine=tts_engine,
                tts_voice_id=voice_id,
                hf_wait_for_network=bool(job.get("hf_wait_for_network", False)),
            )
            analysis.phase_analyse()
            analysis.phase_decision()
            suggestion = analysis.resultat.get("suggestion") or {}
            result = generer_shorts_via_web(
                sujet=str(suggestion.get("titre") or "Contenu automatique"),
                type_contenu=str(suggestion.get("type") or profile),
                langue=channel_language(channel, "fr"), nb_shorts=1,
                voix_choix=voice_id,
                mode_visuel=str(job.get("visual_mode") or "hf_images"),
                hf_wait_for_network=bool(job.get("hf_wait_for_network", False)),
                auto_upload=False, skip_script_review=True,
                channel_profile_id=str(channel.get("id") or ""), publish_targets=targets,
            )
            if not result.get("ok") or not result.get("projet"):
                raise RuntimeError(str(result.get("erreur") or "Le Short n'a pas été produit."))
            project_id = str(result["projet"])
        else:
            from modules.automation.pipeline import executer_pipeline, automation_tts_voice_id
            result = executer_pipeline(
                profil_id=profile, force_generer=True,
                directives=str(job.get("directives") or "") or None,
                automation_sans_touch=True, skip_script_review=True,
                mode_visuel=str(job.get("visual_mode") or "hf_images"),
                channel_profile_id=str(channel.get("id") or ""), publish_targets=targets,
                target_duration_minutes=job.get("duration_minutes"), duration_mode="exact",
                tts_engine=str(job.get("tts_engine") or "huggingface"),
                tts_voice_id=automation_tts_voice_id(
                    str(job.get("tts_engine") or "huggingface"),
                    channel_language(channel, "fr"),
                    requested_voice_id=job.get("tts_voice_id"),
                ),
                hf_wait_for_network=bool(job.get("hf_wait_for_network", False)),
            )
            if not result.get("succes") or not result.get("projet_creer"):
                raise RuntimeError(str(result.get("erreur") or "La génération n'a pas créé de projet."))
            project_id = str(result["projet_creer"])
        job["project_id"] = project_id
        project_path = Path(str(result.get("chemin") or paths.PROJECTS_DIR / project_id))
        job["project_path"] = str(project_path)
        video = _video_in_project(project_path)
        if not video:
            raise RuntimeError("Projet créé, mais aucune vidéo finale n'a été trouvée.")
        job["video_path"] = str(video)
        job["delivery"] = self._deliver(project_id, project_path, video, job)

    def _deliver(self, project_id: str, project_path: Path, video: Path, job: dict[str, Any]) -> dict[str, Any]:
        """YouTube programme, TikTok reste privé, Facebook reste manuel.

        Facebook Graph n'expose pas un brouillon vidéo équivalent dans cette
        intégration. Ne pas simuler un brouillon en publiant publiquement : la
        vidéo est donc signalée comme prête dans Atelier/campagne.
        """
        targets = job.get("targets") if isinstance(job.get("targets"), dict) else {}
        publish_at = str(job.get("publish_at") or "")
        title = _title_for(project_path)
        result: dict[str, Any] = {"ok": True, "platforms": {}}
        youtube = targets.get("youtube") if isinstance(targets.get("youtube"), dict) else {}
        if youtube.get("enabled"):
            account_id = str(youtube.get("account_id") or "")
            if not account_id:
                result["ok"] = False
                result["platforms"]["youtube"] = {"ok": False, "message": "Compte YouTube manquant."}
            else:
                from modules.youtube_analyzer.upload_discovery import prepare_scheduled_upload, prepare_upload_queue
                from modules.youtube_analyzer.youtube_upload import executer_lot_upload
                scheduled_time = _when(publish_at)
                # Une génération peut finir après l'heure souhaitée. Dans ce
                # cas il faut conserver la vidéo et ne jamais la rendre
                # publique par surprise : on l'envoie en privé, prête à être
                # programmée manuellement dans YouTube Studio.
                if scheduled_time and scheduled_time <= _now():
                    private = prepare_upload_queue(project_path, account_id)
                    if private.get("ok"):
                        threading.Thread(target=executer_lot_upload, args=(private["queue"],), daemon=True, name=f"campaign-youtube-private-{project_id[:12]}").start()
                        result["platforms"]["youtube"] = {"ok": True, "mode": "private_late", "message": "L'heure prévue est déjà passée : upload privé lancé, à programmer manuellement."}
                    else:
                        result["ok"] = False
                        result["platforms"]["youtube"] = private
                else:
                    scheduled = prepare_scheduled_upload(project_path, account_id, video.relative_to(project_path).as_posix(), publish_at)
                    if scheduled.get("ok"):
                        threading.Thread(target=executer_lot_upload, args=(scheduled["queue"],), daemon=True, name=f"campaign-youtube-{project_id[:16]}").start()
                        result["platforms"]["youtube"] = {"ok": True, "mode": "scheduled", "publish_at": scheduled["publish_at"]}
                    else:
                        result["ok"] = False
                        result["platforms"]["youtube"] = scheduled
        tiktok = targets.get("tiktok") if isinstance(targets.get("tiktok"), dict) else {}
        if tiktok.get("enabled"):
            account_id = str(tiktok.get("account_id") or "")
            if account_id:
                from modules.tiktok.tiktok_platform import publish_video
                sent = publish_video(account_id, str(video), title, privacy_level="SELF_ONLY")
                result["platforms"]["tiktok"] = {"ok": bool(sent.get("ok")), "mode": "private", "message": sent.get("message") or sent.get("error")}
                result["ok"] = result["ok"] and bool(sent.get("ok"))
            else:
                result["ok"] = False
                result["platforms"]["tiktok"] = {"ok": False, "message": "Compte TikTok manquant."}
        facebook = targets.get("facebook") if isinstance(targets.get("facebook"), dict) else {}
        if facebook.get("enabled"):
            result["platforms"]["facebook"] = {
                "ok": True, "mode": "manual_ready", "message": "Vidéo prête : Facebook ne crée pas de brouillon vidéo sûr ici. Publie-la depuis Atelier quand tu le souhaites.",
            }
        return result


_manager: CampaignManager | None = None


def get_campaign_manager() -> CampaignManager:
    global _manager
    if _manager is None:
        _manager = CampaignManager()
    return _manager
