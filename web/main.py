# -*- coding: utf-8 -*-
"""
StudioIA-Next — Web Dashboard (FastAPI)

Interface web locale pour :
- Tableau de bord avec diagnostic système
- Analyse YouTube
- Statistiques des projets
- Corrections et apprentissage

Lancement: uvicorn web.main:app --reload --host 127.0.0.1 --port 8080
"""

import asyncio
import json
import os
import re
import sys
import threading
import subprocess
import requests
from pathlib import Path
from datetime import datetime

# Ajouter la racine au path
sys.path.insert(0, str(Path(__file__).parent.parent))

from core import paths
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import uvicorn

app = FastAPI(title="Zach Prod")
_SINGLE_UPLOAD_LOCKS: dict[str, threading.Lock] = {}
_SINGLE_UPLOAD_LOCKS_GUARD = threading.Lock()

# Templates
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

# Static files
static_dir = Path(__file__).parent / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

# Assistant de premier lancement (routes séparées, aucune route existante touchée)
try:
    from web.setup_routes import setup_router
    app.include_router(setup_router)
except Exception as _e_setup:
    print(f"[web.main] Assistant /setup non monté : {_e_setup}")


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    """Page d'accueil — tableau de bord"""
    # Charger le dernier diagnostic
    try:
        from modules.diagnostic import charger_dernier_diagnostic
        diagnostic = charger_dernier_diagnostic()
    except:
        diagnostic = None

    # ---- État des services EN TEMPS RÉEL ----
    # Le template lit diagnostic.etapes.{ollama,pexels,youtube,config}. Ce
    # fichier peut être absent (aucun diagnostic jamais lancé) ou obsolète :
    # on reconstruit donc ces 4 entrées à la volée.
    # - Ollama : test local rapide via core/ollama (127.0.0.1, évite la
    #   résolution IPv6 lente de "localhost").
    # - Pexels / YouTube : testeurs du module diagnostic (échec immédiat si
    #   aucune clé configurée ; sinon appel réseau réel).
    # - config : lecture directe de config.json.
    try:
        from core import services
        cfg = paths.lire_config()
        svc = services.etat_services()["ollama"]
        from modules.service_health import cached_for_ui
        health = cached_for_ui()
        etapes_live = {
            "ollama": {"ok": svc["actif"], "modeles": svc["modeles"]},
            # Ne jamais faire un appel Pexels/YouTube lors du rendu d'une page.
            # Le cache est instantane et une tache de fond se charge du refresh.
            "pexels": health["pexels"],
            "youtube": health["youtube"],
            "config": {
                "profil_actif": cfg.get("profil_actif", "prayer"),
                "mode_visuel": cfg.get("mode_visuel", "intelligent"),
                "mode": cfg.get("mode", "local"),
                "low_resource": cfg.get("low_resource", True),
                "providers": cfg.get("providers", {"plan": "local", "chapitre": "local"}),
            },
        }
        if diagnostic is None:
            # Aucun diagnostic sauvegardé : structure minimale pour que les
            # cartes du haut ne cassent pas (score 0, projets 0).
            # Les clés ci-dessous correspondent à celles lues par dashboard.html
            # (diagnostic.etapes.profil.nom, .projets.total, .suggestions…).
            diagnostic = {
                "score_pct": 0, "score": 0, "score_max": 0,
                "etapes": {
                    "projets": {"total": 0, "termines": 0, "en_cours": 0},
                    "profil": {"ok": True, "nom": cfg.get("profil_actif", "prayer"), "regles": 0},
                },
                "suggestions": [],
            }
        diagnostic.setdefault("etapes", {})
        diagnostic["etapes"].update(etapes_live)
    except Exception as _e:
        print(f"[web.main] État des services temps réel indisponible : {_e}")

    # La liste des projets est construite après résolution du profil actif :
    # les étapes historiques pouvaient rester à « en cours » après l'export.
    projects_path = paths.PROJECTS_DIR
    projets = []

    # Nombre de corrections
    try:
        from modules.learning.correction_memory import statistiques
        stats_corrections = statistiques()
    except:
        stats_corrections = {"total_corrections": 0, "en_attente": 0}

    try:
        from core.channels import get_channel_manager
        from core.channels.context import active_channel as resolve_active_channel
        channel_manager = get_channel_manager()
        channel_profiles = channel_manager.list()
        active_channel = resolve_active_channel()
    except Exception:
        active_channel, channel_profiles = None, []

    active_channel_id = str((active_channel or {}).get("id") or "")
    try:
        from modules.automation.progress import get as get_pipeline_progress
        pipeline_progress = get_pipeline_progress()
    except Exception:
        pipeline_progress = {}
    if projects_path.exists() and active_channel_id:
        from datetime import datetime
        now = datetime.now().astimezone()
        for project_dir in projects_path.iterdir():
            project_file = project_dir / "project.json"
            if not project_dir.is_dir() or not project_file.is_file():
                continue
            try:
                data = json.loads(project_file.read_text(encoding="utf-8-sig"))
                if str(data.get("channel_profile_id") or "") != active_channel_id:
                    continue
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                steps = data.get("etapes") if isinstance(data.get("etapes"), dict) else {}
                job_path = project_dir / ".job_state.json"
                job = json.loads(job_path.read_text(encoding="utf-8-sig")) if job_path.is_file() else {}
                raw_created = (meta.get("genere_le") or data.get("created_at") or
                               data.get("createdAt") or job.get("created_at"))
                try:
                    created = datetime.fromisoformat(str(raw_created).replace("Z", "+00:00"))
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=now.tzinfo)
                except (TypeError, ValueError):
                    created = datetime.fromtimestamp(project_file.stat().st_ctime, tz=now.tzinfo)

                final_rel = str(data.get("fichier_final") or "")
                final_candidate = Path(final_rel) if final_rel else None
                final_video = ((final_candidate if final_candidate and final_candidate.is_absolute()
                                else project_dir / final_candidate).resolve()
                               if final_candidate else None)
                if final_video and not final_video.is_file():
                    final_video = None
                if final_video is None:
                    candidates = list((project_dir / "export").glob("*.mp4")) if (project_dir / "export").is_dir() else []
                    candidates += list((project_dir / "exports").glob("*.mp4")) if (project_dir / "exports").is_dir() else []
                    final_video = max(candidates, key=lambda item: item.stat().st_mtime) if candidates else None

                job_state = str(job.get("state") or "").upper()
                real_active = (bool(pipeline_progress.get("en_cours")) and
                               str(pipeline_progress.get("project_id") or "") == project_dir.name)
                complete = bool(final_video) or steps.get("video") == "termine" or job_state == "COMPLETED"
                if complete:
                    status, status_label = "completed", "Terminé"
                elif real_active:
                    status, status_label = "running", "En cours"
                elif job_state in {"FAILED", "RECOVERABLE", "INTERRUPTED", "CANCELLED", "STOPPED", "PARTIAL", "QUEUED", "CREATED", "GENERATING", "RUNNING", "EN_GENERATION", "VOICE_GENERATING", "MEDIA_GENERATING", "ASSEMBLING", "EXPORTING"}:
                    status, status_label = "recoverable", "Interrompu — reprise disponible"
                else:
                    status, status_label = "incomplete", "Incomplet"

                project_type = str(job.get("project_type") or data.get("project_type") or "")
                is_shorts = "short" in project_type.lower() or project_dir.name.lower().startswith("short")
                is_long_video = (any(word in project_type.lower() for word in ("long", "video")) or
                                 project_dir.name.lower().startswith(("long_", "long-")))
                can_resume = (not complete and status == "recoverable" and
                              (is_shorts or (is_long_video and job_path.is_file())))
                projets.append({
                    "id": project_dir.name,
                    "nom": str(data.get("titre_video") or data.get("titre") or data.get("sujet") or project_dir.name)[:100],
                    "sujet": str(data.get("sujet") or "")[:80],
                    "type": str(data.get("type_contenu") or ("Shorts" if is_shorts else "Vidéo longue")),
                    "termine": complete,
                    "status": status,
                    "status_label": status_label,
                    "created_at": created.astimezone().isoformat(),
                    "created_label": created.astimezone().strftime("%d/%m/%Y %H:%M"),
                    "etapes_terminees": sum(1 for value in steps.values() if value == "termine"),
                    "etapes_total": len(steps),
                    "job_id": str(job.get("job_id") or ""),
                    "can_resume": can_resume,
                    "can_stop": real_active,
                    "is_shorts": is_shorts,
                })
            except (OSError, ValueError, TypeError):
                continue
        projets.sort(key=lambda item: item["created_at"], reverse=True)
        projets = projets[:10]

    return templates.TemplateResponse(request, "dashboard.html", {
        "diagnostic": diagnostic,
        "projets": projets,
        "stats_corrections": stats_corrections,
        "active_channel": active_channel,
        "channel_profiles": channel_profiles,
        "now": datetime.now().isoformat()
    })


@app.get("/youtube", response_class=HTMLResponse)
async def youtube_analytics(request: Request):
    """Page d'analyse YouTube"""
    return templates.TemplateResponse(request, "youtube.html", {
        "now": datetime.now().isoformat()
    })


@app.get("/youtube/analyze")
async def api_youtube_analyze(channel: str = ""):
    """API: analyse une chaîne YouTube"""
    if not channel:
        return {"erreur": "Paramètre 'channel' requis"}

    try:
        from modules.youtube_analyzer.youtube_stats import chercher_chaine, analyser_performances

        channel_id = chercher_chaine(channel)
        if not channel_id:
            return {"erreur": f"Chaîne '{channel}' introuvable"}

        resultat = analyser_performances(channel_id)
        if not resultat:
            return {"erreur": "Impossible d'analyser les performances"}

        return resultat
    except Exception as e:
        return {"erreur": str(e)}


# ---------------------------------------------------------------
# Audit de chaine
# ---------------------------------------------------------------

@app.get("/audit", response_class=HTMLResponse)
async def audit_page(request: Request):
    """Page d'audit de chaine et comparaison"""
    return templates.TemplateResponse(request, "audit.html", {
        "now": datetime.now().isoformat()
    })


@app.get("/api/audit/ma-chaine")
async def api_audit_ma_chaine(concurrents: str = "", periode: str = "28j", date_debut: str = "", date_fin: str = ""):
    """
    Audit complet de sa propre chaine (via OAuth) + comparaison optionnelle.

    Args:
        concurrents: noms de chaines separees par des virgules
    """
    try:
        from modules.youtube_analyzer.channel_audit import audit_ma_chaine_avec_concurrents
        noms = [n.strip() for n in concurrents.split(",") if n.strip()] if concurrents else []
        # L'audit fait des appels API synchrones -> thread pour ne pas bloquer le dashboard
        return await asyncio.to_thread(audit_ma_chaine_avec_concurrents, noms, periode, date_debut or None, date_fin or None)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/audit/chaine")
async def api_audit_chaine(channel: str = ""):
    """Audit d'une chaine precise (nom, handle ou ID)"""
    if not channel:
        return {"erreur": "Paramètre 'channel' requis"}

    try:
        from modules.youtube_analyzer.channel_audit import (
            _chercher_id_chaine, auditer_chaine
        )
        cid = channel if channel.startswith(("UC", "UC")) else _chercher_id_chaine(channel)
        if not cid:
            return {"erreur": f"Chaîne '{channel}' introuvable"}
        audit = await asyncio.to_thread(auditer_chaine, cid)
        if not audit:
            return {"erreur": "Impossible d'auditer cette chaîne"}
        return {"ok": True, "audit": audit}
    except Exception as e:
        return {"erreur": str(e)}


@app.get("/api/audit/historique")
async def api_audit_historique():
    """Historique des audits sauvegardes"""
    try:
        from modules.youtube_analyzer.channel_audit import lister_audits
        return {"audits": lister_audits()}
    except Exception as e:
        return {"erreur": str(e)}


@app.get("/api/audit/apprentissage")
async def api_audit_apprentissage():
    """Lecons croisees tirees de tous les audits sauvegardes"""
    try:
        from modules.youtube_analyzer.channel_audit import apprentissage_croise
        return apprentissage_croise()
    except Exception as e:
        return {"erreur": str(e)}


@app.get("/api/comments/analyser")
async def api_comments_analyser(channel: str = ""):
    """Demarre l'analyse des commentaires sans bloquer l'interface."""
    try:
        from modules.youtube_analyzer.comment_jobs import start
        return start(channel or None)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/comments/statut")
async def api_comments_statut():
    """Etat leger de l'analyse, a interroger periodiquement par l'UI."""
    try:
        from modules.youtube_analyzer.comment_jobs import status
        return {"ok": True, **status()}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/comments/dernieres")
async def api_comments_dernieres():
    """Derniere analyse de commentaires (sans relancer la collecte)."""
    try:
        from modules.youtube_analyzer.comment_analyzer import lire_derniere_analyse
        analyse = lire_derniere_analyse()
        # Le fichier persiste le rapport brut ; l'UI attend explicitement
        # ``ok: true`` pour l'afficher. Sans ce drapeau elle disait à tort
        # qu'aucune analyse n'existait alors que le JSON était présent.
        return {"ok": True, **analyse} if analyse else {
            "ok": False, "erreur": "Aucune analyse encore (lance /api/comments/analyser)"
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/comments/citer")
async def api_comments_citer(n: int = 5):
    """Noms des commentateurs actifs a citer dans une video."""
    try:
        from modules.youtube_analyzer.comment_analyzer import commentateurs_a_citer
        return {"noms": commentateurs_a_citer(n)}
    except Exception as e:
        return {"noms": [], "erreur": str(e)}


# ---------------------------------------------------------------
# Surveillance de la chaine cible (stats + predictions toujours visibles)
# ---------------------------------------------------------------

@app.get("/api/surveillance")
async def api_surveillance():
    """Rapport complet de surveillance : stats + evolution + predictions + plan + avis IA"""
    try:
        from modules.youtube_analyzer.channel_audit import surveiller_chaine
        return await asyncio.to_thread(surveiller_chaine)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/surveillance/statut")
async def api_surveillance_statut():
    """Etat leger (1 appel API) : chaine cible + stats actuelles + dernier controle"""
    try:
        from modules.youtube_analyzer.channel_audit import statut_surveillance
        return statut_surveillance()
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/surveillance/cible")
async def api_surveillance_cible(request: Request):
    """Definit la chaine cible a surveiller (nom, handle ou ID)"""
    try:
        from modules.youtube_analyzer.channel_audit import definir_chaine_cible
        data = await request.json()
        nom = data.get("nom") or data.get("channel_id") or ""
        return await asyncio.to_thread(definir_chaine_cible, nom)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Touche humaine (voix reelle pour les intros)
# ---------------------------------------------------------------

@app.get("/human-touch", response_class=HTMLResponse)
async def human_touch_page(request: Request):
    """Page touche humaine — enregistrement voix + indicateur DB"""
    return templates.TemplateResponse(request, "human_touch.html", {
        "now": datetime.now().isoformat()
    })


@app.get("/api/human-touch/statut")
async def api_human_touch_statut():
    """Statut de la touche humaine (active + enregistrements)"""
    try:
        from modules.human_touch.intro_voice import statut
        return statut()
    except Exception as e:
        return {"erreur": str(e)}


@app.post("/api/human-touch/activer")
async def api_human_touch_activer(request: Request):
    """Active/desactive la touche humaine"""
    try:
        from modules.human_touch.intro_voice import activer
        data = await request.json()
        return activer(data.get("actif", False))
    except Exception as e:
        return {"erreur": str(e)}


@app.post("/api/human-touch/mode")
async def api_human_touch_mode(request: Request):
    """
    Regle le mode de la touche humaine :
      "ia"   = l'IA ecrit un texte d'intro que l'utilisateur lit.
      "libre"= pas de texte IA, l'utilisateur fait son intro lui-meme
               (improvise au micro) et la video commence directement.
    """
    try:
        from modules.human_touch.intro_voice import set_mode
        data = await request.json()
        return set_mode(data.get("mode", "ia"))
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/generer-intro")
async def api_human_touch_generer(request: Request):
    """Genere un texte d'intro a lire a voix haute"""
    try:
        from modules.human_touch.intro_voice import generer_intro
        data = await request.json()
        sujet = data.get("sujet", "")
        if not sujet:
            return {"ok": False, "erreur": "Sujet requis"}
        return generer_intro(
            sujet=sujet,
            profil_id=data.get("profil_id", "prayer"),
            duree_secondes=data.get("duree_secondes", None),
            projet_nom=data.get("projet", "") or None
        )
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/upload-intro")
async def api_human_touch_upload(fichier: UploadFile = File(...),
                                 projet: str = Form(""),
                                 texte: str = Form("")):
    """Enregistre l'audio de l'intro uploade depuis le navigateur"""
    try:
        import tempfile
        from modules.human_touch.intro_voice import sauvegarder_enregistrement

        texte = (texte or "").strip()
        if not texte:
            return {
                "ok": False,
                "message": (
                    "La transcription exacte est obligatoire pour générer "
                    "les sous-titres de l'introduction."
                ),
            }

        nom_original = fichier.filename or "intro.webm"
        ext = Path(nom_original).suffix or ".webm"
        contenu = await fichier.read()

        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(contenu)
            tmp_path = tmp.name

        resultat = sauvegarder_enregistrement(tmp_path, ext.lstrip("."), projet, texte)
        try:
            os.remove(tmp_path)
        except:
            pass
        return resultat
    except Exception as e:
        return {"ok": False, "message": str(e)}


@app.post("/api/human-touch/sauver-texte")
async def api_human_touch_sauver_texte(request: Request):
    """
    Sauvegarde le texte d'intro colle/modifie par l'utilisateur pour un projet.
    C'est ce texte qui sera lu puis enregistre (et garde pour reference).
    """
    try:
        from modules.human_touch.intro_voice import sauvegarder_texte_intro
        data = await request.json()
        projet = (data.get("projet") or "").strip()
        texte = (data.get("texte") or "").strip()
        if not projet:
            return {"ok": False, "erreur": "Nom de projet requis pour sauvegarder le texte"}
        if not texte:
            return {"ok": False, "erreur": "Le texte est vide"}
        ok = sauvegarder_texte_intro(projet, texte)
        return {"ok": ok, "message": "Texte d'intro sauvegarde (il sera lu et enregistre)" if ok else "Echec sauvegarde"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Nouveaux endpoints : Intro Library + Picker + Learning
# ---------------------------------------------------------------

@app.get("/api/human-touch/intros")
async def api_human_touch_list_intros(
    contexte: str = "",
    status: str = "",
    type_intro: str = "",
    search: str = "",
    limit: int = 50
):
    """Liste les intros avec filtres optionnels"""
    try:
        # Compatibilité avec les enregistrements créés avant l'introduction de
        # la bibliothèque : ils deviennent sélectionnables sans manipulation.
        from modules.human_touch.intro_voice import migrer_enregistrements_generiques_vers_bibliotheque
        migrer_enregistrements_generiques_vers_bibliotheque()
        from modules.human_touch.intro_library import lister_intros
        filtre_contextes = [contexte] if contexte else None
        filtre_status = [status] if status else None
        resultats = lister_intros(
            filtre_contextes=filtre_contextes,
            filtre_status=filtre_status,
            filtre_type=type_intro or None,
            recherche_nom=search or None,
            limite=limit
        )
        return {"ok": True, "intros": resultats, "total": len(resultats)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/intros")
async def api_human_touch_create_intro(request: Request):
    """Crée une nouvelle intro dans la bibliothèque"""
    try:
        from modules.human_touch.intro_library import creer_intro
        data = await request.json()
        nom = (data.get("nom") or "").strip()
        contextes = data.get("contextes", [])
        audio_path = (data.get("audio_path") or "").strip()
        transcription = (data.get("transcription") or "").strip()
        description = (data.get("description") or "").strip()
        type_intro = data.get("type", "human_selected")
        voice = data.get("voice", "user")
        duree_secondes = int(data.get("duree_secondes", 0))
        projet_source = (data.get("projet_source") or "").strip()

        if not nom:
            return {"ok": False, "erreur": "Nom requis"}
        if not contextes:
            return {"ok": False, "erreur": "Au moins un contexte requis"}
        if not audio_path:
            return {"ok": False, "erreur": "Chemin audio requis"}
        if not transcription:
            return {"ok": False, "erreur": "Transcription requise"}

        intro_id = creer_intro(
            nom=nom,
            contextes=contextes,
            audio_path=audio_path,
            transcription=transcription,
            description=description,
            type_intro=type_intro,
            voice=voice,
            duree_secondes=duree_secondes
        )
        # Lier au projet si fourni
        if projet_source:
            from modules.human_touch.intro_library import lier_intro_au_projet
            lier_intro_au_projet(intro_id, projet_source)
        return {"ok": True, "id": intro_id}
    except ValueError as e:
        return {"ok": False, "erreur": str(e)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/intros/{intro_id}")
async def api_human_touch_get_intro(intro_id: str):
    """Récupère une intro par son ID"""
    try:
        from modules.human_touch.intro_library import get_intro
        intro = get_intro(intro_id)
        if not intro:
            return {"ok": False, "erreur": "Intro introuvable"}
        return {"ok": True, "intro": intro}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/intros/{intro_id}/audio")
async def api_human_touch_intro_audio_by_id(intro_id: str):
    """Sert l'audio d'une introduction de la bibliothèque par son identifiant."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from pathlib import Path
    import mimetypes

    try:
        from modules.human_touch.intro_library import get_intro
        intro = get_intro(intro_id)
        if not intro:
            raise HTTPException(status_code=404, detail="Introduction introuvable")
        audio_path = Path(str(intro.get("audio_path") or ""))
        if not audio_path.is_file():
            raise HTTPException(status_code=404, detail="Fichier audio de l'introduction introuvable")
        media_type = mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream"
        return FileResponse(str(audio_path), media_type=media_type, filename=audio_path.name)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lecture de l'introduction impossible: {e}")


@app.patch("/api/human-touch/intros/{intro_id}")
async def api_human_touch_update_intro(intro_id: str, request: Request):
    """Met à jour une intro (métadonnées, statut)"""
    try:
        from modules.human_touch.intro_library import mettre_a_jour_intro, changer_status
        data = await request.json()

        # Gestion spéciale du statut
        if "status" in data:
            ok = changer_status(intro_id, data["status"])
            return {"ok": ok}

        # Autres champs
        champs = {k: v for k, v in data.items() if k != "status"}
        if not champs:
            return {"ok": False, "erreur": "Aucun champ à modifier"}
        ok = mettre_a_jour_intro(intro_id, **champs)
        return {"ok": ok}
    except ValueError as e:
        return {"ok": False, "erreur": str(e)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.delete("/api/human-touch/intros/{intro_id}")
async def api_human_touch_delete_intro(intro_id: str):
    """Supprime une intro de la bibliothèque"""
    try:
        from modules.human_touch.intro_library import supprimer_intro
        ok = supprimer_intro(intro_id)
        return {"ok": ok}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/picker/suggest")
async def api_human_touch_picker_suggest(request: Request):
    """Suggère les meilleures intros pour des contextes donnés"""
    try:
        from modules.human_touch.intro_picker import suggerer_intro
        data = await request.json()
        contextes = data.get("contexte", data.get("contextes", []))
        if isinstance(contextes, str):
            contextes = [contextes]
        filtre_status = data.get("filtre_status", ["APPROVED"])
        limite = int(data.get("limite", 5))
        duree_cible = int(data.get("duree_cible", 30))

        suggestions = suggerer_intro(
            contextes_cibles=contextes,
            filtre_status=filtre_status,
            limite=limite,
            duree_cible=duree_cible
        )
        return {"ok": True, "suggestions": suggestions}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/learn")
async def api_human_touch_learn(request: Request):
    """Déclenche l'apprentissage du style depuis une intro APPROVED"""
    try:
        from modules.human_touch.intro_learning import apprendre_de_intro_approuvee
        data = await request.json()
        intro_id = (data.get("intro_id") or "").strip()
        profil_id = data.get("profil_id", "prayer")

        if not intro_id:
            return {"ok": False, "erreur": "intro_id requis"}

        profil = apprendre_de_intro_approuvee(intro_id, profil_id)
        if not profil:
            return {"ok": False, "erreur": "Apprentissage bloqué : intro non APPROVED ou sans transcription"}
        return {"ok": True, "profil": profil}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/style-profile")
async def api_human_touch_style_profile(profil_id: str = "prayer"):
    """Retourne le profil de style appris"""
    try:
        from modules.human_touch.intro_learning import get_style_profile
        profil = get_style_profile(profil_id)
        if not profil:
            return {"ok": True, "profil": None, "message": "Aucun profil appris pour l'instant"}
        return {"ok": True, "profil": profil}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/picker/suggest-for-project/{projet_nom}")
async def api_human_touch_picker_suggest_for_project(projet_nom: str, limite: int = 5):
    """Suggère des intros pour un projet donné (lit les contextes depuis project.json)"""
    try:
        from modules.human_touch.intro_picker import suggerer_pour_projet
        suggestions = suggerer_pour_projet(projet_nom, limite=limite)
        return {"ok": True, "suggestions": suggestions}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/intro-audio/{path:path}")
async def api_human_touch_intro_audio(path: str):
    """Sert un fichier audio d'intro depuis la bibliothèque"""
    from fastapi.responses import FileResponse
    from pathlib import Path
    try:
        # Le path peut être relatif ou absolu, on essaie plusieurs emplacements
        possible_paths = [
            paths.DATA_DIR / "human_touch" / path,
            paths.DATA_DIR / path,
            Path(path),  # chemin absolu
        ]
        for p in possible_paths:
            if p.exists() and p.is_file():
                return FileResponse(str(p), media_type="audio/webm")
        return {"ok": False, "erreur": "Fichier audio introuvable"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/diagnostic/run")
async def api_run_diagnostic():
    """API: exécute un diagnostic"""
    try:
        from modules.diagnostic import executer_diagnostic
        resultat = executer_diagnostic(silent=True)
        return resultat
    except Exception as e:
        return {"erreur": str(e)}


@app.get("/diagnostic/latest")
async def api_latest_diagnostic():
    """API: dernier diagnostic"""
    try:
        from modules.diagnostic import charger_dernier_diagnostic
        diag = charger_dernier_diagnostic()
        return diag or {"erreur": "Aucun diagnostic trouvé"}
    except Exception as e:
        return {"erreur": str(e)}


@app.post("/api/audit/action")
async def api_audit_action(request: Request):
    try:
        from modules.youtube_analyzer.audit_actions import set_state
        from modules.youtube_analyzer.channel_audit import AUDITS_DIR
        body = await request.json()
        await asyncio.to_thread(set_state, AUDITS_DIR, str(body.get('channel_id','')),
                                str(body.get('action_id','')), str(body.get('etat','')))
        return {"ok": True}
    except (ValueError, TypeError) as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/audit/experiences")
async def api_audit_experiences():
    """Liste les expériences de la chaîne YouTube actuellement sélectionnée."""
    try:
        from modules.youtube_analyzer.channel_audit import AUDITS_DIR, identifier_ma_chaine
        from modules.youtube_analyzer.audit_experiments import list_experiments
        channel = await asyncio.to_thread(identifier_ma_chaine)
        if not channel.get("ok"):
            return {"ok": False, "erreur": channel.get("erreur", "Chaîne active introuvable.")}
        rows = await asyncio.to_thread(list_experiments, AUDITS_DIR, channel["channel_id"])
        return {"ok": True, "channel_id": channel["channel_id"], "experiences": rows}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/audit/experiences")
async def api_audit_experience_create(request: Request):
    """Enregistre une hypothèse d'expérience sans modifier les publications."""
    try:
        from modules.youtube_analyzer.channel_audit import AUDITS_DIR, identifier_ma_chaine
        from modules.youtube_analyzer.audit_experiments import create_experiment
        channel = await asyncio.to_thread(identifier_ma_chaine)
        if not channel.get("ok"):
            return {"ok": False, "erreur": channel.get("erreur", "Chaîne active introuvable.")}
        body = await request.json()
        item = await asyncio.to_thread(create_experiment, AUDITS_DIR, channel["channel_id"], body)
        return {"ok": True, "experience": item}
    except (ValueError, TypeError) as exc:
        return {"ok": False, "erreur": str(exc)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.patch("/api/audit/experiences/{experience_id}")
async def api_audit_experience_update(experience_id: str, request: Request):
    """Met à jour résultats et état d'une expérience de la chaîne active."""
    try:
        from modules.youtube_analyzer.channel_audit import AUDITS_DIR, identifier_ma_chaine
        from modules.youtube_analyzer.audit_experiments import update_experiment
        channel = await asyncio.to_thread(identifier_ma_chaine)
        if not channel.get("ok"):
            return {"ok": False, "erreur": channel.get("erreur", "Chaîne active introuvable.")}
        body = await request.json()
        item = await asyncio.to_thread(update_experiment, AUDITS_DIR, channel["channel_id"], experience_id, body)
        return {"ok": True, "experience": item}
    except (ValueError, TypeError, KeyError) as exc:
        return {"ok": False, "erreur": str(exc)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/preflight")
async def api_preflight():
    """Pré-vol instantané avant une génération ; aucune clé n'est renvoyée."""
    try:
        from modules.automation.preflight import run_preflight
        return run_preflight(paths.lire_config())
    except Exception as e:
        return {"ok": False, "blocking": ["diagnostic"], "erreur": str(e)}


@app.get("/api/remote/status")
async def api_remote_status():
    """État de l'accès mobile privé, sans jamais exposer le serveur public."""
    from modules.remote_access import status
    return status()


@app.post("/api/remote/enable")
async def api_remote_enable():
    """Active explicitement l'accès mobile privé Tailscale."""
    from modules.remote_access import enable
    return enable()


@app.post("/api/remote/disable")
async def api_remote_disable():
    from modules.remote_access import disable
    return disable()


@app.get("/api/projets")
async def api_projets():
    """API: liste des projets"""
    projects_path = paths.PROJECTS_DIR
    projets = []
    if projects_path.exists():
        for p in sorted(projects_path.iterdir(), reverse=True)[:20]:
            pjson = p / "project.json"
            if pjson.exists():
                try:
                    with open(pjson, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    etapes = data.get("etapes", {})
                    projets.append({
                        "nom": p.name,
                        "sujet": data.get("sujet", "?"),
                        "type": data.get("type_contenu", "?"),
                        "termine": etapes.get("video") == "termine",
                        "progression": f"{sum(1 for v in etapes.values() if v == 'termine')}/{len(etapes)}"
                    })
                except:
                    pass
    return {"projets": projets}


@app.get("/api/corrections")
async def api_corrections():
    """API: stats des corrections"""
    try:
        from modules.learning.correction_memory import statistiques, lister_corrections
        stats = statistiques()
        dernieres = lister_corrections(limite=10)
        return {"stats": stats, "dernieres": dernieres}
    except Exception as e:
        return {"erreur": str(e)}


@app.get("/apprentissage", response_class=HTMLResponse)
async def apprentissage_page(request: Request):
    """Page d'apprentissage"""
    try:
        from modules.learning.learning_engine import generer_rapport_apprentissage
        rapport = generer_rapport_apprentissage()
    except:
        rapport = "Module d'apprentissage non disponible"

    return templates.TemplateResponse(request, "apprentissage.html", {
        "rapport": rapport,
        "now": datetime.now().isoformat()
    })


@app.get("/config", response_class=HTMLResponse)
async def config_page(request: Request):
    """Page de configuration"""
    try:
        # Source de verite unique : la meme configuration que les modules
        # Pexels, YouTube, audit et programmation.
        config = dict(paths.lire_config())
        # Aucune clé ne doit être renvoyée au navigateur. Les indicateurs
        # permettent à l'interface de distinguer « enregistrée » de « absente ».
        for key in ("youtube_api_key", "pexels_api_key", "openai_api_key", "elevenlabs_api_key"):
            config[f"{key}_configured"] = bool(str(config.get(key) or "").strip())
            config[key] = ""
        hf = dict(config.get("huggingface") or {})
        config["huggingface_api_key_configured"] = bool(str(hf.get("api_key") or "").strip())
        config["huggingface_model"] = str(hf.get("model") or "Qwen/Qwen3-8B")
        hf["api_key"] = ""
        config["huggingface"] = hf
        tts = dict(config.get("tts") or {})
        # Une URL d'endpoint n'est pas un secret ; elle est montrée pour que
        # l'utilisateur puisse contrôler précisément l'infrastructure vocale.
        config["huggingface_tts_endpoint"] = str(tts.get("hf_endpoint_url") or "")
        config["huggingface_tts_model"] = str(tts.get("hf_model") or "")
        config["huggingface_tts_voice_description"] = str(tts.get("hf_voice_description") or "")
        config["huggingface_tts_route"] = str(tts.get("hf_voice_route") or "personal_then_public")
        config["huggingface_tts_mode"] = str(tts.get("hf_mode") or "qwen_custom_voice")
        config["tiktok_client_secret_configured"] = bool(str(config.get("tiktok_client_secret") or "").strip())
        config["tiktok_client_secret"] = ""
        config["facebook_app_secret_configured"] = bool(str(config.get("facebook_app_secret") or "").strip())
        config["facebook_app_secret"] = ""
    except:
        config = {}
    return templates.TemplateResponse(request, "config.html", {
        "config": config,
        "now": datetime.now().isoformat()
    })


@app.post("/api/config")
async def api_save_config(request: Request):
    """API: sauvegarde la configuration"""
    try:
        data = await request.json()

        # Conserver les valeurs non envoyees et ecrire dans DATA_DIR, jamais
        # dans le config embarque qui n'est pas celui lu par les services.
        existing = paths.lire_config()
        # Un champ de secret vide signifie « conserver » : recharger
        # Configuration ne doit jamais effacer une clé déjà enregistrée.
        # La liste des voix est chargée à la demande. Au rechargement de la
        # page, un select encore vide ne doit jamais effacer la voix déjà
        # choisie : c'était la cause d'un moteur ElevenLabs sans Voice ID.
        # Une suppression volontaire pourra être ajoutée explicitement plus
        # tard, sans transformer un rafraîchissement en perte de réglage.
        for secret_key in ("youtube_api_key", "pexels_api_key", "openai_api_key",
                           "elevenlabs_api_key", "elevenlabs_voice_id", "tiktok_client_key",
                           "tiktok_client_secret", "facebook_app_secret"):
            if secret_key in data and not str(data.get(secret_key) or "").strip():
                data.pop(secret_key)
        # Les réglages Hugging Face sont conservés dans leur bloc, sans jamais
        # renvoyer le token au navigateur. Une clé laissée vide = conserver.
        hf_key = str(data.pop("huggingface_api_key", "") or "").strip()
        hf_model = str(data.pop("huggingface_model", "") or "").strip()
        hf_tts_endpoint = str(data.pop("huggingface_tts_endpoint", "") or "").strip()
        hf_tts_model = str(data.pop("huggingface_tts_model", "") or "").strip()
        hf_tts_voice_description = str(data.pop("huggingface_tts_voice_description", "") or "").strip()
        hf_tts_route = str(data.pop("huggingface_tts_route", "") or "").strip()
        hf_tts_mode = str(data.pop("huggingface_tts_mode", "") or "").strip()
        hf_image_route = str(data.pop("huggingface_image_route", "") or "").strip()
        hf_public_image_space_url = str(data.pop("huggingface_public_image_space_url", "") or "").strip()
        hf_image_model = str(data.pop("huggingface_image_model", "") or "").strip()
        hf_thumbnail_ai_assets = data.pop("huggingface_thumbnail_ai_assets_enabled", None)
        hf_public_image_api_name = str(data.pop("huggingface_public_image_api_name", "") or "").strip()
        hf_public_image_retries = data.pop("huggingface_public_image_retries", None)
        if hf_key or hf_model or hf_image_route or hf_public_image_space_url or hf_image_model or hf_public_image_api_name or hf_public_image_retries is not None or hf_thumbnail_ai_assets is not None:
            hf = dict(existing.get("huggingface") or {})
            if hf_key:
                hf["api_key"] = hf_key
            if hf_model:
                hf["model"] = hf_model
            if hf_image_route in {"public", "paid", "public_then_paid"}:
                hf["image_route"] = hf_image_route
            if hf_public_image_space_url:
                hf["public_image_space_url"] = hf_public_image_space_url.rstrip("/")
            if hf_image_model:
                hf["image_model"] = hf_image_model
            if hf_thumbnail_ai_assets is not None:
                hf["thumbnail_ai_assets_enabled"] = bool(hf_thumbnail_ai_assets)
            if hf_public_image_api_name:
                hf["public_image_api_name"] = hf_public_image_api_name.lstrip("/")
            if hf_public_image_retries is not None:
                try:
                    hf["public_image_retries"] = max(1, min(6, int(hf_public_image_retries)))
                except (TypeError, ValueError):
                    pass
            hf["enabled"] = bool(str(hf.get("api_key") or "").strip())
            existing["huggingface"] = hf
        if hf_tts_endpoint or hf_tts_model or hf_tts_voice_description or hf_tts_route or hf_tts_mode:
            tts = dict(existing.get("tts") or {})
            tts["provider"] = "huggingface"
            if hf_tts_endpoint:
                tts["hf_endpoint_url"] = hf_tts_endpoint
            if hf_tts_model:
                tts["hf_model"] = hf_tts_model
            if hf_tts_voice_description:
                tts["hf_voice_description"] = hf_tts_voice_description
                tts["hf_voice_instruction"] = hf_tts_voice_description
            if hf_tts_route in {"personal", "public", "personal_then_public", "public_then_personal"}:
                tts["hf_voice_route"] = hf_tts_route
            if hf_tts_mode in {"qwen_custom_voice", "qwen_voice_design", "mms_haitian_creole", "vits_haitian_creole"}:
                tts["hf_mode"] = hf_tts_mode
            existing["tts"] = tts
        existing.update(data)
        paths.ecrire_config(existing)

        # Un enregistrement de cle est le bon moment pour relancer un test,
        # mais celui-ci reste hors de la requete HTTP de l'interface.
        from modules.service_health import refresh_in_background
        refresh_in_background(force=True)

        return {"ok": True, "message": "Configuration mise a jour"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/config/status")
async def api_config_status():
    """États sans secret : configuration actuelle et dernier test connu."""
    try:
        cfg = paths.lire_config()
        from modules.service_health import cached_for_ui
        return {
            "ok": True,
            "configured": {
                "youtube": bool(str(cfg.get("youtube_api_key") or "").strip()),
                "pexels": bool(str(cfg.get("pexels_api_key") or "").strip()),
                "openai": bool(str(cfg.get("openai_api_key") or "").strip()),
                "elevenlabs": bool(str(cfg.get("elevenlabs_api_key") or "").strip()),
                "huggingface": bool(str((cfg.get("huggingface") or {}).get("api_key") or "").strip()),
            },
            "services": cached_for_ui(),
            "config_path": paths.config_path().name,
        }
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/huggingface/zero-gpu-quota")
async def api_huggingface_zero_gpu_quota():
    """Retourne le quota ZeroGPU du compte, sans jamais exposer son token."""
    try:
        cfg = paths.lire_config()
        token = str((cfg.get("huggingface") or {}).get("api_key") or "").strip()
        if not token:
            return {
                "ok": False,
                "code": "token_missing",
                "message": "Ajoute d'abord un token Hugging Face.",
            }

        # Certaines installations locales possèdent une version antérieure de
        # huggingface_hub, sans HfApi.get_zero_gpu_quota(). L'endpoint Hub est
        # officiel et évite de rendre la carte de quota dépendante de cette
        # version cliente.
        def _fetch_quota():
            response = requests.get(
                "https://huggingface.co/api/spaces/zero-gpu/quota",
                headers={"Authorization": f"Bearer {token}"},
                timeout=15,
            )
            response.raise_for_status()
            return response.json()

        raw = await asyncio.to_thread(_fetch_quota)
        base = max(0.0, float(raw.get("base", 0) or 0))
        remaining = max(0.0, float(raw.get("remaining", raw.get("current", 0)) or 0))
        reset_at = raw.get("resets_at", raw.get("resetsAt"))
        overquota = max(0.0, float(raw.get("overquota_used", raw.get("overquotaUsed", 0)) or 0))
        return {
            "ok": True,
            "base_seconds": round(base),
            "remaining_seconds": round(remaining),
            "used_seconds": round(max(0.0, base - remaining)),
            "overquota_used_seconds": round(overquota),
            "resets_at": reset_at.isoformat() if hasattr(reset_at, "isoformat") else reset_at,
        }
    except Exception:
        # Les tokens fins doivent avoir "Billing > Read billing usage". Ne pas
        # renvoyer l'exception distante, qui pourrait contenir des détails utiles
        # à un tiers, ni traiter cela comme une clé perdue.
        return {
            "ok": False,
            "code": "quota_unavailable",
            "message": (
                "Quota indisponible : vérifie que le token a l'autorisation "
                "Billing > Read billing usage, puis réessaie."
            ),
        }


@app.get("/api/edition/huggingface-tts-status")
async def api_edition_huggingface_tts_status():
    """Dernière source TTS HF et avancement des morceaux, sans données secrètes."""
    try:
        status_file = Path(paths.DATA_DIR) / "hf_tts_status.json"
        if not status_file.is_file():
            return {"ok": True, "state": "idle", "message": "Aucune génération Hugging Face récente."}
        status = json.loads(status_file.read_text(encoding="utf-8"))
        return {"ok": True, **status}
    except Exception as exc:
        return {"ok": False, "state": "unavailable", "message": str(exc)}


@app.post("/api/edition/huggingface-tts-fallback-local")
async def api_edition_huggingface_tts_fallback_local():
    """Demande au TTS en attente de reprendre avec XTTS local dès que possible."""
    try:
        status_file = Path(paths.DATA_DIR) / "hf_tts_status.json"
        if not status_file.is_file():
            return {"ok": False, "erreur": "Aucune génération Hugging Face active."}
        status = json.loads(status_file.read_text(encoding="utf-8"))
        if status.get("state") != "waiting_provider":
            return {"ok": False, "erreur": "Le TTS n’attend pas le réseau actuellement."}
        status["fallback_requested"] = True
        status["fallback_requested_at"] = datetime.now().isoformat(timespec="seconds")
        status["message"] = "Bascule vers XTTS local demandée; le morceau courant va reprendre en local."
        temporary = status_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, status_file)
        return {"ok": True, "message": "Bascule locale demandée."}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/automation", response_class=HTMLResponse)
async def automation_page(request: Request):
    """Page d'automatisation"""
    response = templates.TemplateResponse(request, "automation.html", {
        "now": datetime.now().isoformat()
    })
    # Une ancienne barre de progression ne doit jamais réapparaître après une
    # navigation Retour/Avant. L'état réel est relu via l'API au chargement.
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response

@app.get("/atelier", response_class=HTMLResponse)
async def atelier_page(request: Request):
    """Espace de prévisualisation non bloquant pendant la génération."""
    return templates.TemplateResponse(request, "atelier.html", {"now": datetime.now().isoformat()})



@app.get("/api/atelier/projets")
async def api_atelier_projets():
    """Retourne les projets récents et les artefacts déjà écrits sur disque."""
    root = paths.PROJECTS_DIR
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted((x for x in root.iterdir() if x.is_dir()), key=lambda x: x.stat().st_mtime, reverse=True)[:40]:
        files = []
        media_probe_done = False
        for f in p.rglob('*'):
            if not f.is_file() or f.name in {'.job_state.json'}:
                continue
            if f.suffix.lower() not in {'.mp4','.wav','.mp3','.m4a','.png','.jpg','.jpeg','.srt','.txt'}:
                continue
            rel = f.relative_to(p).as_posix()
            item = {"nom": f.name, "rel": rel, "type": f.suffix.lower()[1:], "taille": f.stat().st_size}
            # Un seul probe par projet suffit pour afficher sa durée vidéo.
            # Prober chaque chapitre audio/clip rendait l'API très lente et
            # empêchait le navigateur de charger les images et lecteurs.
            if f.suffix.lower() == '.mp4' and not media_probe_done:
                try:
                    probe = subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(f)], capture_output=True, text=True, timeout=15)
                    item["duree"] = round(float((probe.stdout or '0').strip() or 0), 2)
                except Exception:
                    item["duree"] = 0
                media_probe_done = True
            files.append(item)
        if files:
            # Durée de la vidéo finale (ou du premier média vidéo disponible).
            duree_video = next((f.get("duree", 0) for f in files if f.get("type") == "mp4" and f.get("duree")), 0)
            out.append({"id": p.name, "nom": p.name, "modifie": datetime.fromtimestamp(p.stat().st_mtime).isoformat(), "fichiers": files, "duree_video": duree_video})
    return {"projets": out}


@app.get("/api/uploads/pending")
async def api_uploads_pending(account_id: str = ""):
    """Bibliothèque locale des exports prêts ou déjà suivis par une file d'envoi."""
    try:
        from modules.youtube_analyzer.upload_discovery import discover_uploads
        from modules.youtube_analyzer.youtube_accounts import active_account_id
        from modules.youtube_analyzer.youtube_upload import verifier_compte_upload
        account_id = str(account_id or active_account_id())
        auth = await asyncio.to_thread(verifier_compte_upload, account_id)
        projects = await asyncio.to_thread(discover_uploads, paths.PROJECTS_DIR, account_id)
        for folder in paths.PROJECTS_DIR.iterdir():
            if folder.is_dir() and not (folder / "project.json").is_file():
                nested = await asyncio.to_thread(discover_uploads, folder, account_id)
                for item in nested:
                    item["id"] = f"{folder.name}/{item['id']}"
                projects.extend(nested)
        if not auth.get("ok"):
            return {"ok": False, "projects": projects, "account_id": account_id,
                    "erreur": auth.get("erreur", "Connexion YouTube requise pour vérifier les vidéos.")}
        from modules.youtube_analyzer.upload_discovery import reconcile_youtube_status
        result = await asyncio.to_thread(reconcile_youtube_status, projects, account_id)
        return result
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/uploads/send-one")
async def api_upload_send_one(request: Request):
    """Envoie un export final précis, avec sa miniature et le compte demandé."""
    try:
        payload = await request.json()
        from modules.youtube_analyzer.youtube_accounts import active_account_id, list_accounts
        from modules.youtube_analyzer.youtube_upload import verifier_compte_upload, executer_lot_upload
        from modules.youtube_analyzer.upload_discovery import prepare_single_upload
        project_id = str(payload.get("project_id") or "")
        project = _atelier_project_path(project_id)
        account_id = str(payload.get("account_id") or active_account_id())
        if account_id not in {str(a.get("id") or "") for a in list_accounts()}:
            return {"ok": False, "erreur": "Compte YouTube inconnu."}
        auth = await asyncio.to_thread(verifier_compte_upload, account_id)
        if not auth.get("ok"):
            return {"ok": False, "requires_reconnect": True, "account_id": account_id,
                    "erreur": auth.get("erreur", "Reconnexion YouTube requise.")}
        prepared = await asyncio.to_thread(
            prepare_single_upload, project, str(payload.get("video_rel") or ""), account_id,
            bool(payload.get("force_possible_duplicate", False)),
            str(payload.get("thumbnail_rel") or ""),
        )
        if not prepared.get("ok"):
            return prepared
        queue = str(prepared["queue"])
        lock_key = f"{account_id}:{queue}"
        with _SINGLE_UPLOAD_LOCKS_GUARD:
            lock = _SINGLE_UPLOAD_LOCKS.setdefault(lock_key, threading.Lock())
        if not lock.acquire(blocking=False):
            return {"ok": False, "already_running": True, "erreur": "L’envoi est déjà en cours."}

        def _run_single_upload():
            try:
                executer_lot_upload(queue)
            finally:
                lock.release()

        threading.Thread(target=_run_single_upload, daemon=True,
                         name=f"youtube-upload-one-{project_id[:16]}").start()
        return {"ok": True, "message": "Envoi démarré avec la miniature choisie vers le compte YouTube sélectionné.",
                "queue": Path(queue).name, "title": prepared.get("title"), "account_id": account_id}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/uploads/send-thumbnail")
async def api_upload_send_thumbnail(request: Request):
    """Répare uniquement la miniature d’une vidéo déjà confirmée sur YouTube."""
    try:
        payload = await request.json()
        from modules.youtube_analyzer.youtube_accounts import active_account_id, list_accounts
        from modules.youtube_analyzer.youtube_upload import verifier_compte_upload
        from modules.youtube_analyzer.upload_discovery import retry_thumbnail_only
        project_id = str(payload.get("project_id") or "")
        project = _atelier_project_path(project_id)
        account_id = str(payload.get("account_id") or active_account_id())
        if account_id not in {str(account.get("id") or "") for account in list_accounts()}:
            return {"ok": False, "erreur": "Compte YouTube inconnu."}
        auth = await asyncio.to_thread(verifier_compte_upload, account_id)
        if not auth.get("ok"):
            return {"ok": False, "requires_reconnect": True, "account_id": account_id,
                    "erreur": auth.get("erreur", "Reconnexion YouTube requise.")}
        video_rel = str(payload.get("video_rel") or "")
        video_id = str(payload.get("video_id") or "")
        lock_key = f"thumbnail:{account_id}:{video_id}"
        with _SINGLE_UPLOAD_LOCKS_GUARD:
            lock = _SINGLE_UPLOAD_LOCKS.setdefault(lock_key, threading.Lock())
        if not lock.acquire(blocking=False):
            return {"ok": False, "already_running": True, "erreur": "L’envoi de cette miniature est déjà en cours."}
        try:
            result = await asyncio.to_thread(retry_thumbnail_only, project, video_rel, account_id, video_id)
        finally:
            lock.release()
        return result
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/atelier/open-video")
async def api_atelier_open_video(request: Request):
    """Ouvre l’Explorateur en sélectionnant précisément le fichier demandé."""
    try:
        payload = await request.json()
        project = _atelier_project_path(str(payload.get("project_id") or ""))
        target = (project / str(payload.get("video_rel") or "")).resolve()
        if project not in target.parents or not target.is_file() or target.suffix.lower() != ".mp4":
            return {"ok": False, "erreur": "Fichier vidéo introuvable dans ce projet."}
        if os.name != "nt":
            return {"ok": False, "erreur": "L’ouverture directe dans l’Explorateur Windows est disponible sur le PC local."}
        subprocess.Popen(["explorer.exe", f"/select,{target}"])
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post('/api/project-library/preview')
async def project_library_preview():
    from modules.youtube_analyzer.project_library import preview, registry, _write_json_atomic
    report = await asyncio.to_thread(preview, True)
    _write_json_atomic(registry().with_name('library_preview.json'), report)
    return report


@app.post('/api/project-library/apply')
async def project_library_apply():
    from modules.youtube_analyzer.project_library import apply, registry, _read_json
    try:
        path = registry().with_name('library_preview.json')
        import time
        if not path.exists() or time.time()-path.stat().st_mtime>1800:
            raise ValueError('Relance le diagnostic avant de classer.')
        report = _read_json(path)
        result = await asyncio.to_thread(apply, report)
        path.unlink(missing_ok=True)
        return result
    except Exception as exc:
        return {'ok':False,'erreur':str(exc)}


@app.post('/api/project-library/undo')
async def project_library_undo():
    from modules.youtube_analyzer.project_library import undo
    try:
        return await asyncio.to_thread(undo)
    except Exception as exc:
        return {'ok':False,'erreur':str(exc)}


@app.get('/api/project-library/media/{key}')
async def project_library_media(key: str):
    from modules.youtube_analyzer.project_library import registry, _read_json
    item = _read_json(registry()).get('items',{}).get(key,{})
    file = Path(item.get('source','')).resolve()
    if paths.PROJECTS_DIR.resolve() not in file.parents or not file.is_file():
        return {'ok':False,'erreur':'Fichier introuvable'}
    return FileResponse(str(file),media_type='video/mp4')


@app.post('/api/project-library/open/{key}')
async def project_library_open(key: str):
    from modules.youtube_analyzer.project_library import registry, _read_json
    item = _read_json(registry()).get('items',{}).get(key,{})
    folder = Path(item.get('destination','')).resolve()
    if paths.PROJECTS_DIR.resolve() not in folder.parents or not folder.is_dir():
        return {'ok':False,'erreur':'Dossier introuvable'}
    os.startfile(str(folder))
    return {'ok':True}


@app.on_event('startup')
async def start_local_upload_calendar():
    from modules.youtube_analyzer.local_upload_schedule import start_worker
    start_worker()
    from modules.youtube_analyzer.comment_reply_scheduler import start_worker as start_reply_worker
    start_reply_worker()


@app.on_event('shutdown')
async def stop_local_upload_calendar():
    from modules.youtube_analyzer.local_upload_schedule import STOP
    STOP.set()
    from modules.youtube_analyzer.comment_reply_scheduler import stop_worker as stop_reply_worker
    stop_reply_worker()


@app.get('/api/local-uploads')
async def local_upload_inventory():
    from modules.youtube_analyzer.local_upload_schedule import tasks
    from modules.youtube_analyzer.upload_discovery import discover_uploads
    from modules.youtube_analyzer.youtube_accounts import active_account_id
    records = await asyncio.to_thread(discover_uploads, paths.PROJECTS_DIR)
    for folder in paths.PROJECTS_DIR.iterdir():
        if folder.is_dir() and not (folder / 'project.json').exists():
            children = await asyncio.to_thread(discover_uploads, folder)
            for item in children:
                item['id'] = folder.name + '/' + item['id']
            records.extend(children)
    from modules.youtube_analyzer.youtube_accounts import list_accounts as yt_accounts
    from modules.facebook.facebook_platform import list_accounts as fb_accounts
    from modules.tiktok.tiktok_platform import list_accounts as tiktok_accounts
    accounts = {'youtube': [{'id': a['id'], 'name': a.get('name', a['id'])} for a in yt_accounts()],
                'facebook': [{'id': a['id'], 'name': a.get('name', a['id']),
                              'page_id': a.get('status', {}).get('page_id', ''),
                              'page_name': a.get('status', {}).get('page_name', '')} for a in fb_accounts()],
                'tiktok': [{'id': a['id'], 'name': a.get('name', a['id']),
                            'connected': bool(a.get('status', {}).get('configured')),
                            'scopes': a.get('status', {}).get('scopes', [])} for a in tiktok_accounts()]}
    return {'ok': True, 'projects': records, 'tasks': tasks(), 'account_id': active_account_id(), 'accounts': accounts,
            'timezone': str(datetime.now().astimezone().tzinfo)}


@app.post('/api/local-uploads')
async def local_upload_plan(request: Request):
    from modules.youtube_analyzer.local_upload_schedule import prepare
    from modules.youtube_analyzer.youtube_accounts import active_account_id
    try:
        data = await request.json()
        account = str(data.get('account_id') or '')
        platform = data.get('platform', 'youtube')
        page_id = ''
        if platform == 'youtube':
            from modules.youtube_analyzer.youtube_accounts import list_accounts
            if account not in [a['id'] for a in list_accounts()]:
                raise ValueError('Compte YouTube inconnu.')
        elif platform == 'facebook':
            from modules.facebook.facebook_platform import status
            page_id = str(status(account).get('page_id') or '')
            if not page_id or page_id != str(data.get('page_id') or ''):
                raise ValueError('Choisis une Page Facebook connectée, puis actualise.')
        elif platform == 'tiktok':
            from modules.tiktok.tiktok_platform import status
            tiktok = status(account)
            scopes = set(tiktok.get('scopes') or [])
            if not tiktok.get('configured') or not scopes.intersection({'video.upload', 'video.publish'}):
                raise ValueError('Connecte un compte TikTok avec le droit video.upload, puis actualise.')
        else:
            raise ValueError('Plateforme invalide.')
        entries = await asyncio.to_thread(prepare, data.get('selection', []), data.get('start', ''),
                                         data.get('times', []), account, bool(data.get('save')),
                                         platform, data.get('visibility', 'private'), page_id)
        return {'ok': True, 'entries': entries}
    except Exception as exc:
        return {'ok': False, 'erreur': str(exc)}


@app.delete('/api/local-uploads/{task_id}')
async def local_upload_cancel(task_id: str):
    from modules.youtube_analyzer.local_upload_schedule import cancel
    try:
        cancel(task_id)
        return {'ok': True}
    except Exception as exc:
        return {'ok': False, 'erreur': str(exc)}


@app.post("/api/uploads/{project_id}/prepare")
async def api_upload_prepare(project_id: str):
    """Prépare une file locale; aucune donnée n'est envoyée à YouTube ici."""
    try:
        project = _atelier_project_path(project_id)
        from modules.youtube_analyzer.youtube_accounts import active_account_id
        from modules.youtube_analyzer.upload_discovery import prepare_upload_queue
        from modules.youtube_analyzer.youtube_upload import verifier_compte_upload
        account_id = active_account_id()
        auth = await asyncio.to_thread(verifier_compte_upload, account_id)
        if not auth.get("ok"):
            return {
                "ok": False,
                "requires_reconnect": True,
                "account_id": account_id,
                "erreur": auth.get("erreur", "Reconnexion Google / YouTube requise avant de préparer l'upload."),
            }
        return await asyncio.to_thread(prepare_upload_queue, project, account_id)
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/uploads/{project_id}/send")
async def api_upload_send(project_id: str):
    """Démarre explicitement l'upload privé de la file du projet, en arrière-plan."""
    try:
        project = _atelier_project_path(project_id)
        from modules.youtube_analyzer.youtube_accounts import active_account_id
        from modules.youtube_analyzer.upload_discovery import prepare_upload_queue
        from modules.youtube_analyzer.youtube_upload import verifier_compte_upload
        account_id = active_account_id()
        auth = await asyncio.to_thread(verifier_compte_upload, account_id)
        if not auth.get("ok"):
            return {
                "ok": False,
                "requires_reconnect": True,
                "account_id": account_id,
                "erreur": auth.get("erreur", "Reconnexion Google / YouTube requise avant l'upload."),
            }
        prepared = await asyncio.to_thread(prepare_upload_queue, project, account_id)
        if not prepared.get("ok"):
            return prepared
        from modules.youtube_analyzer.youtube_upload import executer_lot_upload
        import threading
        queue = prepared["queue"]
        threading.Thread(target=executer_lot_upload, args=(queue,), daemon=True,
                         name=f"youtube-upload-{project_id[:28]}").start()
        return {"ok": True, "message": "Upload privé démarré. La page affichera la progression.", "queue": queue}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/uploads/{project_id}/schedule-youtube")
async def api_upload_schedule_youtube(project_id: str, request: Request):
    """Envoie une vidéo en privé et laisse YouTube la publier à l'heure choisie."""
    try:
        payload = await request.json()
        project = _atelier_project_path(project_id)
        from modules.youtube_analyzer.youtube_accounts import active_account_id
        from modules.youtube_analyzer.upload_discovery import prepare_scheduled_upload
        prepared = await asyncio.to_thread(
            prepare_scheduled_upload, project, active_account_id(),
            str(payload.get("video_rel") or ""), str(payload.get("publish_at") or ""),
            str(payload.get("thumbnail_rel") or ""),
        )
        if not prepared.get("ok"):
            return prepared
        from modules.youtube_analyzer.youtube_upload import executer_lot_upload
        threading.Thread(target=executer_lot_upload, args=(prepared["queue"],), daemon=True,
                         name=f"youtube-scheduled-{project_id[:24]}").start()
        return {"ok": True, "message": "Upload privé démarré. YouTube publiera à l'heure choisie après confirmation.", **prepared}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}

@app.get("/api/atelier/media/{projet}/{chemin:path}")
async def api_atelier_media(projet: str, chemin: str):
    """Sert uniquement un artefact situé dans PROJECTS_DIR (lecture seule)."""
    root = paths.PROJECTS_DIR.resolve()
    cible = (root / projet / chemin).resolve()
    if root not in cible.parents or not cible.is_file():
        return {"ok": False, "erreur": "Fichier introuvable"}
    types = {'.mp4':'video/mp4','.wav':'audio/wav','.mp3':'audio/mpeg','.m4a':'audio/mp4','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.srt':'text/plain','.txt':'text/plain'}
    return FileResponse(str(cible), media_type=types.get(cible.suffix.lower(), 'application/octet-stream'))

@app.post("/api/atelier/audio-edit")
async def api_atelier_audio_edit(request: Request):
    """Applique des effets audio sur une copie, sans modifier l'original."""
    try:
        data = await request.json()
        root = paths.PROJECTS_DIR.resolve()
        project = str(data.get("projet", "")); rel = str(data.get("chemin", ""))
        src = (root / project / rel).resolve()
        if root not in src.parents or not src.is_file() or src.suffix.lower() not in {'.wav','.mp3','.m4a'}:
            return {"ok": False, "erreur": "Audio introuvable"}
        def num(k, default=0.0):
            try: return max(0.0, float(data.get(k, default) or default))
            except Exception: return default
        start, end = num('debut'), num('fin')
        if end and end <= start: return {"ok": False, "erreur": "La fin doit être supérieure au début"}
        filters = []
        if start: filters.append(f"atrim=start={start:g}")
        if end: filters.append(f"atrim=end={end:g}")
        if num('fade_in'): filters.append(f"afade=t=in:st=0:d={min(num('fade_in'),30):g}")
        if num('fade_out'):
            fade_d = min(num('fade_out'), 30)
            if end:
                fade_start = max(0, (end - start) - fade_d)
            else:
                probe = subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(src)], capture_output=True, text=True, timeout=30)
                duration = float((probe.stdout or '0').strip() or 0)
                fade_start = max(0, duration - start - fade_d)
            filters.append(f"afade=t=out:st={fade_start:g}:d={fade_d:g}")
        vol = min(3.0, max(0.1, num('volume', 1.0)))
        filters.append(f"volume={vol:g}")
        if data.get('eq', True): filters.append('equalizer=f=2500:t=q:w=1:g=1.5')
        if data.get('reverb', False): filters.append('aecho=0.8:0.7:55:0.18')
        out = src.with_name(src.stem + "_edit" + src.suffix)
        cmd = ['ffmpeg','-y','-i',str(src),'-af',','.join(filters),'-c:a','pcm_s16le' if out.suffix.lower()=='.wav' else 'aac',str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            return {"ok": False, "erreur": (proc.stderr or 'FFmpeg a échoué')[-1200:]}
        return {"ok": True, "fichier": str(out), "rel": out.relative_to(root / project).as_posix()}
    except subprocess.TimeoutExpired:
        return {"ok": False, "erreur": "Timeout FFmpeg (5 minutes)"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


def _thumbnail_text_warnings(text: str) -> list[str]:
    """Signale les fautes fréquentes sans réécrire silencieusement le titre."""
    import re
    value = str(text or "")
    checks = [
        (r"\bmon\s+famille\b", "Préférer « ma famille » (famille est féminin)."),
        (r"\bune\s+psaume\b", "Préférer « un psaume » (psaume est masculin)."),
        (r"\bprière\s+puissante\s+travail\b", "Titre ambigu : préciser « Prière puissante pour le travail » ou un autre sens."),
    ]
    return [message for pattern, message in checks if re.search(pattern, value, re.I)]


@app.get("/api/atelier/thumbnails/{project_id}")
async def api_atelier_thumbnails(project_id: str):
    """Liste les vignettes et leurs textes éditables, sans ouvrir PhotoCraft."""
    try:
        project = _atelier_project_path(project_id)
        candidates = []
        main_png = project / "thumbnail" / "thumbnail.png"
        if main_png.is_file():
            candidates.append(("thumbnail", main_png, project / "thumbnail" / "thumbnail_meta.json"))
        for png in sorted((project / "thumbnails").glob("*.png")) if (project / "thumbnails").is_dir() else []:
            candidates.append((png.stem, png, png.with_suffix(".meta.json")))
        items = []
        for thumb_id, png, meta_path in candidates:
            try:
                meta = paths.lire_json(meta_path) if meta_path.is_file() else {}
            except Exception:
                meta = {}
            text = {key: str(meta.get(key) or "") for key in ("titre", "verset", "cta")}
            items.append({
                "id": thumb_id, "image_rel": png.relative_to(project).as_posix(),
                "meta_rel": meta_path.relative_to(project).as_posix() if meta_path.is_file() else "",
                "photocraft_rel": (
                    (project / "thumbnail" / "photocraft" / "thumbnail.photocraft.json").relative_to(project).as_posix()
                    if thumb_id == "thumbnail" and (project / "thumbnail" / "photocraft" / "thumbnail.photocraft.json").is_file()
                    else (png.parent / f"{png.stem}.photocraft" / "thumbnail.photocraft.json").relative_to(project).as_posix()
                    if (png.parent / f"{png.stem}.photocraft" / "thumbnail.photocraft.json").is_file() else ""
                ),
                "text": text, "warnings": _thumbnail_text_warnings(" ".join(text.values())),
                "ai_assets": meta.get("ai_assets") or [],
                "ai_asset_keywords": meta.get("ai_asset_keywords") or [],
                "content_type": meta.get("content_type") or ("short" if png.parent.name == "thumbnails" else "long_video"),
            })
        return {"ok": True, "thumbnails": items}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/atelier/thumbnails/{project_id}/upload")
async def api_atelier_thumbnail_upload(project_id: str, fichier: UploadFile = File(...),
                                       video_rel: str = Form(...)):
    """Enregistre une miniature longue choisie par l’utilisateur dans le projet."""
    try:
        import hashlib
        project = _atelier_project_path(project_id)
        video = (project / str(video_rel or "")).resolve()
        if project not in video.parents or not video.is_file() or video.suffix.lower() != ".mp4":
            return {"ok": False, "erreur": "Vidéo finale introuvable dans ce projet."}
        from modules.youtube_analyzer.upload_discovery import _video_files, _read_json
        if video not in _video_files(project):
            return {"ok": False, "erreur": "Seuls les exports finaux de l’Atelier sont acceptés."}
        if re.search(r"short_\d+", video.stem, re.I):
            return {"ok": False, "erreur": "Cette commande est réservée aux vidéos longues."}
        suffix = Path(fichier.filename or "").suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg"}:
            return {"ok": False, "erreur": "Choisis une image PNG ou JPEG."}
        content = await fichier.read(2 * 1024 * 1024 + 1)
        if len(content) > 2 * 1024 * 1024:
            return {"ok": False, "erreur": "L’image dépasse 2 Mo. Réduis-la puis réessaie."}
        from PIL import Image
        import io
        try:
            with Image.open(io.BytesIO(content)) as image:
                image.verify()
            with Image.open(io.BytesIO(content)) as image:
                actual_format = str(image.format or "").upper()
                if actual_format not in {"PNG", "JPEG"}:
                    return {"ok": False, "erreur": "Le contenu doit être une image PNG ou JPEG."}
                if (actual_format == "PNG" and suffix != ".png") or (actual_format == "JPEG" and suffix not in {".jpg", ".jpeg"}):
                    return {"ok": False, "erreur": "L’extension du fichier ne correspond pas au format réel de l’image."}
                if image.width < 640 or image.height < 360:
                    return {"ok": False, "erreur": "La miniature doit mesurer au moins 640 × 360 pixels."}
                if abs((image.width / image.height) - (16 / 9)) > 0.08:
                    return {"ok": False, "erreur": "La miniature doit être au format paysage 16:9."}
        except Exception:
            return {"ok": False, "erreur": "Le fichier image ne peut pas être lu."}
        digest = hashlib.sha256(content).hexdigest()[:12]
        target_dir = project / "thumbnail"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"youtube_manual_{digest}{suffix}"
        if not target.exists():
            temp = target.with_name(target.name + ".tmp")
            temp.write_bytes(content)
            temp.replace(target)
        rel = target.relative_to(project).as_posix()
        mapping_path = project / "youtube_thumbnail_overrides.json"
        mapping = _read_json(mapping_path)
        mapping[video.relative_to(project).as_posix()] = rel
        from modules.youtube_analyzer.youtube_upload import _write_json_atomic
        _write_json_atomic(mapping_path, mapping)
        return {"ok": True, "image_rel": rel, "message": "Miniature enregistrée et sélectionnée pour cette vidéo."}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/atelier/thumbnails/{project_id}/generate")
async def api_atelier_thumbnail_generate(project_id: str, request: Request):
    """Génère sur demande une miniature longue avec le générateur Studio IA existant."""
    try:
        project = _atelier_project_path(project_id)
        payload = await request.json()
        video = (project / str(payload.get("video_rel") or "")).resolve()
        if project not in video.parents or not video.is_file() or video.suffix.lower() != ".mp4":
            return {"ok": False, "erreur": "Vidéo finale introuvable dans ce projet."}
        from modules.youtube_analyzer.upload_discovery import _video_files, _read_json
        if video not in _video_files(project):
            return {"ok": False, "erreur": "Seuls les exports finaux de l’Atelier sont acceptés."}
        if re.search(r"short_\d+", video.stem, re.I):
            return {"ok": False, "erreur": "La génération de cette miniature est réservée aux vidéos longues."}
        project_data, plan = _read_json(project / "project.json"), _read_json(project / "plan.json")
        project_data.setdefault("titre_video", project_data.get("titre") or project_data.get("sujet") or plan.get("sujet") or video.stem)
        project_data.setdefault("sujet", plan.get("sujet") or project_data.get("titre_video"))
        project_data.setdefault("type_contenu", plan.get("type_contenu") or "generic")
        from modules.thumbnail.unified_thumbnail import creer_thumbnail
        result = await asyncio.to_thread(creer_thumbnail, project, project_data, "long_video", "14")
        image = Path(result.get("png") or project / "thumbnail" / "thumbnail.png").resolve()
        if project not in image.parents or not image.is_file():
            return {"ok": False, "erreur": "Le générateur n’a pas produit de PNG dans le projet."}
        return {"ok": True, "image_rel": image.relative_to(project).as_posix(),
                "message": "Miniature créée par Studio IA. Elle sera incluse au prochain upload de cette vidéo."}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/atelier/thumbnails/{project_id}/{thumb_id}")
async def api_atelier_thumbnail_update(project_id: str, thumb_id: str, request: Request):
    """Ré-exporte une vignette avec les textes corrigés au même emplacement."""
    try:
        import shutil
        import tempfile
        project = _atelier_project_path(project_id)
        if thumb_id == "thumbnail":
            target_png, target_meta = project / "thumbnail" / "thumbnail.png", project / "thumbnail" / "thumbnail_meta.json"
        else:
            if Path(thumb_id).name != thumb_id:
                return {"ok": False, "erreur": "Identifiant de vignette invalide"}
            target_png, target_meta = project / "thumbnails" / f"{thumb_id}.png", project / "thumbnails" / f"{thumb_id}.meta.json"
        if not target_png.is_file():
            return {"ok": False, "erreur": "Vignette introuvable"}
        old_meta = paths.lire_json(target_meta) if target_meta.is_file() else {}
        payload = await request.json()
        text = {key: " ".join(str(payload.get(key) or "").split()) for key in ("titre", "verset", "cta")}
        if not text["titre"]:
            return {"ok": False, "erreur": "Le titre de la miniature est requis"}
        project_data = paths.lire_json(project / "project.json")
        # Une retouche de texte ne doit pas changer arbitrairement le décor
        # choisi pour une miniature déjà validée.
        old_background = old_meta.get("background")
        if old_background and Path(str(old_background)).is_file():
            images_data = dict(project_data.get("images_data") or {})
            images_data["backgrounds"] = [str(old_background)]
            project_data["images_data"] = images_data
        project_data.update({
            "thumbnail_text": text,
            # Une correction typographique conserve les mêmes illustrations
            # IA, au lieu de générer et facturer de nouvelles images.
            "thumbnail_asset_layers": old_meta.get("ai_assets") or [],
            "thumbnail_composition": old_meta.get("composition") or project_data.get("thumbnail_composition"),
            "thumbnail_template": old_meta.get("template_key") or project_data.get("thumbnail_template"),
        })
        from modules.thumbnail.unified_thumbnail import creer_thumbnail
        content_type = old_meta.get("content_type") or ("short" if target_png.parent.name == "thumbnails" else "long_video")
        # Le générateur écrit normalement dans ``thumbnail/``. On le fait
        # travailler dans un répertoire temporaire afin que l'édition d'un
        # Short ne modifie jamais par effet de bord la miniature longue.
        with tempfile.TemporaryDirectory(prefix="studioia_thumb_") as temp_dir:
            result = await asyncio.to_thread(
                creer_thumbnail, Path(temp_dir), project_data, content_type,
                str(old_meta.get("style_key") or "14")
            )
            shutil.copy2(Path(result["png"]), target_png)
            shutil.copy2(Path(result["meta_json"]), target_meta)
            source_pack = Path(temp_dir) / "thumbnail" / "photocraft"
            target_pack = (project / "thumbnail" / "photocraft") if thumb_id == "thumbnail" else target_png.parent / f"{target_png.stem}.photocraft"
            if source_pack.is_dir():
                shutil.copytree(source_pack, target_pack, dirs_exist_ok=True)
        return {"ok": True, "image_rel": target_png.relative_to(project).as_posix(), "warnings": _thumbnail_text_warnings(" ".join(text.values()))}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/tts/elevenlabs/voices")
async def api_elevenlabs_voices():
    """Voix ElevenLabs du compte courant, sans exposer de secret au navigateur."""
    try:
        from modules.tts.elevenlabs_engine import list_voices
        return {"ok": True, "voices": await asyncio.to_thread(list_voices)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/tts/elevenlabs/preview")
async def api_elevenlabs_preview(voice_id: str = "", speed: float = 0.84,
                                 language: str = ""):
    """Aperçu court avec le même débit que les futures générations."""
    try:
        from modules.tts.elevenlabs_engine import generate, normaliser_vitesse
        import hashlib
        voice_id = str(voice_id or "").strip()
        if not voice_id:
            return HTMLResponse("Choisis d'abord une voix ElevenLabs.", status_code=400)
        speed = normaliser_vitesse(speed)
        language = str(language or "").strip().lower()
        key = hashlib.sha256(f"{voice_id}:{speed:.3f}:{language}".encode("utf-8")).hexdigest()[:20]
        preview_dir = paths.DATA_DIR / "tts_previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        output = preview_dir / f"elevenlabs_{key}.wav"
        # Cache local : réécouter la même voix ne consomme pas de crédits.
        if not output.is_file() or output.stat().st_size < 4096:
            samples = {
                "fr": ("Prends doucement le temps de respirer. Que ces paroles "
                       "apportent la paix dans ton cœur, avec calme et confiance."),
                "ht": ("Pran yon ti souf dousman. Se pou pawòl sa yo pote lapè "
                       "ak espwa nan kè ou."),
            }
            sample = samples.get(language[:2],
                                 "Take a slow breath. Let these words settle gently in your heart. "
                                 "You are safe, and this moment is yours.")
            await asyncio.to_thread(generate, sample, str(output), voice_id, speed=speed)
        return FileResponse(output, media_type="audio/wav", filename="elevenlabs_preview.wav")
    except Exception as exc:
        return HTMLResponse(f"Aperçu ElevenLabs impossible : {type(exc).__name__}: {exc}", status_code=400)


@app.get("/api/tts/elevenlabs/library")
async def api_elevenlabs_voice_library(language: str = "", gender: str = ""):
    try:
        from modules.tts.elevenlabs_engine import search_voice_library
        return {"ok": True, "voices": await asyncio.to_thread(search_voice_library, language, gender)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/tts/elevenlabs/library/add")
async def api_elevenlabs_voice_library_add(request: Request):
    try:
        data = await request.json()
        from modules.tts.elevenlabs_engine import add_library_voice
        voice_id = await asyncio.to_thread(add_library_voice, str(data.get("owner_id") or ""), str(data.get("voice_id") or ""), str(data.get("name") or "Voix ElevenLabs"))
        return {"ok": True, "voice_id": voice_id}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


def _atelier_project_path(project_id: str) -> Path:
    """Résout un projet Atelier sans permettre de sortir de PROJECTS_DIR."""
    root = paths.PROJECTS_DIR.resolve()
    project = (root / str(project_id or "")).resolve()
    if root not in project.parents or not project.is_dir():
        raise ValueError("Projet introuvable")
    return project


@app.post("/api/projects/{project_id}/optimize-upload")
async def api_project_optimize_upload(project_id: str):
    """Prépare une copie compacte de l'export final, sans toucher au master."""
    try:
        project = _atelier_project_path(project_id)
        data = paths.lire_json(project / "project.json")
        relative = str(data.get("fichier_final") or "")
        video = (project / relative).resolve()
        if project not in video.parents or not video.is_file():
            return {"ok": False, "erreur": "Export final introuvable pour ce projet."}
        from modules.video.upload_optimizer import optimiser_pour_upload
        result = await asyncio.to_thread(optimiser_pour_upload, str(video))
        if result.get("ok"):
            data["fichier_upload"] = str(Path(result["chemin"]).relative_to(project)).replace("\\", "/")
            data["upload_optimization"] = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "source": relative, "result": result,
            }
            from modules.automation.job_state import atomic_write_json
            atomic_write_json(project / "project.json", data)
        return result
    except Exception as exc:
        return {"ok": False, "erreur": f"Optimisation impossible : {type(exc).__name__}: {exc}"}


@app.get("/api/atelier/storyboard/{project_id}")
async def api_atelier_storyboard(project_id: str):
    """Charge ou construit le storyboard temporel d'un projet, à la demande."""
    try:
        project = _atelier_project_path(project_id)
        storyboard_path = project / "review" / "storyboard.json"
        if not storyboard_path.is_file():
            project_data = paths.lire_json(project / "project.json")
            from modules.brain.script_analysis import analyser_projet
            analyser_projet(str(project), str(project_data.get("langue") or "fr"))
        storyboard = paths.lire_json(storyboard_path)
        if not isinstance(storyboard.get("beats"), list):
            return {"ok": False, "erreur": "Storyboard indisponible : les chapitres ne sont pas encore prêts."}
        media = []
        allowed = {".png", ".jpg", ".jpeg", ".mp4", ".webm"}
        for file in project.rglob("*"):
            if file.is_file() and file.suffix.lower() in allowed:
                media.append({
                    "rel": file.relative_to(project).as_posix(),
                    "name": file.name,
                    "type": "video" if file.suffix.lower() in {".mp4", ".webm"} else "image",
                })
        return {"ok": True, "storyboard": storyboard, "media": media[:500]}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/atelier/storyboard/{project_id}/{beat_id}")
async def api_atelier_storyboard_update(project_id: str, beat_id: str, request: Request):
    """Modifie un beat sans écraser les artefacts ; le choix est verrouillable."""
    try:
        from modules.automation.job_state import atomic_write_json

        project = _atelier_project_path(project_id)
        storyboard_path = project / "review" / "storyboard.json"
        storyboard = paths.lire_json(storyboard_path)
        beats = storyboard.get("beats") if isinstance(storyboard, dict) else None
        if not isinstance(beats, list):
            return {"ok": False, "erreur": "Storyboard introuvable"}
        beat = next((item for item in beats if str(item.get("id")) == beat_id), None)
        if beat is None:
            return {"ok": False, "erreur": "Plan introuvable"}

        payload = await request.json()
        if "visual_query" in payload:
            query = " ".join(str(payload.get("visual_query") or "").split())[:180]
            if not query:
                return {"ok": False, "erreur": "La recherche visuelle ne peut pas être vide"}
            beat["visual_query"] = query
        if "locked" in payload:
            beat["locked"] = bool(payload.get("locked"))

        project_data = paths.lire_json(project / "project.json")
        mapping = project_data.setdefault("visual_mapping", {})
        if "media_rel" in payload:
            media_rel = str(payload.get("media_rel") or "").strip().replace("\\", "/")
            if media_rel:
                media_path = (project / media_rel).resolve()
                allowed = {".png", ".jpg", ".jpeg", ".mp4", ".webm"}
                if project not in media_path.parents or not media_path.is_file() or media_path.suffix.lower() not in allowed:
                    return {"ok": False, "erreur": "Média invalide ou extérieur au projet"}
                media_type = "video" if media_path.suffix.lower() in {".mp4", ".webm"} else "image"
                beat["media"] = {"chemin": media_rel, "type": media_type, "selected_by": "user"}
                # Compatibilité immédiate : le renderer historique travaille
                # encore au niveau chapitre. Le beat choisi devient le visuel
                # explicite de ce chapitre jusqu'au renderer multi-beats.
                mapping[str(beat.get("chapter_id") or "")] = {
                    "chemin": media_rel, "type": media_type, "score": 1.0,
                    "source": "atelier", "beat_id": beat_id,
                }
            else:
                beat["media"] = None
                chapter_id = str(beat.get("chapter_id") or "")
                if mapping.get(chapter_id, {}).get("beat_id") == beat_id:
                    mapping.pop(chapter_id, None)

        beat["updated_at"] = datetime.now().isoformat()
        atomic_write_json(storyboard_path, storyboard)
        atomic_write_json(project / "project.json", project_data)
        return {"ok": True, "beat": beat, "renderer_scope": "chapter"}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/channels", response_class=HTMLResponse)
async def channels_page(request: Request):
    """Profils de production multi-chaînes (aucun secret OAuth ici)."""
    # Affichage initial côté serveur : les comptes restent visibles même si un
    # navigateur bloque ou interrompt le JavaScript de chargement dynamique.
    try:
        from modules.tiktok.tiktok_platform import list_accounts as list_tiktok_accounts
        tiktok_accounts = list_tiktok_accounts()
    except Exception:
        tiktok_accounts = []
    return templates.TemplateResponse(request, "channels.html", {
        "now": datetime.now().isoformat(),
        "tiktok_accounts": tiktok_accounts,
    })


@app.get("/api/youtube/accounts")
async def api_youtube_accounts():
    """Liste les comptes OAuth locaux sans jamais exposer leurs jetons."""
    from modules.youtube_analyzer.youtube_accounts import active_account_id, list_accounts
    from modules.youtube_analyzer.youtube_upload import statut_auth
    active_id = active_account_id()
    accounts = []
    for account in list_accounts():
        safe = {key: value for key, value in account.items() if key != "token_path"}
        safe["is_active"] = str(account.get("id") or "") == active_id
        safe["auth"] = statut_auth(str(account.get("id") or ""))
        accounts.append(safe)
    return {"ok": True, "active_account_id": active_id, "accounts": accounts}


@app.post("/api/youtube/accounts")
async def api_youtube_accounts_create(request: Request):
    """Crée un emplacement OAuth séparé. L'autorisation Google reste manuelle."""
    data = await request.json()
    from modules.youtube_analyzer.youtube_accounts import create_account
    name = str(data.get("name") or "").strip()
    if not name:
        return {"ok": False, "erreur": "Nom du compte requis."}
    return {"ok": True, "account": create_account(name)}


@app.post("/api/youtube/accounts/{account_id}/active")
async def api_youtube_account_active(account_id: str):
    """Définit le compte YouTube actif par défaut dans StudioIA."""
    from modules.youtube_analyzer.youtube_accounts import set_active_account
    try:
        active_id = set_active_account(account_id)
    except KeyError as exc:
        return {"ok": False, "erreur": str(exc)}
    return {"ok": True, "active_account_id": active_id}


@app.post("/api/youtube/oauth/start/{account_id}")
async def api_youtube_oauth_start(account_id: str):
    """Démarre le consentement Google dans le navigateur de l'utilisateur.

    La route ne reçoit ni e-mail ni mot de passe : Google les demande lui-même.
    """
    from modules.youtube_analyzer.youtube_accounts import list_accounts
    from modules.youtube_analyzer.youtube_upload import auth_flow, client_secret_exists
    if not client_secret_exists():
        return {"ok": False, "erreur": "client_secret.json Google manquant."}
    if account_id not in {item.get("id") for item in list_accounts()}:
        return {"ok": False, "erreur": "Compte YouTube inconnu."}
    threading.Thread(target=lambda: auth_flow(account_id), daemon=True).start()
    return {"ok": True, "message": "La fenêtre Google de connexion va s’ouvrir. Termine l’autorisation puis reviens ici."}


@app.get("/api/tiktok/accounts")
async def api_tiktok_accounts():
    from modules.tiktok.tiktok_platform import list_accounts
    return {"ok": True, "accounts": list_accounts()}


@app.get("/api/facebook/accounts")
async def api_facebook_accounts():
    from modules.facebook.facebook_platform import list_accounts
    return {"ok": True, "accounts": list_accounts()}


@app.post("/api/facebook/accounts")
async def api_facebook_accounts_create(request: Request):
    from modules.facebook.facebook_platform import create_account
    name = str((await request.json()).get("name") or "").strip()
    if not name: return {"ok": False, "erreur": "Nom du compte Facebook requis."}
    return {"ok": True, "account": create_account(name)}


@app.get("/api/facebook/oauth/start/{account_id}")
async def api_facebook_oauth_start(account_id: str):
    from fastapi.responses import RedirectResponse
    from modules.facebook.facebook_platform import authorization_url
    try: return RedirectResponse(authorization_url(account_id))
    except Exception as exc: return JSONResponse({"ok": False, "erreur": str(exc)}, status_code=400)


@app.get("/api/facebook/oauth/callback")
async def api_facebook_oauth_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    from modules.facebook.facebook_platform import _load, _pending, _read, complete_authorization
    if error: return HTMLResponse(f"<h2>Connexion Facebook refusée</h2><p>{error_description or error}</p>", status_code=400)
    account_id = next((aid for aid in _load().get("accounts", {}) if _read(_pending(aid), {}).get("state") == state), "")
    try:
        available = complete_authorization(account_id, code, state)
        return HTMLResponse(f"<h2>Facebook connecté.</h2><p>{len(available)} Page(s) trouvée(s). Reviens dans Zach Prod pour choisir la Page.</p>")
    except Exception as exc: return HTMLResponse(f"<h2>Connexion Facebook impossible</h2><p>{exc}</p>", status_code=400)


@app.get("/api/facebook/accounts/{account_id}/pages")
async def api_facebook_pages(account_id: str):
    try:
        from modules.facebook.facebook_platform import pages
        return {"ok": True, "pages": await asyncio.to_thread(pages, account_id)}
    except Exception as exc: return {"ok": False, "erreur": str(exc)}


@app.post("/api/facebook/accounts/{account_id}/page")
async def api_facebook_select_page(account_id: str, request: Request):
    try:
        from modules.facebook.facebook_platform import select_page
        page = await asyncio.to_thread(select_page, account_id, str((await request.json()).get("page_id") or ""))
        return {"ok": True, "page": {"id": page["id"], "name": page["name"]}}
    except Exception as exc: return {"ok": False, "erreur": str(exc)}


@app.post("/api/facebook/accounts/{account_id}/publish")
async def api_facebook_publish(account_id: str, request: Request):
    try:
        payload = await request.json(); video = Path(str(payload.get("video_path") or "")).resolve(); root = paths.PROJECTS_DIR.resolve()
        if root not in video.parents or not video.is_file() or video.suffix.lower() not in {".mp4", ".mov"}:
            return {"ok": False, "erreur": "Choisis une vidéo MP4/MOV de tes projets StudioIA."}
        from modules.facebook.facebook_platform import publish_video
        result = await asyncio.to_thread(publish_video, account_id, video, str(payload.get("title") or video.stem), str(payload.get("description") or ""))
        return {"ok": True, "result": result}
    except Exception as exc: return {"ok": False, "erreur": str(exc)}


@app.post("/api/tiktok/accounts")
async def api_tiktok_accounts_create(request: Request):
    from modules.tiktok.tiktok_platform import create_account
    name = str((await request.json()).get("name") or "").strip()
    if not name: return {"ok": False, "erreur": "Nom du compte TikTok requis."}
    return {"ok": True, "account": create_account(name)}


@app.get("/api/tiktok/oauth/start/{account_id}")
async def api_tiktok_oauth_start(account_id: str):
    """Redirection OAuth initiée uniquement après clic explicite de l'utilisateur."""
    from fastapi.responses import RedirectResponse
    from modules.tiktok.tiktok_platform import authorization_url
    try: return RedirectResponse(authorization_url(account_id))
    except Exception as exc: return JSONResponse({"ok": False, "erreur": str(exc)}, status_code=400)


@app.get("/api/tiktok/oauth/callback")
async def api_tiktok_oauth_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    from fastapi.responses import HTMLResponse
    if error: return HTMLResponse(f"<h2>Connexion TikTok refusée</h2><p>{error_description or error}</p>", status_code=400)
    from modules.tiktok.tiktok_platform import _load, complete_authorization, ROOT
    account_id = ""
    for candidate in _load().get("accounts", {}):
        pending = ROOT / "pending" / f"{candidate}.json"
        try:
            if json.loads(pending.read_text(encoding="utf-8")).get("state") == state: account_id = candidate; break
        except Exception: continue
    try:
        complete_authorization(account_id, code, state)
        return HTMLResponse("<h2>TikTok connecté.</h2><p>Tu peux fermer cette page et revenir dans Zach Prod.</p>")
    except Exception as exc: return HTMLResponse(f"<h2>Connexion TikTok impossible</h2><p>{exc}</p>", status_code=400)


@app.get("/api/tiktok/accounts/{account_id}/overview")
async def api_tiktok_account_overview(account_id: str):
    """Profil, droits et limites actuelles retournés par TikTok."""
    try:
        from modules.tiktok.tiktok_platform import overview
        return {"ok": True, "overview": await asyncio.to_thread(overview, account_id)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/tiktok/accounts/{account_id}/videos")
async def api_tiktok_account_videos(account_id: str, cursor: int = 0):
    try:
        from modules.tiktok.tiktok_platform import list_videos
        return {"ok": True, "result": await asyncio.to_thread(list_videos, account_id, cursor)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/tiktok/accounts/{account_id}/refresh")
async def api_tiktok_account_refresh(account_id: str):
    try:
        from modules.tiktok.tiktok_platform import refresh_access_token
        await asyncio.to_thread(refresh_access_token, account_id)
        return {"ok": True, "message": "Jeton TikTok renouvelé."}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/tiktok/accounts/{account_id}/disconnect")
async def api_tiktok_account_disconnect(account_id: str):
    try:
        from modules.tiktok.tiktok_platform import disconnect
        await asyncio.to_thread(disconnect, account_id)
        return {"ok": True, "message": "Compte TikTok déconnecté localement."}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/tiktok/accounts/{account_id}/publish")
async def api_tiktok_account_publish(account_id: str, request: Request):
    """Envoi manuel explicite d'un MP4 déjà généré par StudioIA.

    Les appels automatiques ne passent pas ici : cela évite une publication
    inattendue lorsque l'application TikTok n'est pas encore auditée.
    """
    try:
        payload = await request.json()
        raw_path = Path(str(payload.get("video_path") or "")).resolve()
        projects_root = paths.PROJECTS_DIR.resolve()
        if projects_root not in raw_path.parents:
            return {"ok": False, "erreur": "La vidéo doit provenir du dossier projets de StudioIA."}
        from modules.tiktok.tiktok_platform import publish_video
        result = await asyncio.to_thread(
            publish_video, account_id, raw_path, str(payload.get("title") or raw_path.stem),
            str(payload.get("privacy_level") or "SELF_ONLY"),
            disable_comment=bool(payload.get("disable_comment", False)),
            disable_duet=bool(payload.get("disable_duet", False)),
            disable_stitch=bool(payload.get("disable_stitch", False)),
        )
        return {"ok": True, "result": result}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/tiktok/accounts/{account_id}/publish/{publish_id}")
async def api_tiktok_publication_status(account_id: str, publish_id: str):
    try:
        from modules.tiktok.tiktok_platform import publication_status
        return {"ok": True, "result": await asyncio.to_thread(publication_status, account_id, publish_id)}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/tiktok/videos-locales")
async def api_tiktok_local_videos():
    """Vidéos finales disponibles pour une publication TikTok manuelle."""
    root = paths.PROJECTS_DIR.resolve()
    candidates = []
    for file in root.rglob("*.mp4"):
        try:
            if file.stat().st_size < 1024 * 128:
                continue
            rel = file.relative_to(root).as_posix()
            # Évite de proposer chaque clip de travail lorsque des exports
            # finaux existent ; l'utilisateur peut toujours choisir un export.
            score = 0 if any(part in {"output", "export", "final", "exports"} for part in file.parts) else 1
            candidates.append((score, -file.stat().st_mtime, file, rel))
        except OSError:
            continue
    candidates.sort(key=lambda item: (item[0], item[1]))
    return {"ok": True, "videos": [
        {"path": str(file), "rel": rel, "name": file.stem, "size": file.stat().st_size}
        for _, _, file, rel in candidates[:120]
    ]}


@app.post("/api/tiktok/import-local-video")
async def api_tiktok_import_local_video(video: UploadFile = File(...)):
    """Copie explicitement un MP4/MOV choisi par l'utilisateur dans projets.

    Le navigateur ne transmet jamais un chemin local fiable au serveur. Cette
    route reçoit donc le fichier choisi, le place dans un dossier de staging
    local et permet ensuite au flux de publication TikTok de le sélectionner.
    """
    original_name = Path(video.filename or "video.mp4").name
    suffix = Path(original_name).suffix.lower()
    if suffix not in {".mp4", ".mov"}:
        return {"ok": False, "erreur": "Choisis un fichier vidéo MP4 ou MOV."}

    destination_dir = paths.PROJECTS_DIR / "_tiktok_imports"
    destination_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(original_name).stem).strip("_") or "video"
    destination = destination_dir / f"{datetime.now():%Y%m%d_%H%M%S}_{safe_stem}{suffix}"
    maximum_bytes = 3 * 1024 * 1024 * 1024  # protection contre un import involontaire énorme
    written = 0
    try:
        with destination.open("wb") as output:
            while chunk := await video.read(1024 * 1024):
                written += len(chunk)
                if written > maximum_bytes:
                    raise ValueError("Le fichier dépasse la limite locale de 3 Go.")
                output.write(chunk)
        if written < 128 * 1024:
            raise ValueError("Le fichier vidéo est vide ou trop petit.")
        return {
            "ok": True,
            "video": {
                "path": str(destination.resolve()),
                "rel": destination.relative_to(paths.PROJECTS_DIR).as_posix(),
                "name": destination.stem,
                "size": written,
            },
            "message": "Vidéo locale ajoutée. Tu peux maintenant l'envoyer vers TikTok.",
        }
    except Exception as exc:
        destination.unlink(missing_ok=True)
        return {"ok": False, "erreur": str(exc)}
    finally:
        await video.close()


@app.get("/api/channels")
async def api_channels_list():
    from core.channels import get_channel_manager
    return {"ok": True, "active_channel": get_channel_manager().default(), "channels": get_channel_manager().list()}


@app.post("/api/channels")
async def api_channels_create(request: Request):
    try:
        from core.channels import get_channel_manager
        payload = await request.json()
        if not str(payload.get("name") or "").strip():
            return {"ok": False, "erreur": "Nom de chaîne requis"}
        channel = get_channel_manager().create(payload)
        return {"ok": True, "channel": channel}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.put("/api/channels/{channel_id}")
async def api_channels_update(channel_id: str, request: Request):
    try:
        from core.channels import get_channel_manager
        channel = get_channel_manager().update(channel_id, await request.json())
        return {"ok": True, "channel": channel}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/channels/{channel_id}/default")
async def api_channels_default(channel_id: str):
    """Compatibilité : « défaut » signifie désormais aussi profil actif."""
    return await api_channels_activate(channel_id)


@app.post("/api/channels/{channel_id}/activate")
async def api_channels_activate(channel_id: str):
    """Bascule de contexte complète : profil, compte OAuth, dashboard et upload."""
    try:
        from core.channels import get_channel_manager
        manager = get_channel_manager()
        channel = manager.get(channel_id)
        if not channel:
            return {"ok": False, "erreur": "Profil introuvable."}
        manager.set_default(channel_id)
        account_id = str(channel.get("youtube_account_id") or "default")
        from modules.youtube_analyzer.youtube_accounts import set_active_account
        set_active_account(account_id)

        # Le Dashboard / Audit doit suivre le même compte, jamais l'ancienne
        # chaîne mémorisée dans config.local.json.
        context = {"profile_id": channel_id, "youtube_account_id": account_id}
        try:
            from modules.youtube_analyzer.youtube_library import library
            snapshot = await asyncio.to_thread(library, 1, account_id)
            if snapshot.get("ok"):
                mine = snapshot.get("channel") or {}
                youtube_id = str(mine.get("id") or "")
                if youtube_id:
                    channel = manager.update(channel_id, {"youtube_channel_id": youtube_id})
                    cfg = paths.lire_config()
                    cfg["active_channel_id"] = channel_id
                    cfg["chaine_cible"] = {"channel_id": youtube_id, "nom": mine.get("title") or channel.get("name"), "definie_le": datetime.now().isoformat()}
                    paths.ecrire_config(cfg)
                context["youtube"] = mine
            else:
                context["warning"] = snapshot.get("erreur")
        except Exception as exc:
            context["warning"] = str(exc)
        return {"ok": True, "channel": channel, "context": context}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.delete("/api/channels/{channel_id}")
async def api_channels_delete(channel_id: str):
    """Supprime uniquement le profil local, jamais le compte Google ni ses vidéos."""
    try:
        from core.channels import get_channel_manager
        manager = get_channel_manager()
        channel = manager.get(channel_id)
        if not channel:
            return {"ok": False, "erreur": "Profil introuvable."}
        if not manager.delete(channel_id):
            return {"ok": False, "erreur": "Suppression impossible."}
        return {"ok": True, "message": f"Profil « {channel.get('name')} » supprimé. Le compte YouTube et les fichiers restent intacts."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Studio de prise non destructif : segments, punch-in, undo/redo
# ---------------------------------------------------------------

@app.get("/api/human-touch/editor/sessions")
async def api_recording_editor_sessions(limit: int = 12):
    try:
        from modules.human_touch.recording_editor import list_sessions
        return {"ok": True, "sessions": list_sessions(limit)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/editor/sessions")
async def api_recording_editor_create(request: Request):
    try:
        from modules.human_touch.recording_editor import create_session
        data = await request.json()
        return {
            "ok": True,
            "session": create_session(
                data.get("transcription", ""),
                data.get("project", ""),
            ),
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/editor/sessions/{session_id}")
async def api_recording_editor_get(session_id: str):
    try:
        from modules.human_touch.recording_editor import get_session
        return {"ok": True, "session": get_session(session_id)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/editor/sessions/{session_id}/takes")
async def api_recording_editor_take(
    session_id: str,
    fichier: UploadFile = File(...),
    segment_index: int = Form(...),
    punch_at: str = Form(""),
):
    temporary_path = None
    try:
        import tempfile
        from modules.human_touch.recording_editor import save_take

        original = fichier.filename or "prise.webm"
        extension = Path(original).suffix or ".webm"
        content = await fichier.read()
        if not content:
            return {"ok": False, "erreur": "Enregistrement vide"}
        with tempfile.NamedTemporaryFile(delete=False, suffix=extension) as temporary:
            temporary.write(content)
            temporary_path = temporary.name
        punch_value = None
        if str(punch_at).strip():
            punch_value = float(punch_at)
        session = save_take(
            session_id,
            segment_index,
            temporary_path,
            extension,
            punch_at=punch_value,
        )
        return {"ok": True, "session": session}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}
    finally:
        if temporary_path:
            try:
                Path(temporary_path).unlink(missing_ok=True)
            except Exception:
                pass


@app.post("/api/human-touch/editor/sessions/{session_id}/undo")
async def api_recording_editor_undo(session_id: str, request: Request):
    try:
        from modules.human_touch.recording_editor import change_take
        data = await request.json()
        return {
            "ok": True,
            "session": change_take(session_id, int(data.get("segment_index", 0)), -1),
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/human-touch/editor/sessions/{session_id}/redo")
async def api_recording_editor_redo(session_id: str, request: Request):
    try:
        from modules.human_touch.recording_editor import change_take
        data = await request.json()
        return {
            "ok": True,
            "session": change_take(session_id, int(data.get("segment_index", 0)), 1),
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/human-touch/editor/sessions/{session_id}/segments/{segment_index}/audio")
async def api_recording_editor_audio(session_id: str, segment_index: int):
    try:
        from modules.human_touch.recording_editor import active_audio_path
        audio_path = active_audio_path(session_id, segment_index)
        media_types = {
            ".wav": "audio/wav", ".webm": "audio/webm", ".ogg": "audio/ogg",
            ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4",
            ".opus": "audio/ogg",
        }
        return FileResponse(
            str(audio_path),
            media_type=media_types.get(audio_path.suffix.lower(), "application/octet-stream"),
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    except Exception as e:
        return HTMLResponse(str(e), status_code=404)


@app.post("/api/human-touch/editor/sessions/{session_id}/render")
async def api_recording_editor_render(session_id: str):
    try:
        from modules.human_touch.recording_editor import render_session
        return {"ok": True, "session": render_session(session_id)}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/automation/run")
async def api_automation_run(force_generer: bool = False, force_regenerate: bool = False,
                             directives: str = "", content_type: str = "long_video",
                             nb_shorts: int = 6, visual_mode: str = "hf_images",
                             nb_long_videos: int = 1, long_duration_minutes: float = 10,
                             tts_engine: str = "huggingface",
                             tts_voice_id: str = "",
                             hf_wait_for_network: bool = False,
                             channel_profile_id: str = "", youtube_enabled: bool = True,
                             youtube_account_id: str = "", tiktok_enabled: bool = False,
                             tiktok_account_id: str = "", facebook_enabled: bool = False,
                             facebook_account_id: str = ""):
    """
    API: lance le pipeline automatique dans un thread en arriere-plan.
    Retourne immediatement; la progression se lit via /api/automation/progress.

    directives: consignes facultatives de l'utilisateur (citer, interdire,
                commentateurs...) respectees par le generateur de texte.
    """
    try:
        from modules.automation.progress import get as progress_get
        if progress_get().get("en_cours"):
            return {"succes": False, "erreur": "Un pipeline est deja en cours. Attends la fin ou relance."}

        config = paths.lire_config()
        from core.channels.context import active_channel, channel_content_type, channel_language, publication_targets
        channel = active_channel(channel_profile_id)
        resolved_channel_id = str(channel.get("id") or "")
        # Les profils de chaîne modernes sont prioritaires. Le profil ancien
        # reste un repli pour les installations sans profil de chaîne.
        profil_id = channel_content_type(channel, config.get("profil_actif", "prayer"))
        language = channel_language(channel, "fr")
        from modules.automation.pipeline import automation_tts_voice_id
        selected_tts_engine = "xtts" if str(tts_engine or "").lower() == "xtts" else "huggingface"
        selected_tts_voice = automation_tts_voice_id(
            selected_tts_engine, language, config, requested_voice_id=tts_voice_id
        )
        targets = publication_targets({
            "youtube": {"enabled": youtube_enabled, "account_id": youtube_account_id},
            "tiktok": {"enabled": tiktok_enabled, "account_id": tiktok_account_id},
            "facebook": {"enabled": facebook_enabled, "account_id": facebook_account_id},
        }, channel, default_youtube=True)

        from modules.automation.pipeline import executer_pipeline
        from modules.automation.progress import init as progress_init

        progress_init()  # etat propre avant lancement

        def _tache():
            try:
                if content_type == "short" and force_generer:
                    # Même analyse chaîne que le pipeline long, puis création
                    # d'un lot Shorts. L'upload reste privé par défaut.
                    from modules.automation.pipeline import PipelineAutomation
                    from modules.edition.web_edition import generer_shorts_via_web
                    p = PipelineAutomation(profil_id=profil_id, directives=directives.strip() or None,
                                           channel_profile_id=resolved_channel_id,
                                           publish_targets=targets,
                                           tts_engine=selected_tts_engine,
                                           tts_voice_id=selected_tts_voice,
                                           hf_wait_for_network=hf_wait_for_network)
                    p.phase_analyse(); p.phase_decision()
                    s = p.resultat.get("suggestion", {}) or {}
                    sujet = s.get("titre") or "Prière et encouragement"
                    selected_visual_mode = visual_mode if visual_mode in {"hf_images", "local_images", "images", "videos", "mix"} else "hf_images"
                    generer_shorts_via_web(
                        sujet=sujet, type_contenu=s.get("type", "priere"),
                        langue=language, nb_shorts=max(1, min(int(nb_shorts or 6), 50)),
                        voix_choix=selected_tts_voice,
                        mode_visuel=selected_visual_mode,
                        auto_upload=bool(targets["youtube"].get("enabled")), videos_par_jour=2,
                        heures_publication=["08:00", "18:00"],
                        skip_script_review=True,
                        channel_profile_id=resolved_channel_id,
                        publish_targets=targets,
                        hf_wait_for_network=hf_wait_for_network,
                    )
                else:
                    # Les longues sont lancées séquentiellement : une seule
                    # génération lourde utilise CPU/RAM à la fois. Chaque
                    # projet garde sa durée cible et ses destinations.
                    count = 1 if not force_generer else max(1, min(int(nb_long_videos or 1), 10))
                    target_duration = max(3.0, min(float(long_duration_minutes or 10), 180.0))
                    for index in range(count):
                        if count > 1:
                            from modules.automation.progress import etape as progress_etape
                            progress_etape(
                                "lot_long", f"Vidéo longue {index + 1}/{count} — préparation",
                                0, detail=f"Durée finale visée : {target_duration:g} min (contrôle exact au rendu)",
                            )
                        executer_pipeline(
                            profil_id=profil_id, force_generer=force_generer,
                            directives=directives.strip() or None,
                            automation_sans_touch=True,
                            skip_script_review=True,
                            mode_visuel=(visual_mode if visual_mode in {"hf_images", "local_images", "images", "videos", "mix"} else "hf_images"),
                            channel_profile_id=resolved_channel_id,
                            publish_targets=targets,
                            target_duration_minutes=target_duration,
                            duration_mode="exact",
                            tts_engine=selected_tts_engine,
                            tts_voice_id=selected_tts_voice,
                            hf_wait_for_network=hf_wait_for_network,
                        )
            except BaseException as e:  # SystemExit inclus — sinon thread meurt sans progress_fin (job fige)
                import traceback
                traceback.print_exc()
                from modules.automation.progress import fin as progress_fin
                progress_fin(erreur=str(e))

        threading.Thread(target=_tache, daemon=True).start()
        return {"succes": True, "demarre": True, "message": "Pipeline lance en arriere-plan — voir la barre de progression."}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.get("/api/automation/progress")
async def api_automation_progress():
    """API: etat de progression du pipeline en cours (polling par l'interface)"""
    try:
        from modules.automation.progress import get as progress_get
        return progress_get()
    except Exception as e:
        return {"en_cours": False, "erreur": str(e)}


@app.get("/api/campaigns")
async def api_campaigns_list():
    """Campagnes persistantes : aucune dépendance au profil global actif."""
    try:
        from modules.automation.campaign_manager import get_campaign_manager
        return {"ok": True, "campaigns": get_campaign_manager().list()}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc), "campaigns": []}


@app.post("/api/campaigns")
async def api_campaigns_create(request: Request):
    try:
        from modules.automation.campaign_manager import get_campaign_manager
        campaign = get_campaign_manager().create(await request.json())
        return {"ok": True, "campaign": campaign}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/campaigns/{campaign_id}/start")
async def api_campaigns_start(campaign_id: str):
    try:
        from modules.automation.campaign_manager import get_campaign_manager
        campaign = get_campaign_manager().start(campaign_id)
        return {"ok": True, "campaign": campaign, "message": "Campagne lancée : les vidéos seront générées une par une."}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.get("/api/health")
async def api_health():
    """Sonde locale minimale utilisée par le lanceur surveillé.

    Aucun accès disque, OAuth ou état de pipeline : elle doit rester rapide
    même lorsqu'une génération est lourde. Si elle ne répond plus, le parent
    ``server_watchdog.py`` redémarre seulement le serveur web.
    """
    return {"ok": True, "service": "studio-ia-web"}


@app.post("/api/automation/stop")
async def api_automation_stop(request: Request):
    """
    API: Arrête un job en cours via CancellationToken.

    Body:
        job_id (str): ID du job à arrêter
        reason (str, optional): "user_requested", "timeout", "error", "orphan_recovery", "system_shutdown"

    Returns:
        {"ok": True, "message": "Annulation demandée"} ou {"ok": False, "erreur": "..."}
    """
    try:
        from modules.automation.cancellation import (
            get_cancellation_token, cancel_job, cancel_ffmpeg_processes,
            CancellationReason, get_active_ffmpeg_count
        )
        from modules.automation.progress import get as progress_get

        data = await request.json()
        # Le premier rendu de l'interface peut précéder la réception de
        # job_id. La progression serveur est alors la source de vérité.
        prog = progress_get()
        # Ne jamais annuler un ancien identifiant mémorisé par le navigateur :
        # tant qu'une génération est active, son identifiant serveur prévaut.
        active_job_id = str(prog.get("job_id") or "").strip()
        job_id = active_job_id or str(data.get("job_id") or "").strip()
        if not job_id:
            if prog.get("en_cours"):
                return {"ok": False, "erreur": "Initialisation du job en cours : réessaie dans une seconde."}
            return {"ok": False, "erreur": "Aucune génération active à arrêter."}

        # Récupérer la raison
        reason_str = data.get("reason", "user_requested").upper()
        try:
            reason = CancellationReason[reason_str]
        except KeyError:
            reason = CancellationReason.USER_REQUESTED

        # Annuler le job via CancellationToken
        cancelled = cancel_job(job_id, reason)

        # Terminer les processus FFmpeg associés
        ffmpeg_count = cancel_ffmpeg_processes(job_id)

        # Synchroniser avec le progress global
        prog = progress_get()
        if prog.get("job_id") == job_id:
            # Le progress sera mis à jour par le thread de travail qui détectera l'annulation
            pass

        if cancelled:
            return {
                "ok": True,
                "message": "Annulation demandée",
                "ffmpeg_terminated": ffmpeg_count
            }
        else:
            # Vérifier si le job existe dans le registre
            token = get_cancellation_token(job_id, create=False)
            if token:
                return {"ok": True, "message": "Job déjà en cours d'annulation", "ffmpeg_terminated": ffmpeg_count}
            return {"ok": False, "erreur": "Job non trouvé ou déjà terminé"}

    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/automation/active-jobs")
async def api_automation_active_jobs():
    """
    API: Liste tous les jobs actifs avec leurs tokens de cancellation.
    """
    try:
        from modules.automation.cancellation import get_all_active_jobs
        jobs = get_all_active_jobs()
        return {"ok": True, "jobs": jobs}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ===================== Programmation hebdomadaire YouTube =====================
def _programmation_process_actif():
    """True si un processus programmation.py tourne (scan psutil)."""
    try:
        import psutil
        for p in psutil.process_iter(["name", "cmdline"]):
            try:
                if p.info.get("name") != "python.exe":
                    continue
                cmd = " ".join(p.info.get("cmdline") or [])
                if "programmation.py" in cmd:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        return False
    return False


def _programmation_log_tail(n=15):
    try:
        from modules.automation.programmation import LOG_FILE
        if not LOG_FILE.exists():
            return []
        lignes = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        # Dedoublonnage : quand lance par la route, log() ecrit la ligne ET la
        # print vers stdout (redirige vers le meme fichier) -> chaque ligne x2.
        propres = []
        for ligne in lignes:
            if not propres or propres[-1] != ligne:
                propres.append(ligne)
        return propres[-n:]
    except Exception:
        return []


@app.get("/api/programmation/status")
async def api_programmation_status():
    """Etat de la programmation (config effective + fichier d'etat + process)."""
    try:
        from modules.automation.programmation import lire_programmation, charger_etat
        cfg = lire_programmation()
        etat = charger_etat()
        process = _programmation_process_actif()
        faits = 0
        erreurs = 0
        slots = []
        if etat and etat.get("plan"):
            plan = etat["plan"]
            faits = sum(1 for s in plan if s.get("statut") == "fait")
            erreurs = sum(1 for s in plan if s.get("statut") == "erreur")
            slots = [{
                "type": s.get("type"), "date": s.get("date"), "heure": s.get("heure"),
                "statut": s.get("statut"), "titre": s.get("titre", ""),
                "video_id": s.get("video_id"), "erreur": s.get("erreur", ""),
            } for s in plan]
        return {
            "ok": True,
            "config": cfg,
            "actif": bool(etat and etat.get("actif")) or process,
            "process_running": process,
            "demarre_le": (etat or {}).get("demarre_le"),
            "index": (etat or {}).get("index", 0),
            "total": len(slots),
            "faits": faits,
            "erreurs": erreurs,
            "plan": slots,
            "log": _programmation_log_tail(),
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/programmation/start")
async def api_programmation_start(request: Request):
    """Sauvegarde la config programmation puis lance le processus detache
    (CREATE_NO_WINDOW, stdout -> logs/programmation.log) : il survit a la
    fermeture du backend, pattern du driver _relance_video_longue.py."""
    import subprocess
    try:
        data = await request.json()
    except Exception:
        data = {}
    try:
        from modules.automation.programmation import DEFAUTS
        block = dict(DEFAUTS)
        if isinstance(data.get("programmation"), dict):
            block.update(data["programmation"])
        else:
            block.update({k: v for k, v in data.items() if k in DEFAUTS})
        block["actif"] = True

        cfg = paths.lire_config()
        cfg["programmation"] = block
        paths.ecrire_config(cfg)
    except Exception as e:
        return {"ok": False, "erreur": f"config: {e}"}

    # Fichier d'etat propre (planning reconstruit selon la nouvelle config)
    try:
        from modules.automation.programmation import (
            construire_planning, sauvegarder_etat, STATE_FILE)
        if STATE_FILE.exists():
            STATE_FILE.unlink()
        etat = {"actif": True, "demarre_le": datetime.now().isoformat(),
                "plan": construire_planning(block), "index": 0}
        sauvegarder_etat(etat)
    except Exception as e:
        return {"ok": False, "erreur": f"etat: {e}"}

    script = str(Path(__file__).parent.parent / "modules" / "automation" / "programmation.py")
    python = sys.executable
    try:
        from modules.automation.programmation import LOG_FILE
        fh = open(str(LOG_FILE), "a", encoding="utf-8")
        fh.write(f"[PROGRAMMATION] lancement manuel {datetime.now().isoformat()}\n")
        fh.flush()
        subprocess.Popen([python, script], cwd=str(Path(__file__).parent.parent),
                         stdout=fh, stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as e:
        return {"ok": False, "erreur": f"lancement: {e}"}
    return {"ok": True, "message": "Programmation lancee en arriere-plan."}


@app.post("/api/programmation/stop")
async def api_programmation_stop():
    """Demande l'arret propre de la boucle (fichier flag lu par le process)."""
    try:
        from modules.automation.programmation import STOP_FLAG
        STOP_FLAG.parent.mkdir(parents=True, exist_ok=True)
        STOP_FLAG.write_text("stop", encoding="utf-8")
        return {"ok": True, "message": "Arret demande — la boucle s'arrete apres le slot en cours."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ─── MODULE 5: PLANIFICATEUR NOCTURNE ─────────────────────────────────────────

# Instance globale du scheduler (démarrée au lancement du backend)
_NOCTURNAL_SCHEDULER = None
_SCHEDULER_LOCK = threading.Lock()


def get_scheduler_instance():
    """Retourne l'instance NocturnalScheduler singleton (créée si absente)."""
    global _NOCTURNAL_SCHEDULER
    if _NOCTURNAL_SCHEDULER is None:
        try:
            from modules.automation.scheduler import NocturnalScheduler
            _NOCTURNAL_SCHEDULER = NocturnalScheduler()
        except Exception as e:
            print(f"[web.main] Scheduler indisponible: {e}")
            return None
    return _NOCTURNAL_SCHEDULER


@app.get("/api/scheduler/status")
async def api_scheduler_status():
    """Etat complet du scheduler nocturne (running, queue, job courant, fenêtre)."""
    try:
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible", "state": "unavailable"}
        status = scheduler.get_status()
        return {"ok": True, **status}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/scheduler/start")
async def api_scheduler_start():
    """Démarre le scheduler nocturne en arrière-plan."""
    try:
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible"}
        scheduler.start()
        return {"ok": True, "message": "Planificateur nocturne démarré."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/scheduler/stop")
async def api_scheduler_stop():
    """Arrête le scheduler nocturne proprement."""
    try:
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible"}
        scheduler.stop()
        return {"ok": True, "message": "Planificateur nocturne arrêté."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/scheduler/queue")
async def api_scheduler_queue():
    """Liste la queue de jobs (avec détails)."""
    try:
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible", "jobs": []}
        queue = scheduler.get_queue()
        return {"ok": True, "jobs": queue}
    except Exception as e:
        return {"ok": False, "erreur": str(e), "jobs": []}


@app.post("/api/scheduler/queue")
async def api_scheduler_queue_add(request: Request):
    """Ajoute un job à la queue du scheduler."""
    try:
        from modules.automation.scheduler import ScheduledJob
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible"}

        data = await request.json()
        job = ScheduledJob(
            id="",
            type=data.get("type", "short"),
            priority=int(data.get("priority", 2)),
            payload=data.get("payload", {}),
            schedule=data.get("schedule", {"type": "nightly"}),
            window_start=data.get("window_start", "22:00"),
            window_end=data.get("window_end", "06:00"),
            max_retries=int(data.get("max_retries", 3)),
        )
        job_id = scheduler.add_job(job)
        return {"ok": True, "job_id": job_id, "message": "Job ajouté à la queue."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.delete("/api/scheduler/queue/{job_id}")
async def api_scheduler_queue_remove(job_id: str):
    """Annule un job en queue (non-running)."""
    try:
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible"}
        removed = scheduler.remove_job(job_id)
        if removed:
            return {"ok": True, "message": f"Job {job_id} annulé."}
        return {"ok": False, "erreur": f"Job {job_id} introuvable ou en cours."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/scheduler/force-run/{job_id}")
async def api_scheduler_force_run(job_id: str):
    """Force l'exécution immédiate d'un job (bypass fenêtre nocturne)."""
    try:
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible"}
        forced = scheduler.force_run(job_id)
        if forced:
            return {"ok": True, "message": f"Job {job_id} priorisé pour exécution immédiate."}
        return {"ok": False, "erreur": f"Job {job_id} introuvable ou déjà en cours."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/scheduler/repair/scan")
async def api_scheduler_repair_scan():
    """Déclenche un scan manuel auto-réparation."""
    try:
        from modules.automation.auto_repair import scanner_et_reparer
        from modules.automation.scheduler import NocturnalScheduler
        scheduler = get_scheduler_instance()
        if scheduler is None:
            return {"ok": False, "erreur": "Scheduler indisponible"}
        job_ids = scanner_et_reparer(scheduler)
        return {"ok": True, "jobs_created": job_ids,
                "message": f"{len(job_ids)} job(s) de réparation planifié(s)."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/scheduler/repair/history")
async def api_scheduler_repair_history():
    """Historique des tentatives de réparation auto."""
    try:
        from modules.automation.auto_repair import historique_repairs
        history = historique_repairs(limit=50)
        return {"ok": True, "history": history}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/scheduler/config")
async def api_scheduler_config_get():
    """Récupère la config scheduler (depuis UnifiedConfig)."""
    try:
        from modules.config.unified_config import get_config
        cfg = get_config()
        p = cfg.pipeline
        return {
            "ok": True,
            "config": {
                "nocturnal_enabled": p.nocturnal_enabled,
                "night_window_start": p.night_window_start,
                "night_window_end": p.night_window_end,
                "max_concurrent_jobs": p.max_concurrent_jobs,
                "auto_repair_enabled": p.auto_repair_enabled,
                "auto_repair_interval_minutes": p.auto_repair_interval_minutes,
                "max_repair_retries": p.max_repair_retries,
                "scheduler_priority_boost_hours": p.scheduler_priority_boost_hours,
            }
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.put("/api/scheduler/config")
async def api_scheduler_config_put(request: Request):
    """Met à jour la config scheduler (sauvegarde dans UnifiedConfig)."""
    try:
        from modules.config.unified_config import get_config, save_config
        import re
        data = await request.json()
        cfg = get_config()
        p = cfg.pipeline
        # Validation du format d'heure HH:MM pour night_window_start/end
        time_pattern = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
        for key in ["night_window_start", "night_window_end"]:
            if key in data:
                if not time_pattern.match(str(data[key])):
                    return {"ok": False, "erreur": f"Format d'heure invalide pour {key}: utilisez HH:MM (00:00-23:59)", "status_code": 422}
        # Mise à jour des champs autorisés
        for key in ["nocturnal_enabled", "night_window_start", "night_window_end",
                    "max_concurrent_jobs", "auto_repair_enabled",
                    "auto_repair_interval_minutes", "max_repair_retries",
                    "scheduler_priority_boost_hours"]:
            if key in data:
                setattr(p, key, data[key])
        save_config(cfg)
        return {"ok": True, "message": "Configuration scheduler mise à jour."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/config/script-review")
async def api_script_review_config_get():
    """Récupère l'état de script_review_enabled."""
    try:
        from modules.config.unified_config import get_config
        cfg = get_config()
        return {
            "ok": True,
            "script_review_enabled": cfg.pipeline.script_review_enabled
        }
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.put("/api/config/script-review")
async def api_script_review_config_put(request: Request):
    """Active/désactive script_review_enabled."""
    try:
        from modules.config.unified_config import get_config, save_config
        data = await request.json()
        cfg = get_config()
        if "script_review_enabled" in data:
            cfg.pipeline.script_review_enabled = bool(data["script_review_enabled"])
            save_config(cfg)
            return {"ok": True, "message": f"Script review {'activé' if cfg.pipeline.script_review_enabled else 'désactivé'}."}
        return {"ok": False, "erreur": "Champ script_review_enabled manquant"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


def _chemin_projet(projet: str):
    """Résout un projet sous la racine standard ou l'export configuré.

    Un projet web peut être créé dans une destination personnalisée ; la
    reprise ne doit donc jamais se limiter au dossier historique StudioIA.
    """
    if not projet or Path(projet).name != projet:
        return None
    config = paths.lire_config()
    pipeline_cfg = config.get("pipeline") or (config.get("unified", {}) or {}).get("pipeline", {}) or {}
    configured = str(pipeline_cfg.get("export_destination_default", "")).strip()
    roots = [paths.PROJECTS_DIR]
    if configured:
        roots.append(Path(configured).expanduser())
    candidates = []
    for root in roots:
        try:
            root = root.resolve()
            project_dir = (root / projet).resolve()
            if str(project_dir).startswith(str(root)) and project_dir.is_dir():
                candidates.append(project_dir)
        except OSError:
            continue
    # Des dossiers fantômes hérités peuvent ne contenir que .job_state.json.
    # Pour une vidéo longue, project.json est la source de vérité.
    return next((candidate for candidate in candidates if (candidate / "project.json").is_file()),
                candidates[0] if candidates else None)


@app.get("/api/projets/nettoyer")
async def api_projets_nettoyer(seuil: int = 7):
    """Apercu (dry-run) : liste les projets incomplets candidats a la suppression."""
    try:
        from modules.projets.cleanup import nettoyer_projets_incomplets
    except Exception as e:
        return {"succes": False, "erreur": f"module cleanup indisponible : {e}"}
    return nettoyer_projets_incomplets(paths.PROJECTS_DIR, seuil_jours=seuil, supprimer=False)


@app.post("/api/projets/nettoyer")
async def api_projets_nettoyer_post(request: Request, seuil: int = 7):
    """Supprime reellement les projets incomplets — requiert une confirmation
    explicite dans le corps JSON : {"confirmer": true}."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not body.get("confirmer"):
        return {"succes": False,
                "erreur": "Confirmation requise : envoyez un POST avec {\"confirmer\": true}"}
    try:
        from modules.projets.cleanup import nettoyer_projets_incomplets
    except Exception as e:
        return {"succes": False, "erreur": f"module cleanup indisponible : {e}"}
    return nettoyer_projets_incomplets(paths.PROJECTS_DIR, seuil_jours=seuil, supprimer=True)


@app.get("/api/projets/analyser")
async def api_projets_analyser(seuil: int = 7):
    """Analyse (dry-run, rapide) : liste tous les projets avec type, etapes
    manquantes et verdict (a completer / a supprimer / deja termine)."""
    try:
        from modules.projets.completer import analyser_tous_projets
    except Exception as e:
        return {"succes": False, "erreur": f"module completer indisponible : {e}"}
    return analyser_tous_projets(seuil_jours=seuil)


@app.get("/api/projets/ouvrir")
async def api_projets_ouvrir(nom: str = "", cible: str = "dossier"):
    """Ouvre dans l'Explorateur un projet analysé (dossier ou fichier JSON).

    Le nom est résolu exclusivement sous PROJECTS_DIR afin d'empêcher toute
    ouverture d'un chemin arbitraire depuis l'interface web.
    """
    try:
        nom = (nom or "").strip()
        if not nom or Path(nom).name != nom:
            return {"succes": False, "erreur": "Nom de projet invalide"}
        root = Path(paths.PROJECTS_DIR).resolve()
        projet = (root / nom).resolve()
        if os.path.commonpath([str(root), str(projet)]) != str(root) or not projet.is_dir():
            return {"succes": False, "erreur": "Projet introuvable"}
        cible = (cible or "dossier").lower()
        if cible == "fichier":
            candidats = [projet / "export" / "video", projet / "export" / "shorts", projet / "project.json"]
            chemin = next((p for p in candidats if p.exists()), projet)
        else:
            chemin = projet
        if chemin.is_dir():
            subprocess.Popen(["explorer.exe", str(chemin)])
        else:
            subprocess.Popen(["explorer.exe", "/select,", str(chemin)])
        return {"succes": True, "chemin": str(chemin)}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/projets/completer")
async def api_projets_completer(request: Request):
    """
    Complete les projets recuperables (script/audio/images/video/vignette
    manquants), puis supprime (option) ceux qui restent incomplets ET anciens.

    Corps JSON : {"confirmer": true, "seuil": 7, "supprimer_echecs": false}
    Lance dans un thread en arriere-plan; progression via /api/automation/progress.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not body.get("confirmer"):
        return {"succes": False,
                "erreur": "Confirmation requise : envoyez un POST avec {\"confirmer\": true}"}
    seuil = int(body.get("seuil", 7) or 7)
    supprimer_echecs = bool(body.get("supprimer_echecs", False))

    try:
        from modules.automation.progress import get as progress_get
        if progress_get().get("en_cours"):
            return {"succes": False,
                    "erreur": "Une generation est deja en cours. Attends la fin ou relance."}

        from modules.projets.completer import completer_tous_projets
        from modules.automation.progress import init as progress_init

        progress_init()  # etat propre avant lancement

        def _tache():
            try:
                completer_tous_projets(seuil_jours=seuil,
                                       supprimer_echecs=supprimer_echecs)
            except BaseException as e:  # SystemExit inclus — sinon thread meurt sans progress_fin (job fige)
                import traceback
                traceback.print_exc()
                from modules.automation.progress import fin as progress_fin
                progress_fin(erreur=str(e))

        threading.Thread(target=_tache, daemon=True).start()
        return {"succes": True, "demarre": True,
                "message": "Completion lancee en arriere-plan — voir la barre de progression."}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/projets/completer/un")
async def api_projets_completer_un(request: Request):
    """Complete UN SEUL projet (choisi par l'utilisateur) en arriere-plan.

    Corps JSON : {"nom": "dossier_projet", "confirmer": true}
    Progression via /api/automation/progress (un seul traitement a la fois).
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    nom = (body.get("nom") or "").strip()
    if not body.get("confirmer"):
        return {"succes": False,
                "erreur": "Confirmation requise : envoyez un POST avec {\"confirmer\": true}"}
    if not nom:
        return {"succes": False, "erreur": "Parametre 'nom' requis"}

    try:
        from modules.automation.progress import get as progress_get
        if progress_get().get("en_cours"):
            return {"succes": False,
                    "erreur": "Une generation est deja en cours. Attends la fin ou relance."}

        from core import paths
        dossier = (paths.PROJECTS_DIR / nom).resolve()
        if not str(dossier).startswith(str(paths.PROJECTS_DIR.resolve())) or not dossier.is_dir():
            return {"succes": False, "erreur": f"projet introuvable : {nom}"}

        from modules.projets.completer import completer_projet, _lire_config
        from modules.automation.progress import init as progress_init
        from modules.automation.progress import terminer_etape as progress_terminer
        from modules.automation.progress import fin as progress_fin

        config = _lire_config()
        progress_init()  # etat propre avant lancement

        def _tache():
            try:
                res = completer_projet(dossier, config)
                etat = "OK" if res.get("fait") else "ECHEC"
                progress_terminer("completer", "termine", f"Projet {nom} : {etat}")
                progress_fin(resultat=res)
            except BaseException as e:  # SystemExit inclus — sinon thread meurt sans progress_fin (job fige)
                import traceback
                traceback.print_exc()
                progress_fin(erreur=str(e))

        threading.Thread(target=_tache, daemon=True).start()
        return {"succes": True, "demarre": True, "projet": nom,
                "message": f"Completion de « {nom} » lancee en arriere-plan."}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/projets/supprimer")
async def api_projets_supprimer(request: Request):
    """Supprime UN SEUL projet, choisi explicitement (garde-fous cleanup.py).

    Corps JSON : {"nom": "dossier_projet", "confirmer": true}
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    nom = (body.get("nom") or "").strip()
    if not body.get("confirmer"):
        return {"succes": False,
                "erreur": "Confirmation requise : envoyez un POST avec {\"confirmer\": true}"}
    if not nom:
        return {"succes": False, "erreur": "Parametre 'nom' requis"}
    try:
        from modules.projets.completer import supprimer_projet
        return supprimer_projet(nom)
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.get("/api/automation/video")
async def api_automation_video(projet: str = ""):
    """Sert la video generee d'un projet (lecture / telechargement)."""
    if not projet:
        return {"succes": False, "erreur": "Parametre projet manquant"}
    from fastapi.responses import FileResponse
    projet_dir = _chemin_projet(projet)
    if not projet_dir:
        return {"succes": False, "erreur": "Projet invalide"}

    chemin = None
    pj = projet_dir / "project.json"
    if pj.exists():
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
            ff = data.get("fichier_final") or ""
            if ff:
                p = (projet_dir / ff).resolve()
                if str(p).startswith(str(projet_dir)) and p.exists():
                    chemin = p
        except Exception:
            pass
    if not chemin:
        vids = sorted((projet_dir / "export" / "video").glob("*.mp4")) if (projet_dir / "export" / "video").exists() else []
        if vids:
            chemin = vids[-1]
    if not chemin or not chemin.exists():
        return {"succes": False, "erreur": "Aucune video generee pour ce projet"}
    return FileResponse(str(chemin), media_type="video/mp4", filename=chemin.name)


@app.get("/api/automation/thumbnail")
async def api_automation_thumbnail(projet: str = ""):
    """Sert la vignette generee d'un projet."""
    if not projet:
        return {"succes": False, "erreur": "Parametre projet manquant"}
    from fastapi.responses import FileResponse
    projet_dir = _chemin_projet(projet)
    if not projet_dir:
        return {"succes": False, "erreur": "Projet invalide"}
    thumbs = sorted((projet_dir / "thumbnail").glob("*.png")) if (projet_dir / "thumbnail").exists() else []
    if not thumbs:
        return {"succes": False, "erreur": "Aucune vignette pour ce projet"}
    return FileResponse(str(thumbs[-1]), media_type="image/png", filename=thumbs[-1].name)


# ===================== Module 4: Script Review Checkpoint =====================

@app.get("/api/automation/script-review/{project_id}")
async def api_automation_script_review_get(project_id: str):
    """
    API: récupère les chapitres pour la revue utilisateur.
    Retourne la structure exportée par script_review.exporter_chapitres_pour_revue
    """
    try:
        from modules.brain.script_review import get_script_review_data
        from core import paths

        project_dir = paths.PROJECTS_DIR / project_id
        if not project_dir.exists():
            return {"succes": False, "erreur": "Projet introuvable"}

        data = get_script_review_data(str(project_dir))
        if not data:
            # Si pas encore exporté, l'exporter maintenant
            from modules.brain.script_review import exporter_chapitres_pour_revue
            data = exporter_chapitres_pour_revue(str(project_dir))

        return {"succes": True, "data": data}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/automation/script-review/{project_id}")
async def api_automation_script_review_post(project_id: str, request: Request):
    """
    API: soumet les chapitres modifiés et/ou valide la revue.
    Corps JSON:
    {
        "chapitres": [{"numero": 1, "titre": "...", "texte": "..."}],
        "action": "revalider" | "approuver"
    }
    """
    try:
        from modules.brain.script_review import revalider_chapitres, detecter_modifications, get_script_review_data
        from core import paths

        body = await request.json()
        chapitres_modifies = body.get("chapitres", [])
        action = body.get("action", "revalider")  # "revalider" ou "approuver"

        project_dir = paths.PROJECTS_DIR / project_id
        if not project_dir.exists():
            return {"succes": False, "erreur": "Projet introuvable"}

        if action == "revalider" and chapitres_modifies:
            # Re-valider les chapitres modifiés via filter_text
            result = revalider_chapitres(str(project_dir), chapitres_modifies)
            return {"succes": result["ok"], "data": result}

        elif action == "approuver":
            # Récupérer l'export original pour comparer
            data_original = get_script_review_data(str(project_dir))
            if not data_original:
                return {"succes": False, "erreur": "Aucune donnée de revue trouvée"}

            # Détecter les modifications
            diff = detecter_modifications(data_original.get("chapitres", []), chapitres_modifies)

            # Si des chapitres ont été modifiés, les re-valider
            if diff["nb_chapitres_modifies"] > 0 and chapitres_modifies:
                result = revalider_chapitres(str(project_dir), chapitres_modifies)
                if not result["ok"]:
                    return {"succes": False, "erreur": "Échec révalidation", "data": result}

            # Marquer le job comme SCRIPT_APPROUVE et reprendre le pipeline
            from modules.automation.job_state import JobStateMachine, JobState
            job = JobStateMachine(project_id, "long_video")
            job.script_approuve("Script approuvé par l'utilisateur — reprise pipeline")

            # Lancer phase_video en arrière-plan
            import threading
            def _reprendre_pipeline():
                try:
                    from modules.automation.pipeline import PipelineAutomation
                    pipeline = PipelineAutomation(profil_id="prayer")
                    pipeline.phase_video(project_id)
                    from modules.automation.progress import fin as progress_fin
                    progress_fin(resultat=pipeline.resultat)
                except Exception as e:
                    from modules.automation.progress import fin as progress_fin
                    progress_fin(erreur=str(e))

            threading.Thread(target=_reprendre_pipeline, daemon=True).start()

            return {
                "succes": True,
                "message": "Script approuvé — pipeline relancé (phase vidéo)",
                "modifications": diff
            }

        return {"succes": False, "erreur": "Action inconnue"}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/automation/resume/{project_id}")
async def api_automation_resume(project_id: str):
    """
    API: reprend un job depuis n'importe quel état récupérable.
    """
    try:
        from modules.automation.job_state import reprendre_job, JobState
        from modules.automation.progress import get as progress_get, init as progress_init, etape as progress_etape
        from core import paths

        # Le suivi de progression est global : autoriser deux reprises en
        # parallèle écraserait l'état affiché et rendrait un processus TTS
        # orphelin. Le second lancement doit être refusé explicitement.
        active = progress_get()
        if active.get("en_cours"):
            actif_id = active.get("project_id") or "un autre projet"
            return {
                "succes": False,
                "erreur": f"Une génération est déjà en cours ({actif_id}). Attendez sa fin ou utilisez ARRÊTER avant une nouvelle reprise."
            }

        project_dir = _chemin_projet(project_id)
        if not project_dir:
            return {"succes": False, "erreur": "Projet introuvable"}
        try:
            project_metadata = json.loads((project_dir / "project.json").read_text(encoding="utf-8-sig"))
        except Exception:
            project_metadata = {}
        resume_content_profile = str(
            project_metadata.get("content_profile") or
            (project_metadata.get("meta") or {}).get("profil") or "general"
        )
        resume_channel_profile_id = str(project_metadata.get("channel_profile_id") or "")

        # La reprise commence toujours par les preuves disque, jamais par le
        # pourcentage historique. Chaque contrôle est affiché : une longue
        # vérification ne doit jamais ressembler à un blocage.
        progress_init(project_id=project_id, project_type="long_video")
        progress_etape("reprise", "Vérification de reprise : préparation...", 1,
                       detail="Lecture sécurisée de project.json")

        def _audit_progress(item):
            stage = item.get("stage", "reprise")
            current = item.get("current", "")
            index, total = item.get("index", 0), item.get("total", 0)
            label = {"script": "script/chapitres", "audio": "audio", "video": "vidéo finale"}.get(stage, stage)
            progress_etape("reprise", f"Vérification {label} : {current}", 2,
                           detail=f"Élément {index}/{total}" if total else "Contrôle en cours")

        from modules.automation.resume_validation import audit_project
        recovery_audit = await asyncio.to_thread(audit_project, project_dir, True, _audit_progress)
        if not recovery_audit.get("ok"):
            error = recovery_audit.get("erreur", "Audit de reprise impossible")
            from modules.automation.progress import fin as progress_fin
            progress_fin(erreur=error)
            return {"succes": False, "erreur": error}
        restart_stage = recovery_audit.get("restart_stage", "script")
        if restart_stage == "completed":
            from modules.automation.progress import fin as progress_fin
            progress_fin(resultat={"audit": recovery_audit, "already_completed": True})
            return {"succes": False, "erreur": "Le projet possède déjà une vidéo finale valide.", "audit": recovery_audit}

        # Reprendre le job
        job = reprendre_job(project_id, "long_video", project_dir=project_dir)

        # Vérifier l'état pour décider où reprendre
        state = job.state

        # Publier un état visible AVANT de lancer le thread : l'interface ne
        # doit jamais donner l'impression qu'une reprise ne fait rien.
        progress_init(project_id=project_id, project_type="long_video", job_id=job.job_id)
        progress_etape("reprise", "Reprise du projet : vérification des fichiers valides...",
                       max(1, int(getattr(job.data, "progress_pct", 0) or 0)),
                       detail=(f"Étape retenue : {restart_stage}. "
                               f"Chapitres à régénérer : {', '.join(recovery_audit['script']['invalid']) or 'aucun'} ; "
                               f"audios à régénérer : {', '.join(recovery_audit['audio']['invalid']) or 'aucun'}"))

        import threading
        def _reprendre():
            try:
                from modules.automation.pipeline import PipelineAutomation
                pipeline = PipelineAutomation(
                    profil_id=resume_content_profile,
                    channel_profile_id=resume_channel_profile_id,
                )
                pipeline._job_machine = job
                progress_etape("reprise", "Reprise en cours : analyse de la dernière étape valide...", -1,
                               detail=f"État récupéré : {state.value} — reprise à {restart_stage}")

                if restart_stage == "script":
                    # Le générateur conserve les chapitres déjà valides et ne
                    # réécrit que ceux que l'audit a rejetés.
                    import sys as _sys
                    from modules.brain.generate_script import main as generate_main
                    from modules.brain.filter_text import main as filter_main
                    old_argv = _sys.argv
                    try:
                        _sys.argv = ["generate_script.py", str(project_dir), job.job_id]
                        generate_main()
                        _sys.argv = ["filter_text.py", str(project_dir)]
                        filter_main()
                    finally:
                        _sys.argv = old_argv

                # phase_video est idempotente : run_tts revalide chaque WAV et
                # régénère uniquement ceux qui échouent au contrôle.
                # Important : le projet peut vivre dans une destination
                # personnalisée. Sans ce chemin explicite, la reprise allait
                # chercher un project.json homonyme dans l'ancien dossier.
                pipeline.phase_video(project_id, project_path=project_dir)

                from modules.automation.progress import fin as progress_fin
                progress_fin(resultat=pipeline.resultat)
            except BaseException as e:
                # Conserver la trace technique localement : l'interface ne
                # doit jamais réduire une erreur de reprise à "Expecting
                # value" sans permettre de savoir quel module l'a produite.
                try:
                    import traceback
                    trace = traceback.format_exc()
                    (project_dir / "resume_error.log").write_text(
                        f"[{datetime.now().isoformat()}] reprise {project_id}\n{trace}",
                        encoding="utf-8"
                    )
                except Exception:
                    pass
                from modules.automation.progress import fin as progress_fin
                progress_fin(erreur=f"{type(e).__name__}: {e}")

        threading.Thread(target=_reprendre, daemon=True).start()

        return {
            "succes": True,
            "message": f"Job repris depuis l'état {state.value}",
            "state": state.value,
            "audit": recovery_audit
        }
    except Exception as e:
        # Une exception pendant l'audit survient après progress_init(); sans
        # cette fermeture, l'interface reste indéfiniment à « en cours ».
        try:
            from modules.automation.progress import fin as progress_fin
            progress_fin(erreur=f"{type(e).__name__}: {e}")
        except Exception:
            pass
        return {"succes": False, "erreur": str(e)}


@app.get("/api/automation/jobs/recoverable")
async def api_automation_jobs_recoverable():
    """
    API: liste tous les jobs récupérables (pour dashboard).
    """
    try:
        from modules.automation.job_state import lister_jobs_recuperables
        jobs = lister_jobs_recuperables()
        return {"succes": True, "jobs": jobs}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.get("/api/automation/shorts-script-review/{project_id}")
async def api_automation_shorts_script_review_get(project_id: str):
    """
    API: récupère les scripts Shorts pour la revue utilisateur.
    Retourne la structure exportée par script_review_shorts.exporter_shorts_pour_revue
    """
    try:
        from modules.shorts.script_review_shorts import get_shorts_review_data, exporter_shorts_pour_revue
        from core import paths

        project_dir = paths.PROJECTS_DIR / project_id
        if not project_dir.exists():
            return {"succes": False, "erreur": "Projet introuvable"}

        data = get_shorts_review_data(str(project_dir))
        if not data:
            # Si pas encore exporté, l'exporter maintenant
            data = exporter_shorts_pour_revue(str(project_dir))

        return {"succes": True, "data": data}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/automation/shorts-script-review/{project_id}")
async def api_automation_shorts_script_review_post(project_id: str, request: Request):
    """
    API: soumet les scripts Shorts modifiés et/ou valide la revue.
    Corps JSON:
    {
        "shorts": [{"numero": 1, "titre": "...", "texte": "..."}],
        "action": "revalider" | "approuver"
    }
    """
    try:
        from modules.shorts.script_review_shorts import (
            revalider_shorts, detecter_modifications_shorts, get_shorts_review_data
        )
        from core import paths
        from modules.edition.web_edition import generer_shorts_via_web

        body = await request.json()
        shorts_modifies = body.get("shorts", [])
        action = body.get("action", "revalider")  # "revalider" ou "approuver"

        project_dir = paths.PROJECTS_DIR / project_id
        if not project_dir.exists():
            return {"succes": False, "erreur": "Projet introuvable"}

        if action == "revalider" and shorts_modifies:
            # Re-valider les shorts modifiés via filter_text
            result = revalider_shorts(str(project_dir), shorts_modifies)
            return {"succes": result["ok"], "data": result}

        elif action == "approuver":
            # Récupérer l'export original pour comparer
            data_original = get_shorts_review_data(str(project_dir))
            if not data_original:
                return {"succes": False, "erreur": "Aucune donnée de revue trouvée"}

            # Détecter les modifications
            diff = detecter_modifications_shorts(data_original.get("shorts", []), shorts_modifies)

            # Si des shorts ont été modifiés, les re-valider
            if diff["nb_shorts_modifies"] > 0 and shorts_modifies:
                result = revalider_shorts(str(project_dir), shorts_modifies)
                if not result["ok"]:
                    return {"succes": False, "erreur": "Échec révalidation", "data": result}

            # Reprendre la génération (phase 2: audio/video/vignette)
            import threading
            def _reprendre_shorts():
                try:
                    # Lire les paramètres depuis plan.json
                    import json
                    plan_path = project_dir / "plan.json"
                    with open(plan_path, "r", encoding="utf-8") as f:
                        plan = json.load(f)

                    sujet = plan.get("sujet", "")
                    type_contenu = plan.get("type_contenu", "priere")
                    langue = plan.get("langue", "fr")
                    duree_sec = plan.get("duree_sec", 60)
                    nb_shorts = plan.get("nb_shorts", len(plan.get("titres", [])))

                    # Lancer la phase 2 (audio/video/vignette) directement
                    from modules.edition.web_edition import _reprendre_generation_shorts
                    _reprendre_generation_shorts(
                        str(project_dir),
                        project_id,
                        sujet=sujet,
                        type_contenu=type_contenu,
                        langue=langue,
                        duree_sec=duree_sec,
                        nb_shorts=nb_shorts,
                        voix_choix="3",
                    )
                except Exception as e:
                    from modules.automation.progress import fin as progress_fin
                    progress_fin(erreur=str(e))

            threading.Thread(target=_reprendre_shorts, daemon=True).start()

            return {
                "succes": True,
                "message": "Scripts Shorts approuvés — génération audio/vidéo relancée",
                "modifications": diff
            }

        return {"succes": False, "erreur": "Action inconnue"}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.post("/api/automation/resume-shorts/{project_id}")
async def api_automation_resume_shorts(project_id: str):
    """Reprend uniquement les Shorts incomplets d'un lot existant."""
    try:
        from modules.automation.progress import get as progress_get, init as progress_init
        from core import paths
        import threading

        if progress_get().get("en_cours"):
            return {"succes": False, "erreur": "Une génération est déjà en cours."}
        project_dir = _chemin_projet(project_id)
        if not project_dir or not (project_dir / "project.json").is_file():
            return {"succes": False, "erreur": "Projet Shorts introuvable."}
        data = json.loads((project_dir / "project.json").read_text(encoding="utf-8-sig"))
        plan = json.loads((project_dir / "plan.json").read_text(encoding="utf-8-sig")) if (project_dir / "plan.json").is_file() else {}
        nb_shorts = int(plan.get("nb_shorts") or len(plan.get("titres") or []) or 1)
        voice_id = str((data.get("tts") or {}).get("voice_id") or "3")

        # Initialiser la progression avant de lancer le thread : une erreur
        # d'import ou de préparation doit rester visible et récupérable dans
        # le dashboard, au lieu de laisser l'ancien snapshot affiché.
        progress_init(project_id=project_id, project_type="short")

        def _resume():
            try:
                from modules.edition.web_edition import _reprendre_generation_shorts
                _reprendre_generation_shorts(
                    str(project_dir), project_id,
                    sujet=str(plan.get("sujet") or data.get("sujet") or ""),
                    type_contenu=str(plan.get("type_contenu") or data.get("type_contenu") or "priere"),
                    langue=str(plan.get("langue") or data.get("langue") or "fr"),
                    duree_sec=int(plan.get("duree_sec") or data.get("duree_sec") or 60),
                    nb_shorts=nb_shorts, voix_choix=voice_id,
                    export_destination=str(data.get("export_destination") or ""),
                )
            except Exception as exc:
                from modules.automation.progress import fin as progress_fin
                progress_fin(erreur=f"Reprise Shorts: {type(exc).__name__}: {exc}")

        threading.Thread(target=_resume, daemon=True).start()
        return {"succes": True, "message": "Reprise des Shorts incomplets démarrée.", "voice_id": voice_id}
    except Exception as e:
        return {"succes": False, "erreur": str(e)}


@app.get("/api/system/stats")
async def api_system_stats():
    """API: utilisation CPU / RAM / Disque / GPU en temps reel pour la barre du haut"""
    try:
        import psutil
        mem = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.1)
        try:
            disk = psutil.disk_usage("C:")
            disk_pct = round(disk.percent, 1)
        except Exception:
            disk_pct = None
        return {
            "cpu": round(cpu, 1),
            "ram_pct": round(mem.percent, 1),
            "ram_utilisee_gb": round(mem.used / 1024**3, 1),
            "ram_total_gb": round(mem.total / 1024**3, 1),
            "disque_pct": disk_pct,
            "gpu": None,          # pas de GPU detecte (pas de nvidia-smi)
            "gpu_nom": None,
            "cores": psutil.cpu_count(logical=True)
        }
    except Exception as e:
        return {"erreur": str(e)}


@app.get("/api/system/activity")
async def api_system_activity():
    """Expose l'activité StudioIA, sans scanner les applications étrangères."""
    try:
        from modules.automation.progress import get as progress_get
        active_uploads = []
        for queue in paths.PROJECTS_DIR.rglob("youtube_upload_queue.json"):
            data = paths.lire_json(queue)
            running = sum(1 for item in data.get("videos", []) if item.get("status") == "running")
            if running:
                active_uploads.append({"project_id": queue.parent.name, "running": running,
                                       "total": len(data.get("videos", []))})
        progress = progress_get()
        return {"ok": True, "generation_active": bool(progress.get("en_cours")),
                "generation": {k: progress.get(k) for k in ("project_id", "etape", "message", "pct")},
                "uploads": active_uploads}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/system/stop-tasks")
async def api_system_stop_tasks():
    """Demande l'arrêt sûr des jobs et des uploads, sans fermer l'interface."""
    try:
        from modules.automation.progress import get as progress_get
        from modules.automation.cancellation import cancel_job, CancellationReason
        progress = progress_get()
        job_id = str(progress.get("job_id") or "")
        if progress.get("en_cours") and job_id:
            cancel_job(job_id, CancellationReason.USER_REQUESTED)
        paused_uploads = 0
        for queue in paths.PROJECTS_DIR.rglob("youtube_upload_queue.json"):
            data = paths.lire_json(queue)
            if any(item.get("status") == "running" for item in data.get("videos", [])):
                data["cancel_requested"] = True
                data["status"] = "stop_requested"
                from modules.automation.job_state import atomic_write_json
                atomic_write_json(queue, data)
                paused_uploads += 1
        return {"ok": True, "message": "Arrêt demandé : la tâche courante se termine proprement, puis aucune nouvelle tâche ne démarre.",
                "uploads_paused": paused_uploads, "job_cancelled": bool(job_id and progress.get("en_cours"))}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc)}


@app.post("/api/system/shutdown")
async def api_system_shutdown():
    """Arrête le serveur local après avoir accusé réception au navigateur."""
    def shutdown_later():
        import time
        time.sleep(0.8)
        os._exit(0)
    threading.Thread(target=shutdown_later, daemon=True, name="studioia-shutdown").start()
    return {"ok": True, "message": "StudioIA est en cours de fermeture."}


@app.get("/api/youtube/auth-status")
async def api_youtube_auth_status(account_id: str = ""):
    """API: statut de l'authentification YouTube OAuth"""
    try:
        from modules.youtube_analyzer.youtube_upload import statut_auth, client_secret_exists
        status = statut_auth(account_id)
        status["client_secret_present"] = client_secret_exists()
        return status
    except Exception as e:
        return {"configured": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Bibliothèque YouTube : lecture, revue et actions explicitement confirmées
# ---------------------------------------------------------------

def _youtube_video_ids(value):
    """Valide une petite sélection d'identifiants YouTube avant une mutation."""
    if not isinstance(value, list):
        return []
    # Les ID YouTube sont courts, sans espace. Cette validation évite qu'une
    # requête malformée ne devienne une action sur une sélection imprévisible.
    ids = []
    for item in value[:50]:
        video_id = str(item or "").strip()
        if video_id and len(video_id) <= 32 and all(c.isalnum() or c in "_-" for c in video_id):
            ids.append(video_id)
    return list(dict.fromkeys(ids))


@app.get("/api/youtube/library")
async def api_youtube_library(limit: int = 100, account_id: str = ""):
    """Inventorie les vidéos de la chaîne OAuth, sans la modifier."""
    try:
        from modules.youtube_analyzer.youtube_library import library
        return await asyncio.to_thread(library, limit, account_id)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/comments/archive")
async def api_comments_archive(offset: int = 0, limit: int = 25, ordre: str = "recent"):
    """Commentaires historiques déjà collectés, paginés pour l'interface."""
    try:
        from modules.youtube_analyzer.comment_analyzer import lire_archive_commentaires
        return lire_archive_commentaires(offset=offset, limit=limit, ordre=ordre)
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/comments/replies/preview")
async def api_comments_replies_preview(fichier: UploadFile = File(...), account_id: str = Form("")):
    """Parse les attributions, retrouve les commentaires et prépare un aperçu sans publier."""
    try:
        content = await fichier.read(500_001)
        if len(content) > 500_000:
            return {"ok": False, "erreur": "Le fichier dépasse la limite de 500 Ko."}
        text = content.decode("utf-8-sig")
        from modules.youtube_analyzer.comment_reply_workflow import prepare_batch
        return await asyncio.to_thread(prepare_batch, text, fichier.filename or "attributions.txt", account_id)
    except UnicodeDecodeError:
        return {"ok": False, "erreur": "Le fichier doit être encodé en UTF-8."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/comments/replies/publish")
async def api_comments_replies_publish(request: Request):
    """Publie uniquement les réponses sélectionnées après confirmation explicite."""
    try:
        data = await request.json()
        from modules.youtube_analyzer.comment_reply_workflow import publish_batch
        return await asyncio.to_thread(publish_batch, str(data.get("batch_id", "")),
                                       data.get("rows", []), bool(data.get("confirm")),
                                       data.get("replies", {}))
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/comments/replies/queue")
async def api_comments_replies_queue():
    """État des réponses différées après publication effective de leur vidéo."""
    try:
        from modules.youtube_analyzer.comment_reply_scheduler import list_jobs
        return {"ok": True, "jobs": list_jobs()}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc), "jobs": []}


@app.get("/api/services/status")
async def api_services_status():
    """Etat Pexels/YouTube immediat depuis le cache local."""
    try:
        from modules.service_health import cached_for_ui
        return {"ok": True, **cached_for_ui()}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/services/refresh")
async def api_services_refresh():
    """Demande un nouveau controle sans bloquer la page."""
    try:
        from modules.service_health import refresh_in_background
        started = refresh_in_background(force=True)
        return {"ok": True, "started": started}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/youtube/library/privacy")
async def api_youtube_library_privacy(request: Request):
    """Change la visibilité d'une sélection explicitement choisie."""
    try:
        data = await request.json()
        video_ids = _youtube_video_ids(data.get("video_ids"))
        privacy = str(data.get("privacy") or "")
        if not video_ids:
            return {"ok": False, "erreur": "Sélectionne au moins une vidéo."}
        if data.get("confirmation") != f"VISIBILITE {len(video_ids)}":
            return {"ok": False, "erreur": "Confirmation requise : VISIBILITE suivi du nombre de vidéos."}
        from modules.youtube_analyzer.youtube_library import set_privacy
        return await asyncio.to_thread(set_privacy, video_ids, privacy, str(data.get("account_id") or ""))
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/youtube/library/delete")
async def api_youtube_library_delete(request: Request):
    """Suppression irréversible, protégée par une phrase de confirmation exacte."""
    try:
        data = await request.json()
        video_ids = _youtube_video_ids(data.get("video_ids"))
        if not video_ids:
            return {"ok": False, "erreur": "Sélectionne au moins une vidéo."}
        expected = f"SUPPRIMER {len(video_ids)} VIDEOS"
        if str(data.get("confirmation") or "").strip().upper() != expected:
            return {"ok": False, "erreur": f"Suppression non confirmée. Saisis exactement : {expected}"}
        from modules.youtube_analyzer.youtube_library import delete_videos
        return await asyncio.to_thread(delete_videos, video_ids, str(data.get("account_id") or ""))
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/youtube/library/titles")
async def api_youtube_library_titles(request: Request):
    """Renomme seulement les vidéos choisies et confirmées par le créateur."""
    try:
        data = await request.json()
        raw_updates = data.get("updates") if isinstance(data.get("updates"), list) else []
        updates, seen = [], set()
        for item in raw_updates[:50]:
            if not isinstance(item, dict):
                continue
            video_id = _youtube_video_ids([item.get("id")])
            title = str(item.get("title") or "").strip()
            if video_id and video_id[0] not in seen and 1 <= len(title) <= 100:
                seen.add(video_id[0])
                updates.append({"id": video_id[0], "title": title})
        if not updates:
            return {"ok": False, "erreur": "Sélectionne des titres valides à modifier."}
        expected = f"RENOMMER {len(updates)} VIDEOS"
        if str(data.get("confirmation") or "").strip().upper() != expected:
            return {"ok": False, "erreur": f"Confirmation requise : {expected}"}
        from modules.youtube_analyzer.youtube_library import update_titles
        return await asyncio.to_thread(update_titles, updates, str(data.get("account_id") or ""))
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Edition video / shorts / vignettes / voix (portage du GUI PowerShell)
# ---------------------------------------------------------------

@app.get("/edition", response_class=HTMLResponse)
async def edition_page(request: Request):
    """Page d'edition : shorts, vignettes, clonage de voix"""
    return templates.TemplateResponse(request, "edition.html", {
        "now": datetime.now().isoformat()
    })


@app.post("/api/edition/shorts")
async def api_edition_shorts(request: Request):
    """Lance la generation de Shorts dans un thread de fond (progression via /api/automation/progress)."""
    try:
        from modules.automation.progress import get as progress_get
        if progress_get().get("en_cours"):
            return {"ok": False, "erreur": "Une generation est deja en cours. Attends la fin."}

        data = await request.json()
        sujet = (data.get("sujet") or "").strip()
        if not sujet:
            return {"ok": False, "erreur": "Sujet requis"}

        type_map = {"1": "priere", "2": "storytelling", "3": "storytelling", "4": "general",
                   "5": "priere", "6": "storytelling", "7": "general",
                   "priere_ht": "priere", "storytelling_ht": "storytelling", "general_ht": "general", "kids_story": "kids_story",
                   "fun_facts": "fun_facts", "educational": "educational", "documentary": "documentary",
                   "fun_facts_en": "fun_facts", "educational_en": "educational", "documentary_en": "documentary",
                   "fun_facts_ht": "fun_facts", "educational_ht": "educational", "documentary_ht": "documentary"}
        type_choix = str(data.get("type_contenu", "1"))
        type_contenu = type_map.get(type_choix, "priere")
        langue = "ht" if type_choix in ("5", "6", "7", "priere_ht", "storytelling_ht", "general_ht", "fun_facts_ht", "educational_ht", "documentary_ht") else ("en" if type_choix in ("3", "fun_facts_en", "educational_en", "documentary_en") else data.get("langue", "fr"))
        duree_sec = int(data.get("duree_sec", 60) or 60)
        # Les scripts personnels évitent la rédaction IA ; le traitement reste
        # séquentiel pour protéger CPU, disque et processus TTS/FFmpeg.
        nb_shorts = max(1, min(100, int(data.get("nb_shorts", 5) or 5)))
        voix_choix = str(data.get("voix_choix") or "3")
        hf_voice_route = str(data.get("hf_voice_route") or "personal_then_public")
        if hf_voice_route not in {"public_then_personal", "personal_then_public", "public", "personal"}:
            return {"ok": False, "erreur": "Route vocale Hugging Face invalide."}
        if voix_choix == "22":
            cfg_tts = paths.lire_config()
            if not str(cfg_tts.get("elevenlabs_voice_id") or "").strip():
                return {"ok": False, "erreur": "ElevenLabs est sélectionné, mais aucune voix n’est définie. Va dans Configuration > ElevenLabs TTS, choisis une voix dans « Mes voix », puis clique Enregistrer."}
        voix_ht = {"15", "16", "17", "18", "19", "20", "21"}
        if voix_choix in voix_ht and langue != "ht":
            return {"ok": False, "erreur": "Les voix créoles exigent un type de contenu HT et un script en créole haïtien."}
        if langue == "ht" and voix_choix not in voix_ht:
            return {"ok": False, "erreur": "Pour un script créole haïtien, sélectionne une voix créole."}
        if voix_choix in {"15", "16", "17", "18", "19"}:
            from modules.tts.voix_config import VOIX_DISPONIBLES
            from modules.tts.f5tts_engine import is_f5tts_available, f5tts_execution_readiness, lister_references_f5
            voice_key = VOIX_DISPONIBLES[voix_choix]["voix"]
            pretes = {r["key"] for r in lister_references_f5() if r.get("ready")}
            if not is_f5tts_available() or voice_key not in pretes:
                return {"ok": False, "erreur": "Cette voix F5 créole n’a pas encore de référence prête. Ajoute un audio et sa transcription dans Clonage de voix."}
            execution_ok, execution_message = f5tts_execution_readiness()
            if not execution_ok:
                return {"ok": False, "erreur": execution_message}
        # Nouveaux paramètres Touch Human + Export custom
        intro_mode = data.get("intro_mode", "ai_generated")
        intro_selected_id = data.get("intro_selected_id", "") if intro_mode == "human_selected" else ""
        export_destination = data.get("export_destination", "") or ""
        # Le profil sélectionné est résolu avant le thread. Ainsi, une
        # navigation vers une autre chaîne ne peut pas changer la langue ni le
        # compte du lot déjà lancé.
        from core.channels.context import active_channel, channel_language
        selected_channel = active_channel(str(data.get("channel_profile_id") or ""))
        channel_profile_id = str(selected_channel.get("id") or "")
        if selected_channel:
            langue = channel_language(selected_channel, langue)
        script_texte = (data.get("script_texte") or "").strip()
        scripts_personnels = data.get("scripts_personnels") or []
        titres_personnels = data.get("titres_personnels") or []
        personnes_personnelles = data.get("personnes_personnelles") or []
        if not isinstance(scripts_personnels, list):
            return {"ok": False, "erreur": "La liste des scripts personnels est invalide."}
        if not isinstance(personnes_personnelles, list):
            return {"ok": False, "erreur": "La liste des cibles PERSONNE est invalide."}
        scripts_personnels = [str(script).strip() for script in scripts_personnels]
        titres_personnels = [str(titre).strip() for titre in titres_personnels]
        personnes_personnelles = [str(personne).strip() for personne in personnes_personnelles]
        if personnes_personnelles and len(personnes_personnelles) != nb_shorts:
            return {"ok": False, "erreur": f"{nb_shorts} Shorts demandés : indique une cible PERSONNE par Short ou laisse les cases vides."}
        if any(p and not re.fullmatch(r"@?[A-Za-z0-9._-]{2,100}", p) for p in personnes_personnelles):
            return {"ok": False, "erreur": "Cible PERSONNE invalide : utilise le @handle YouTube exact, sans URL."}
        if any(not script for script in scripts_personnels):
            return {"ok": False, "erreur": "Chaque Short doit avoir son propre script non vide."}
        if scripts_personnels and len(scripts_personnels) != nb_shorts:
            return {"ok": False, "erreur": f"{nb_shorts} Shorts demandés : colle un script pour chacun."}
        mode_visuel = str(data.get("mode_visuel") or "mix")
        if mode_visuel not in {"images", "videos", "mix", "hf_images", "local_images"}:
            return {"ok": False, "erreur": "Mode visuel invalide."}

        from modules.automation.progress import init as progress_init
        from modules.edition.web_edition import generer_shorts_via_web
        progress_init()

        def _tache():
            try:
                generer_shorts_via_web(
                    sujet=sujet, type_contenu=type_contenu, langue=langue,
                    duree_sec=duree_sec, nb_shorts=nb_shorts, voix_choix=voix_choix,
                    intro_mode=intro_mode, intro_selected_id=intro_selected_id,
                    export_destination=export_destination, script_texte=script_texte,
                    mode_visuel=mode_visuel, scripts_personnels=scripts_personnels,
                    titres_personnels=titres_personnels,
                    personnes_personnelles=personnes_personnelles,
                    auto_upload=bool(data.get("auto_upload", False)),
                    videos_par_jour=int(data.get("videos_par_jour", 2) or 2),
                    heures_publication=data.get("heures_publication") or ["08:00", "18:00"],
                    channel_profile_id=channel_profile_id,
                    publish_targets=data.get("publish_targets") or {},
                    hf_voice_route=hf_voice_route,
                    hf_wait_for_network=bool(data.get("hf_wait_for_network", False)),
                )
            except Exception as e:
                from modules.automation.progress import fin as progress_fin
                progress_fin(erreur=str(e))

        threading.Thread(target=_tache, daemon=True).start()
        return {"ok": True, "demarre": True,
                "message": f"Generation de {nb_shorts} Shorts lancee — voir la barre de progression."}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/edition/shorts/import-text")
async def api_edition_shorts_import_text(request: Request):
    """Découpe un fichier texte en paires titre/script sans lancer de job."""
    try:
        data = await request.json()
        from modules.shorts.batch_script_parser import parse_short_batch
        result = parse_short_batch(data.get("text", ""), maximum=100)
        if not result.get("ok"):
            return {"ok": False, "erreur": result.get("error"),
                    "items": result.get("items", []), "avertissements": result.get("warnings", [])}
        return {"ok": True, "items": result["items"], "nombre": result["count"],
                "format": result["format"], "avertissements": result["warnings"]}
    except Exception as exc:
        return {"ok": False, "erreur": f"Import impossible: {type(exc).__name__}: {exc}"}


@app.get("/api/edition/shorts/list")
async def api_edition_shorts_list():
    """Liste les projets shorts existants avec leurs videos."""
    try:
        from modules.edition.web_edition import lister_projets_shorts
        return {"projets": lister_projets_shorts()}
    except Exception as e:
        return {"projets": [], "erreur": str(e)}


@app.get("/api/edition/editorial-capabilities")
async def api_editorial_capabilities():
    return {"version": 1, "exact_duration": True, "channel_evidence": True, "prayer_nocturnal": True}


@app.get("/api/edition/publish-destinations")
async def api_edition_publish_destinations():
    """Comptes publiables, regroupés pour le formulaire Édition.

    Aucun jeton n'est exposé : l'interface reçoit seulement le nom, l'état de
    connexion et la Page Facebook éventuellement choisie.
    """
    try:
        from modules.youtube_analyzer.youtube_accounts import active_account_id, list_accounts as youtube_accounts
        from modules.youtube_analyzer.youtube_upload import statut_auth
        from modules.tiktok.tiktok_platform import list_accounts as tiktok_accounts
        from modules.facebook.facebook_platform import list_accounts as facebook_accounts

        active_youtube = active_account_id()
        youtube = []
        for account in youtube_accounts():
            account_id = str(account.get("id") or "")
            auth = statut_auth(account_id)
            # Un jeton expiré avec refresh token valide reste utilisable :
            # youtube_upload renouvelle le jeton au moment de l'action.
            refreshable = bool(auth.get("refresh_token_present") and not auth.get("reauth_required"))
            youtube.append({"id": account_id, "name": str(account.get("name") or account_id),
                            "connected": bool(auth.get("token_valide") or refreshable),
                            "token_valid": bool(auth.get("token_valide")),
                            "active": account_id == active_youtube,
                            "message": str(auth.get("message") or "")})
        tiktok = []
        for item in tiktok_accounts():
            status = item.get("status") or {}
            refreshable = bool(status.get("refresh_token_present"))
            tiktok.append({"id": str(item.get("id") or ""),
                           "name": str(item.get("name") or item.get("id") or ""),
                           "connected": bool(status.get("token_valid") or refreshable),
                           "token_valid": bool(status.get("token_valid")),
                           "scopes": status.get("scopes") or [],
                           "message": str(status.get("message") or "")})
        facebook = [{"id": str(item.get("id") or ""), "name": str(item.get("name") or item.get("id") or ""),
                     "connected": bool((item.get("status") or {}).get("connected")),
                     "page_name": str((item.get("status") or {}).get("page_name") or ""),
                     "message": str((item.get("status") or {}).get("message") or "")}
                    for item in facebook_accounts()]
        return {"ok": True, "youtube": youtube, "tiktok": tiktok, "facebook": facebook}
    except Exception as exc:
        return {"ok": False, "erreur": str(exc), "youtube": [], "tiktok": [], "facebook": []}


@app.post("/api/edition/video-longue")
async def api_edition_video_longue(request: Request):
    """
    Lance la generation d'une VIDEO LONGUE dans un thread de fond.

    Body:
        sujet (str, requis), type_contenu (1..4), langue (fr/en),
        duree_minutes (int), voix_choix (str), directives (str ou dict),
        titre (str, optionnel)
    Progression via /api/automation/progress.
    """
    try:
        from modules.automation.progress import get as progress_get
        if progress_get().get("en_cours"):
            return {"ok": False, "erreur": "Une generation est deja en cours. Attends la fin."}

        data = await request.json()
        thumbnail_mode = str(data.get("thumbnail_mode") or "auto").strip().lower()
        if thumbnail_mode not in {"auto", "manual"}:
            return {"ok": False, "erreur": "Mode de miniature invalide."}
        thumbnail_bytes = None
        if thumbnail_mode == "manual":
            import base64
            import binascii
            import io
            thumbnail_data_url = str(data.get("thumbnail_data_url") or "")
            match = re.fullmatch(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)", thumbnail_data_url)
            if not match:
                return {"ok": False, "erreur": "Choisis une miniature PNG ou JPEG valide."}
            try:
                thumbnail_bytes = base64.b64decode(match.group(2), validate=True)
            except (ValueError, binascii.Error):
                return {"ok": False, "erreur": "Les données de la miniature sont illisibles."}
            if not thumbnail_bytes or len(thumbnail_bytes) > 2 * 1024 * 1024:
                return {"ok": False, "erreur": "La miniature doit peser au maximum 2 Mo."}
            try:
                from PIL import Image
                with Image.open(io.BytesIO(thumbnail_bytes)) as image:
                    image.verify()
                with Image.open(io.BytesIO(thumbnail_bytes)) as image:
                    actual_format = str(image.format or "").upper()
                    if actual_format not in {"PNG", "JPEG"}:
                        return {"ok": False, "erreur": "Le fichier doit être un PNG ou un JPEG."}
                    if (actual_format == "PNG") != (match.group(1) == "png"):
                        return {"ok": False, "erreur": "Le type du fichier ne correspond pas à son image."}
                    if image.width < 640 or image.height < 360:
                        return {"ok": False, "erreur": "La miniature doit mesurer au moins 640 × 360 pixels."}
                    if abs((image.width / image.height) - (16 / 9)) > 0.08:
                        return {"ok": False, "erreur": "La miniature doit être au format paysage 16:9."}
            except Exception:
                return {"ok": False, "erreur": "Impossible de lire cette image. Vérifie le fichier puis réessaie."}
        sujet = (data.get("sujet") or "").strip()
        if not sujet:
            return {"ok": False, "erreur": "Sujet requis"}
        if len(sujet) < 3:
            return {"ok": False, "erreur": "Sujet trop court (3 caracteres min)"}

        type_choix = str(data.get("type_contenu", "1"))
        type_map_long = {"priere": "priere", "storytelling": "storytelling", "general": "general", "kids_story": "kids_story",
                         "priere_ht": "priere", "storytelling_ht": "storytelling", "general_ht": "general",
                         "storytelling_en": "storytelling", "fun_facts": "fun_facts", "educational": "educational",
                         "documentary": "documentary", "fun_facts_en": "fun_facts", "educational_en": "educational",
                         "documentary_en": "documentary", "fun_facts_ht": "fun_facts",
                         "educational_ht": "educational", "documentary_ht": "documentary"}
        type_contenu_long = type_map_long.get(type_choix, "priere")
        langue = "ht" if type_choix in ("priere_ht", "storytelling_ht", "general_ht", "fun_facts_ht", "educational_ht", "documentary_ht") else ("en" if type_choix in ("3", "storytelling_en", "fun_facts_en", "educational_en", "documentary_en") else data.get("langue", "fr"))
        duree_minutes = max(1.0, min(180.0, float(data.get("duree_minutes", 30) or 30)))
        voix_choix = str(data.get("voix_choix") or "3")
        from modules.tts.voix_config import get_voix_config, get_voix_label
        selected_voice_profile = get_voix_config(voix_choix)
        actual_tts_engine = str((selected_voice_profile or {}).get("moteur") or "").lower()
        requested_tts_engine = str(data.get("tts_engine") or actual_tts_engine).strip().lower()
        if not actual_tts_engine or requested_tts_engine != actual_tts_engine:
            return {"ok": False, "erreur": (
                f"Moteur TTS incohérent : {requested_tts_engine or 'inconnu'} demandé, "
                f"mais la voix « {get_voix_label(voix_choix)} » utilise {actual_tts_engine or 'un moteur inconnu'}. "
                "La synthèse n’a pas été lancée. Vérifie le moteur et la voix sélectionnés."
            )}
        hf_voice_route = str(data.get("hf_voice_route") or "personal_then_public")
        if hf_voice_route not in {"public_then_personal", "personal_then_public", "public", "personal"}:
            return {"ok": False, "erreur": "Route vocale Hugging Face invalide."}
        if voix_choix == "22":
            cfg_tts = paths.lire_config()
            if not str(cfg_tts.get("elevenlabs_voice_id") or "").strip():
                return {"ok": False, "erreur": "ElevenLabs est sélectionné, mais aucune voix n’est définie. Va dans Configuration > ElevenLabs TTS, choisis une voix dans « Mes voix », puis clique Enregistrer."}
        voix_ht = {"15", "16", "17", "18", "19", "20", "21"}
        if voix_choix in voix_ht and langue != "ht":
            return {"ok": False, "erreur": "Les voix créoles exigent un type de contenu HT et un script en créole haïtien."}
        if langue == "ht" and voix_choix not in voix_ht:
            return {"ok": False, "erreur": "Pour un script créole haïtien, sélectionne une voix créole."}
        if voix_choix in {"15", "16", "17", "18", "19"}:
            from modules.tts.voix_config import VOIX_DISPONIBLES
            from modules.tts.f5tts_engine import is_f5tts_available, f5tts_execution_readiness, lister_references_f5
            voice_key = VOIX_DISPONIBLES[voix_choix]["voix"]
            pretes = {r["key"] for r in lister_references_f5() if r.get("ready")}
            if not is_f5tts_available() or voice_key not in pretes:
                return {"ok": False, "erreur": "Cette voix F5 créole n’a pas encore de référence prête. Ajoute un audio et sa transcription dans Clonage de voix."}
            execution_ok, execution_message = f5tts_execution_readiness()
            if not execution_ok:
                return {"ok": False, "erreur": execution_message}
        directives = data.get("directives") or None
        titre = (data.get("titre") or "").strip() or None
        description = (data.get("description") or "").strip()
        tags = data.get("tags") or []
        # Nouveaux paramètres Touch Human + Export custom
        intro_mode = data.get("intro_mode", "ai_generated")
        intro_selected_id = data.get("intro_selected_id", "") if intro_mode == "human_selected" else ""
        export_destination = data.get("export_destination", "") or ""
        # Même instantané pour les vidéos longues : la langue officielle du
        # profil actif prévaut sur la valeur résiduelle du formulaire.
        from core.channels.context import active_channel, channel_language
        selected_channel = active_channel(str(data.get("channel_profile_id") or ""))
        channel_profile_id = str(selected_channel.get("id") or "")
        if selected_channel:
            langue = channel_language(selected_channel, langue)
        script_texte = (data.get("script_texte") or "").strip()
        script_duration_mode = str(data.get("script_duration_mode") or "auto")
        auto_upload = bool(data.get("auto_upload", False))
        if script_duration_mode not in {"auto", "manual"}:
            return {"ok": False, "erreur": "Mode de durée du script invalide."}
        duration_mode = str(data.get("duration_mode") or "exact")
        if duration_mode not in {"exact", "natural"}:
            return {"ok": False, "erreur": "Mode de durée vidéo invalide."}
        if script_texte and script_duration_mode == "auto":
            duration_mode = "natural"

        from services.media.nocturnal import validate_style, STYLE
        visual_style = validate_style(data.get("visual_style"))
        if visual_style == STYLE:
            data["mode_visuel"] = "videos"

        mode_visuel = str(data.get("mode_visuel") or "mix")
        if mode_visuel not in {"images", "videos", "mix", "hf_images", "local_images"}:
            return {"ok": False, "erreur": "Mode visuel invalide."}
        if script_texte:
            mots_script = len(re.findall(r"\b[\wÀ-ÖØ-öø-ÿ'-]+\b", script_texte))
            estimation = mots_script / 130
            if script_duration_mode == "auto":
                if estimation > 180:
                    return {"ok": False, "erreur": f"Script personnel trop long ({estimation:.1f} min). Maximum : 180 min."}
                duree_minutes = max(1.0, round(estimation, 1))
            elif abs(estimation - duree_minutes) / max(duree_minutes, 1) > 0.15:
                return {"ok": False, "erreur": (
                    f"Script personnel : environ {estimation:.1f} min pour {mots_script} mots, "
                    f"mais objectif {duree_minutes} min. Ajuste le texte (≈ {duree_minutes * 130} mots, tolérance ±15 %)."
                )}

        from modules.automation.progress import init as progress_init
        from modules.edition.web_edition import generer_video_longue_via_web
        progress_init()

        def _tache():
            try:
                generer_video_longue_via_web(
                    sujet=sujet, type_contenu=type_contenu_long, langue=langue,
                    duree_minutes=duree_minutes, voix_choix=voix_choix,
                    directives=directives, titre=titre, description=description,
                    tags=tags, intro_mode=intro_mode, intro_selected_id=intro_selected_id,
                    export_destination=export_destination, script_texte=script_texte,
                    mode_visuel=mode_visuel, channel_profile_id=channel_profile_id,
                    auto_upload=auto_upload, duration_mode=duration_mode,
                    visual_style=visual_style, publish_targets=data.get("publish_targets") or {},
                    hf_voice_route=hf_voice_route,
                    hf_wait_for_network=bool(data.get("hf_wait_for_network", False)),
                    tts_engine=requested_tts_engine,
                    thumbnail_mode=thumbnail_mode,
                    thumbnail_bytes=thumbnail_bytes,
                )
            except Exception as e:
                import traceback
                traceback.print_exc()
                from modules.automation.progress import fin as progress_fin
                progress_fin(erreur=str(e))

        threading.Thread(target=_tache, daemon=True).start()
        if script_texte:
            mots = len(re.findall(r"\b[\wÀ-ÖØ-öø-ÿ'-]+\b", script_texte))
            estimation = max(1, round(mots / 130, 1))
            message = (f"Script personnel importé ({mots} mots, durée estimée {estimation} min). "
                       f"Objectif demandé : {duree_minutes} min.")
        else:
            message = f"Generation video longue (~{duree_minutes} min) lancee — voir la barre de progression."
        return {"ok": True, "demarre": True, "message": message}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/edition/video-longue/list")
async def api_edition_video_longue_list():
    """Liste les projets de videos longues generes."""
    try:
        from modules.edition.web_edition import lister_projets_longues
        return {"projets": lister_projets_longues()}
    except Exception as e:
        return {"projets": [], "erreur": str(e)}


@app.post("/api/edition/thumbnail")
async def api_edition_thumbnail(request: Request):
    """Genere une vignette standalone a partir d'un titre.

    Body:
        titre (str, requis)
        content_type (str, optionnel): "short" | "long_video" (defaut: "long_video")
        projet_nom (str, optionnel): nom du projet existant
    """
    try:
        from modules.edition.web_edition import generer_thumbnail_via_web
        data = await request.json()
        titre = (data.get("titre") or "").strip()
        if not titre:
            return {"ok": False, "erreur": "Titre requis"}

        content_type = data.get("content_type", "long_video")
        if content_type not in ("short", "long_video"):
            return {"ok": False, "erreur": "content_type invalide: short ou long_video"}

        projet_nom = data.get("projet_nom", "")
        template_key = (data.get("template_key") or "").strip()

        resultat = await asyncio.to_thread(
            generer_thumbnail_via_web, titre, None, projet_nom, content_type, template_key
        )
        if resultat.get("ok"):
            # Copier dans web/static pour un acces direct via /static
            from shutil import copy2
            static_dir = Path(__file__).parent / "static" / "thumbnails"
            static_dir.mkdir(parents=True, exist_ok=True)
            nom = Path(resultat["chemin"]).name
            dest = static_dir / nom
            try:
                copy2(resultat["chemin"], dest)
                resultat["url"] = "/static/thumbnails/" + nom
            except Exception as e:
                resultat["url"] = None
        return resultat
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/thumbnail/templates")
async def api_thumbnail_templates():
    """Bibliothèque de modèles originaux Zach Prod, prête pour PhotoCraft."""
    from modules.thumbnail.photocraft import find_photocraft, list_templates
    executable = find_photocraft()
    return {"ok": True, "templates": list_templates(), "photocraft": {
        "detected": bool(executable), "path": executable,
    }}


@app.post("/api/thumbnail/open-photocraft")
async def api_thumbnail_open_photocraft(request: Request):
    """Ouvre le modèle SVG éditable du projet dans PhotoCraft."""
    try:
        from modules.thumbnail.photocraft import open_project
        from core import paths

        data = await request.json()
        project_id = (data.get("project_id") or "").strip()
        if not project_id:
            return {"ok": False, "erreur": "project_id requis"}

        # Securiser: le projet doit etre sous projects/
        project_path = (paths.PROJECTS_DIR / project_id).resolve()
        if not str(project_path).startswith(str(paths.PROJECTS_DIR.resolve())):
            return {"ok": False, "erreur": "Projet invalide"}

        if not project_path.is_dir():
            return {"ok": False, "erreur": "Projet introuvable"}

        ok, pid, message = await asyncio.to_thread(open_project, project_path)
        if ok:
            return {"ok": True, "pid": pid, "message": message}
        return {"ok": False, "erreur": message}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


# ---------------------------------------------------------------
# Shotcut .mlt — génération, ouverture, liste, détection
# ---------------------------------------------------------------

@app.post("/api/shotcut/generate")
async def api_shotcut_generate(request: Request):
    """Génère un projet Shotcut .mlt pour un projet.

    Body:
        project_id (str, requis): nom du dossier projet

    Returns:
        {"ok": bool, "mlt_path": str, "message": str}
    """
    try:
        from modules.video.shotcut_web import generer_projet_shotcut
        from core import paths

        data = await request.json()
        project_id = (data.get("project_id") or "").strip()
        if not project_id:
            return {"ok": False, "erreur": "project_id requis"}

        # Securiser: le projet doit etre sous projects/
        project_path = (paths.PROJECTS_DIR / project_id).resolve()
        if not str(project_path).startswith(str(paths.PROJECTS_DIR.resolve())):
            return {"ok": False, "erreur": "Projet invalide"}

        if not project_path.is_dir():
            return {"ok": False, "erreur": "Projet introuvable"}

        # Générer le .mlt (auto=True pour mode non-interactif)
        mlt_path = await asyncio.to_thread(generer_projet_shotcut, project_path, True)
        if mlt_path:
            return {"ok": True, "mlt_path": mlt_path, "message": "Projet Shotcut généré"}
        else:
            return {"ok": False, "erreur": "Échec génération .mlt (voir logs)"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.post("/api/shotcut/open")
async def api_shotcut_open(request: Request):
    """Ouvre le fichier .mlt du projet dans Shotcut.

    Body:
        project_id (str, requis): nom du dossier projet

    Returns:
        {"ok": bool, "pid": int, "message": str}
    """
    try:
        from modules.video.shotcut_web import ouvrir_shotcut_avec_mlt
        from core import paths

        data = await request.json()
        project_id = (data.get("project_id") or "").strip()
        if not project_id:
            return {"ok": False, "erreur": "project_id requis"}

        # Securiser: le projet doit etre sous projects/
        project_path = (paths.PROJECTS_DIR / project_id).resolve()
        if not str(project_path).startswith(str(paths.PROJECTS_DIR.resolve())):
            return {"ok": False, "erreur": "Projet invalide"}

        if not project_path.is_dir():
            return {"ok": False, "erreur": "Projet introuvable"}

        # Lancer Shotcut de facon non-bloquante
        ok, pid = await asyncio.to_thread(ouvrir_shotcut_avec_mlt, project_path)
        if ok:
            return {"ok": True, "pid": pid, "message": "Shotcut lancé avec le projet .mlt"}
        else:
            return {"ok": False, "erreur": "Shotcut non trouvé ou échec lancement"}
    except Exception as e:
        return {"ok": False, "erreur": str(e)}


@app.get("/api/shotcut/list")
async def api_shotcut_list(project_id: str = ""):
    """Liste les fichiers .mlt disponibles pour un projet.

    Query:
        project_id (str, requis): nom du dossier projet

    Returns:
        {"projets": list[dict], "erreur": str}
    """
    try:
        from modules.video.shotcut_web import lister_projets_shotcut
        from core import paths

        if not project_id:
            return {"projets": [], "erreur": "project_id requis"}

        # Securiser: le projet doit etre sous projects/
        project_path = (paths.PROJECTS_DIR / project_id).resolve()
        if not str(project_path).startswith(str(paths.PROJECTS_DIR.resolve())):
            return {"projets": [], "erreur": "Projet invalide"}

        if not project_path.is_dir():
            return {"projets": [], "erreur": "Projet introuvable"}

        mlts = lister_projets_shotcut(project_path)
        return {"projets": mlts}
    except Exception as e:
        return {"projets": [], "erreur": str(e)}


@app.get("/api/shotcut/detect")
async def api_shotcut_detect():
    """Vérifie si Shotcut est installé et accessible.

    Returns:
        {"ok": bool, "chemin": str, "message": str}
    """
    try:
        from modules.video.shotcut_web import _trouver_shotcut

        shotcut_exe = _trouver_shotcut()
        if shotcut_exe:
            return {"ok": True, "chemin": shotcut_exe, "message": "Shotcut détecté"}
        else:
            return {"ok": False, "chemin": "", "message": "Shotcut non trouvé (ni installé, ni dans PATH)"}
    except Exception as e:
        return {"ok": False, "chemin": "", "erreur": str(e)}


@app.post("/api/edition/voix-clonee")
async def api_edition_voix_clonee(fichier: UploadFile = File(...),
                                  nom: str = Form(""),
                                  description: str = Form("")):
    """Clone une voix depuis un fichier audio uploade."""
    try:
        import tempfile
        from modules.edition.web_edition import cloner_voix_via_web
        nom = nom.strip()
        if not nom:
            return {"ok": False, "message": "Nom de voix requis"}

        nom_original = fichier.filename or "voix.webm"
        ext = Path(nom_original).suffix or ".wav"
        contenu = await fichier.read()
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(contenu)
            tmp_path = tmp.name

        try:
            resultat = await asyncio.to_thread(cloner_voix_via_web, nom, tmp_path, description)
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return resultat
    except Exception as e:
        return {"ok": False, "message": str(e)}


@app.get("/api/edition/voix-clonees")
async def api_edition_voix_clonees():
    """Liste les voix clonees."""
    try:
        from modules.edition.web_edition import lister_voix_clonees_via_web
        return {"voix": lister_voix_clonees_via_web()}
    except Exception as e:
        return {"voix": [], "erreur": str(e)}


@app.get("/api/edition/f5-references")
async def api_edition_f5_references():
    """Etat des références nécessaires aux voix F5 créoles."""
    try:
        from modules.tts.f5tts_engine import is_f5tts_available, f5tts_execution_readiness, lister_references_f5
        execution_ready, execution_message = f5tts_execution_readiness()
        return {"moteur_pret": is_f5tts_available(), "execution_ready": execution_ready,
                "execution_message": execution_message, "references": lister_references_f5()}
    except Exception as e:
        return {"moteur_pret": False, "references": [], "erreur": str(e)}


@app.post("/api/edition/f5-reference")
async def api_edition_f5_reference(fichier: UploadFile = File(...),
                                   voice_key: str = Form(""),
                                   reference_text: str = Form("")):
    """Importe une référence F5 : audio + transcription exacte obligatoire."""
    tmp_path = None
    try:
        import tempfile
        from modules.tts.f5tts_engine import enregistrer_reference_f5
        ext = Path(fichier.filename or "reference.webm").suffix or ".webm"
        contenu = await fichier.read()
        if not contenu or len(contenu) > 35 * 1024 * 1024:
            return {"ok": False, "message": "Fichier audio vide ou trop volumineux (maximum 35 Mo)"}
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(contenu)
            tmp_path = tmp.name
        resultat = await asyncio.to_thread(enregistrer_reference_f5, tmp_path, voice_key.strip(), reference_text)
        return {**resultat, "message": "Référence créole enregistrée et prête pour F5-TTS"}
    except Exception as e:
        return {"ok": False, "message": str(e)}
    finally:
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@app.get("/api/edition/voix")
async def api_edition_voix():
    """Liste toutes les voix TTS disponibles (XTTS, Edge, Piper, clones)."""
    try:
        from modules.tts.voix_config import VOIX_DISPONIBLES, CLONED_VOICES, VOIX_MAP_SHORTS
        voix = []
        for k, v in VOIX_DISPONIBLES.items():
            voix.append({"id": k, "label": v.get("label", k), "moteur": v.get("moteur", ""),
                         "language": v.get("language", "")})
        for cv in CLONED_VOICES:
            voix.append({"id": cv.get("key", ""), "label": cv.get("name", cv.get("key", "")),
                         "moteur": "xtts", "language": cv.get("language", "fr"), "clone": True})
        return {"voix": voix, "total": len(voix), "voix_shorts": list(VOIX_MAP_SHORTS.keys()),
                "defaut": _lire_config_tts_voix()}
    except Exception as e:
        return {"voix": [], "erreur": str(e)}


def _lire_config_tts_voix():
    """Voix TTS par defaut depuis config.json."""
    try:
        cfg = paths.lire_config()
        return str(cfg.get("tts_voix", "3"))
    except Exception:
        return "3"


# ---------------------------------------------------------------
# Mises a jour (git) — vérification / installation depuis le dashboard
# ---------------------------------------------------------------

@app.get("/api/updater/check")
async def api_updater_check():
    """API: vérifie si de nouveaux commits existent sur origin/master.

    Retourne toujours du JSON, jamais d'exception propagée (hors ligne → erreur="offline").
    """
    try:
        from modules.updater import verifier_maj, mettre_a_jour_derniere_verif
        resultat = verifier_maj()
        mettre_a_jour_derniere_verif()
        # Informations de configuration utiles à l'interface (config fusionnée)
        try:
            from core import paths
            cfg = paths.lire_config()
            resultat["verif_maj_auto"] = cfg.get("verif_maj_auto", True)
            resultat["intervalle_verif_maj_min"] = cfg.get("intervalle_verif_maj_min", 120)
            resultat["derniere_verif_maj"] = cfg.get("derniere_verif_maj", "")
        except Exception:
            pass
        return resultat
    except Exception as e:
        return {"disponible": False, "nb_commits": 0,
                "local_hash": "", "distant_hash": "", "erreur": str(e)}


@app.post("/api/updater/install")
async def api_updater_install():
    """API: installe les mises a jour disponibles (git pull --ff-only)."""
    try:
        from modules.updater import installer_maj
        return installer_maj()
    except Exception as e:
        return {"ok": False, "message": "Erreur pendant la mise a jour : " + str(e)}


if __name__ == "__main__":
    print("=== StudioIA-Next Web Dashboard ===")
    print("http://127.0.0.1:8080")
    uvicorn.run(app, host="127.0.0.1", port=8080)
