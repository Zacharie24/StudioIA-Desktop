# -*- coding: utf-8 -*-
"""
programmation.py — Programmation hebdomadaire YouTube autonome.

Genere et publie (programme a une heure choisie) une chaine de videos/shorts
sur la semaine, SANS s'arreter entre chaque video : quand une video est
uploadée, on passe au slot suivant jusqu'a remplir la periode demandee.

Usage:
    python modules/automation/programmation.py            # execute la boucle
    python modules/automation/programmation.py --dry-run  # affiche le planning seul

Detache du backend web (lance via subprocess CREATE_NO_WINDOW) : survit a la
fermeture du dashboard, pattern du driver _relance_video_longue.py.

Configuration (bloc "programmation" de config.json):
    jours             : nombre de jours a couvrir (1-2 semaine, etc.)
    shorts_par_jour   : nb de Shorts par jour (ex. 2-3)
    heures_publication: heures des Shorts (ex. ["08:00","18:00"])
    longs_par_semaine : nb de videos longues sur la periode (ex. 1-2)
    heure_long        : heure de publication des longues
    jour_long         : jour (1-base) du 1er long dans la periode
    source_sujets     : "auto" (content_planner + audit) ou "liste" (liste_sujets)
    liste_sujets      : sujets manuels si source == "liste"
    type_contenu      : "priere" | "storytelling" | "general" (Short)
    duree_short_sec   : duree d'un Short en secondes
    duree_long_min    : duree cible d'une video longue en minutes
    profil_id         : profil du planificateur (ex. "prayer")
"""

import argparse
import json
import os
import re
import sys
import subprocess
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from core import paths

LOGS_DIR = paths.LOGS_DIR
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "programmation.log"
STATE_FILE = LOGS_DIR / "programmation_state.json"
STOP_FLAG = LOGS_DIR / "programmation_stop.flag"

DEFAUTS = {
    "jours": 7,
    "shorts_par_jour": 2,
    "heures_publication": ["08:00", "18:00"],
    "longs_par_semaine": 1,
    "heure_long": "19:00",
    "jour_long": 3,
    "source_sujets": "auto",
    "liste_sujets": [],
    "type_contenu": "priere",
    "duree_short_sec": 60,
    "duree_long_min": 30,
    "profil_id": "prayer",
    # Voix stable par défaut pour les lots : Henri offre un timbre français
    # grave et évite de mélanger des voix différentes entre deux Shorts.
    "tts_voix_short": "3",
    "mode_visuel_short": "hf_images",
    "tts_voix_long": "3",
    # Si true, la programmation lit les commentaires YouTube et la priere
    # repond aux demandes/prieres des spectateurs (comment_analyzer).
    "utiliser_commentaires": True,
    "max_commentaires_par_slot": 4,
}


def log(msg):
    ligne = f"[PROGRAMMATION] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} - {msg}"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(ligne + "\n")
    except Exception:
        pass
    print(ligne, flush=True)


# ── Etat (resumable) ──────────────────────────────────────────────────────
def charger_etat():
    try:
        if STATE_FILE.exists():
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


def sauvegarder_etat(etat):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(etat, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"Etat: ecriture impossible: {e}")


def lire_programmation():
    cfg = paths.lire_config().get("programmation", {}) or {}
    merged = dict(DEFAUTS)
    merged.update(cfg)
    return merged


# ── Planning ──────────────────────────────────────────────────────────────
def construire_planning(cfg):
    """Construit la liste des slots (shorts + longs) sur la periode."""
    jours = int(cfg.get("jours", 7))
    shorts_par_jour = int(cfg.get("shorts_par_jour", 2))
    heures = [h for h in cfg.get("heures_publication", []) if str(h).strip()]
    if not heures:
        heures = ["09:00"]
    longs_par_semaine = int(cfg.get("longs_par_semaine", 1))
    heure_long = str(cfg.get("heure_long", "19:00"))
    jour_long = int(cfg.get("jour_long", 3))

    # Jours (index 0-based) portant une video longue
    if longs_par_semaine >= jours:
        jours_long = list(range(jours))
    elif longs_par_semaine <= 0:
        jours_long = []
    else:
        step = max(1, jours // longs_par_semaine)
        jours_long = []
        pos = jour_long - 1
        for _ in range(longs_par_semaine):
            if pos >= jours:
                break
            jours_long.append(pos)
            pos += step

    # Heures des Shorts : on cycle les heures configurees pour couvrir
    # shorts_par_jour (ex. 3 shorts / jour avec 2 heures -> 08:00, 18:00, 08:00).
    heures_shorts = (heures * (shorts_par_jour // len(heures) + 1))[:shorts_par_jour]

    debut = datetime.now().date() + timedelta(days=1)  # commence demain
    plan = []
    for j in range(jours):
        date_j = debut + timedelta(days=j)
        for h in heures_shorts:
            plan.append({
                "type": "short", "date": date_j.isoformat(), "heure": h,
                "statut": "en_attente", "sujet": "", "titre": "",
                "publish_at": None, "video_id": None, "erreur": "",
            })
        if j in jours_long:
            plan.append({
                "type": "long", "date": date_j.isoformat(), "heure": heure_long,
                "statut": "en_attente", "sujet": "", "titre": "",
                "publish_at": None, "video_id": None, "erreur": "",
            })
    return plan


def heure_publication(slot, maintenant=None):
    """Heure de publication du slot en ISO UTC (au moins 15 min dans le futur)."""
    maintenant = maintenant or datetime.now()
    try:
        slot_dt = datetime.fromisoformat(f'{slot["date"]}T{slot["heure"]}')
    except Exception:
        slot_dt = maintenant + timedelta(hours=1)
    if slot_dt <= maintenant:
        slot_dt = maintenant + timedelta(minutes=15)
        log(f"  Slot en retard — publication reportee a {slot_dt.isoformat()}")
    return slot_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Choix du sujet ────────────────────────────────────────────────────────
def choisir_sujet(cfg, plan, index, deja_utilises, titres_deja_utilises=None,
                  channel_settings=None):
    """Sujet du slot : liste manuelle ou suggestion IA (content_planner + audit)."""
    source = cfg.get("source_sujets", "auto")
    liste = [s.strip() for s in cfg.get("liste_sujets", []) if str(s).strip()]

    if source == "liste" and liste:
        # Pendant la periode, on reutilise la liste en boucle en evitant de
        # repeter le meme sujet deux slots de suite.
        for s in liste:
            if s not in deja_utilises:
                deja_utilises.add(s)
                return s, s
        deja_utilises.clear()
        s = liste[0]
        deja_utilises.add(s)
        return s, s

    try:
        from modules.automation.content_planner import suggerer_contenu
        suggestion = suggerer_contenu(
            profil_id=(channel_settings or {}).get("id") or cfg.get("profil_id", "prayer"),
            tendances=None,
            titres_exclus=list(titres_deja_utilises or []),
            channel_settings=channel_settings,
        )
        titre = suggestion.get("titre", "") or ""
        if not titre:
            raise ValueError("content_planner sans titre")
        sujet = suggestion.get("description") or titre
        log(f"  Sujet IA: {titre[:60]}")
        return sujet, titre
    except Exception as e:
        log(f"  content_planner indisponible ({e}) — sujet par defaut")
        # Même en panne de LLM, ne publie jamais le même titre générique.
        # Le planificateur de contenu crée un titre de secours distinct.
        from modules.automation.content_planner import _finaliser_suggestion_titre, _mots_gagnants_audit
        fallback = _finaliser_suggestion_titre(
            {"titre": "", "description": "Prière chrétienne", "mots_cles": []},
            cfg.get("type_contenu", "priere"), _mots_gagnants_audit(), list(titres_deja_utilises or []),
        )
        return fallback["titre"], fallback["titre"]


# ── Commentaires des spectateurs ─────────────────────────────────────────
def charger_contexte_commentaires(cfg, force=False, expected_channel_id=""):
    """
    Charge les prieres/besoins ecrits par les spectateurs dans les commentaires
    YouTube (comment_analyzer). Le resultat sert a orienter la priere du slot.

    - Si l'analyse sauvegardee date de moins de ~3h et force=False, on la relit
      (pas de re-appel API a chaque slot).
    - Sinon on relance une analyse complete (collecte + synthese IA) et on
      garde le contexte en memoire pour les slots suivants.

    Returns:
        str: texte des commentaires a integrer ("" si desactive / indisponible)
    """
    if not cfg.get("utiliser_commentaires", True):
        return ""
    max_car = int(cfg.get("max_commentaires_par_slot", 4)) * 300

    try:
        from modules.youtube_analyzer.comment_analyzer import (
            analyser_comments_chaine, lire_derniere_analyse,
        )
    except Exception as e:
        log(f"Commentaires: import impossible ({e})")
        return ""

    # Analyse recente en cache ?
    analyse = lire_derniere_analyse()
    date_ok = False
    if analyse and analyse.get("date_analyse"):
        try:
            from datetime import datetime as _dt
            d = _dt.fromisoformat(analyse["date_analyse"])
            date_ok = (datetime.now() - d).total_seconds() < 3 * 3600
        except Exception:
            date_ok = False
    if not force and analyse:
        # La programmation ne doit jamais rester immobile avant le premier
        # rendu à cause d'une API YouTube ou d'Ollama lent. Une analyse même
        # ancienne reste un contexte utile; son rafraîchissement est fait par
        # la page Audit, pas sur le chemin critique de publication.
        if date_ok:
            log(f"Commentaires: analyse recente relue ({analyse.get('nb_commentaires', 0)} c.)")
        else:
            log(f"Commentaires: analyse précédente réutilisée ({analyse.get('nb_commentaires', 0)} c.)")
    else:
        try:
            r = analyser_comments_chaine(channel_id=expected_channel_id or None)
            if r.get("ok"):
                log(f"Commentaires: analyse a jour ({r.get('nb_commentaires', 0)} commentaires)")
            else:
                log(f"Commentaires: analyse impossible ({r.get('erreur', '?')})")
                if not analyse:
                    return ""
        except Exception as e:
            log(f"Commentaires: erreur analyse ({e})")
            if not analyse:
                return ""
        analyse = lire_derniere_analyse()

    if not analyse:
        return ""

    # Construire un contexte éditorial agrégé. Les identités et messages bruts
    # des spectateurs restent dans le rapport d'audit et ne sont jamais remis
    # tels quels à l'IA qui écrit une nouvelle vidéo.
    analyzed_channel = str(
        (analyse.get("chaine_cible") or {}).get("channel_id")
        or analyse.get("channel_id")
        or ""
    ).strip()
    if expected_channel_id and analyzed_channel != str(expected_channel_id).strip():
        log("Commentaires: analyse d'une autre chaîne ignorée pour ce profil.")
        return ""

    a = analyse.get("analyse", {}) or {}
    lignes = ["Tendances anonymisées issues des commentaires :"]
    besoins = a.get("besoins", [])[:5]
    if besoins:
        lignes.append("Besoins detectes: " +
                      ", ".join(f"{b['theme']} ({b['nb']})" for b in besoins))
    # Ne pas transmettre les mots bruts ni le résumé libre : ils peuvent
    # contenir un prénom, une citation ou une situation reconnaissable.
    return "\n".join(lignes)[:max_car]


# ── Generation Short (non interactive) ───────────────────────────────────
def generer_un_short(cfg, sujet, titre=None, contexte_commentaires="", batch_path=""):
    """Genere UN short de bout en bout. Retourne dict ou None.
    contexte_commentaires : prieres/besoins des spectateurs a integrer."""
    try:
        from modules.shorts.generate_shorts import (
            generer_script_short, generer_audio_short, generer_srt_for_short,
            choisir_medias_short, creer_video_short, generer_thumbnail_short,
            nettoyer_intro_ia,
        )
    except Exception as e:
        log(f"Short: import generate_shorts impossible: {e}")
        return None

    type_contenu = cfg.get("type_contenu", "priere")
    # La programmation planifiée doit respecter le profil stocké dans sa
    # configuration. L'ancienne valeur forcée ``fr`` produisait des Shorts
    # français pour une chaîne anglaise.
    langue = str(cfg.get("langue") or cfg.get("channel_language") or "fr").lower()
    langue = "ht" if langue.startswith("ht") else "en" if langue.startswith("en") else "fr"
    duree_sec = int(cfg.get("duree_short_sec", 60))
    voix = str(cfg.get("tts_voix_short", "3"))

    titre_s = titre or sujet
    if not titre_s.strip():
        return None
    # Un lot de programmation contient tous ses Shorts. Le sous-dossier porte
    # le titre YouTube, donc il reste identifiable après publication.
    racine = Path(batch_path) if batch_path else paths.PROJECTS_DIR
    nom_safe = re.sub(r"[^a-z0-9_]", "_", titre_s.lower())[:55].strip("_") or "short"
    shorts_id = f"short_{nom_safe}"
    shorts_path = racine / shorts_id
    shorts_path.mkdir(parents=True, exist_ok=True)
    (shorts_path / "scripts").mkdir(exist_ok=True)
    (shorts_path / "audio").mkdir(exist_ok=True)
    (shorts_path / "export" / "shorts").mkdir(parents=True, exist_ok=True)
    (shorts_path / "thumbnails").mkdir(exist_ok=True)

    cfg_short = {
        "assets_path": str(paths.ASSETS_DIR),
        "projects_path": str(paths.PROJECTS_DIR),
        "music_volume": paths.lire_config().get("music_volume", 0.15),
    }

    nom_safe_titre = re.sub(r"[^a-z0-9_]", "_", titre_s.lower())[:30]
    video_path = str(shorts_path / "export" / "shorts" / f"short_01_{nom_safe_titre}.mp4")
    thumb_path = str(shorts_path / "thumbnails" / "short_01.png")

    # 1. Script
    log(f"Short: script '{titre_s[:50]}'...")
    script = generer_script_short(titre_s, sujet, type_contenu, langue, duree_sec,
                                  contexte_commentaires=contexte_commentaires)
    script = nettoyer_intro_ia(script)
    if not script.strip():
        log("Short: script vide")
        return None
    with open(shorts_path / "scripts" / "short_01.txt", "w", encoding="utf-8") as f:
        f.write(script)

    # 2. Audio
    log("Short: audio...")
    audio_path = str(shorts_path / "audio" / "short_01.wav")
    if not generer_audio_short(script, audio_path, langue, voix):
        log("Short: echec audio")
        return None

    # 3. SRT
    generer_srt_for_short(audio_path, script, audio_path.replace(".wav", ".srt"))

    # 4. Plusieurs visuels reliés au texte + mouvements et fondus au montage.
    visual_mode = str(cfg.get("mode_visuel_short") or "hf_images")
    images = choisir_medias_short(f"{titre_s}. {script[:420]}", langue, visual_mode, shorts_path)
    if not images:
        log("Short: aucun visuel")
        return None

    # 5. Video
    log("Short: montage video...")
    ok_video = creer_video_short(audio_path, images, video_path, titre_s, cfg_short,
                                 shorts_path=str(shorts_path), langue=langue,
                                 duree_sec=duree_sec)
    if not ok_video or not os.path.exists(video_path):
        log("Short: echec video")
        return None

    # 6. Thumbnail
    generer_thumbnail_short(titre_s, thumb_path)

    return {"video": video_path, "titre": titre_s, "script": script,
            "thumbnail": thumb_path, "projet": str(shorts_path)}


# ── Generation video longue ──────────────────────────────────────────────
def generer_un_long(cfg, sujet, titre=None, contexte_commentaires=""):
    """Cree un projet, genere script + video complete. Retourne dict ou None.
    contexte_commentaires : texte des prieres/besoins des spectateurs injecte
    dans les directives du projet (generate_script les respecte)."""
    try:
        from modules.automation.pipeline import PipelineAutomation
    except Exception as e:
        log(f"Long: import pipeline impossible: {e}")
        return None

    type_contenu = cfg.get("type_contenu", "priere")
    duree_long_min = int(cfg.get("duree_long_min", 30))

    pipeline = PipelineAutomation()
    pipeline.config["tts_voix"] = str(cfg.get("tts_voix_long", "3"))

    # Directives : adapter le sujet et le ton aux tendances agrégées, sans
    # faire parler la vidéo au nom d'un abonné ni citer de personne.
    directives = None
    if contexte_commentaires and str(contexte_commentaires).strip():
        directives = {
            "texte": ("Adapte naturellement la prière aux besoins spirituels "
                      "agrégés de l'audience, sans citer de commentaire, de nom "
                      "ni de situation personnelle identifiable.\n" +
                      str(contexte_commentaires).strip()[:1200]),
        }
        log(f"Long: directives commentaires ({len(str(contexte_commentaires))} car.)")

    suggestion = {
        "titre": titre or sujet,
        "description": sujet,
        "type": type_contenu,
        "duree_recommandee_minutes": duree_long_min,
        "mots_cles": ["priere", "chretien"],
        "directives": directives,
    }
    projet_nom = pipeline._creer_projet(suggestion)
    if not projet_nom:
        log("Long: creation projet impossible")
        return None
    projet_path = str(paths.PROJECTS_DIR / projet_nom)
    log(f"Long: projet {projet_nom}")

    # Script (generate_script + filter_text), pattern du driver de reprise
    from modules.brain.generate_script import main as generate_main
    from modules.brain.filter_text import main as filter_main
    old_argv = sys.argv
    sys.argv = ["generate_script.py", projet_path]
    try:
        generate_main()
    finally:
        sys.argv = old_argv
    sys.argv = ["filter_text.py", projet_path]
    try:
        filter_main()
    finally:
        sys.argv = old_argv

    # Video complete (audio + musique + images + montage + vignette)
    pipeline.resultat["projet_creer"] = projet_nom
    pipeline.phase_video(projet_nom)
    video = pipeline.resultat.get("fichier_video") or ""
    if not video or not os.path.exists(video):
        log(f"Long: video absente pour {projet_nom}")
        return None

    return {"video": video, "titre": suggestion["titre"],
            "projet": str(paths.PROJECTS_DIR / projet_nom),
            "thumbnail": pipeline.resultat.get("fichier_thumbnail", "")}


# ── Upload programme ─────────────────────────────────────────────────────
def uploader_video(chemin_video, titre, description, tags, publish_at, chemin_thumbnail="", account_id=""):
    """Upload avec publication programmee (publish_at ISO). Retourne dict."""
    try:
        from modules.youtube_analyzer.youtube_upload import upload_video, statut_auth
    except Exception as e:
        return {"ok": False, "erreur": f"import youtube_upload: {e}"}

    st = statut_auth(account_id)
    if not st.get("configured"):
        return {"ok": False, "erreur": f"OAuth non configure: {st.get('message', '?')}"}

    log(f"Upload programme a {publish_at}")
    return upload_video(
        chemin_video=chemin_video,
        titre=titre,
        description=description[:4900],
        categorie="22",
        privacy_status="private",
        tags=tags,
        publish_at=publish_at,
        chemin_thumbnail=chemin_thumbnail or None,
        account_id=account_id,
    )


def _demandes_priere_disponibles(account_id="", expected_channel_id=""):
    """Demandes identifiées par l'audit, sans exposer leur texte privé au script."""
    try:
        from modules.youtube_analyzer.comment_analyzer import lire_derniere_analyse
        from modules.youtube_analyzer.comment_reply_scheduler import queued_or_sent_comment_ids, was_replied
        latest = lire_derniere_analyse() or {}
        analyzed_channel = (latest.get("chaine_cible") or {}).get("channel_id", "")
        if expected_channel_id and str(expected_channel_id) != str(analyzed_channel or ""):
            log("Demandes ignorées: le dernier audit appartient à une autre chaîne YouTube.")
            return []
        requests = (latest.get("analyse") or {}).get("demandes_priere", [])
        used = queued_or_sent_comment_ids(account_id)
        output, seen = [], set()
        for item in requests:
            comment_id = str(item.get("comment_id") or "").strip()
            if (not comment_id or comment_id in used or comment_id in seen
                    or was_replied(account_id, comment_id)):
                continue
            seen.add(comment_id)
            themes = item.get("themes") or []
            if isinstance(themes, str):
                themes = [themes]
            themes = [str(theme).strip()[:50] for theme in themes if str(theme).strip()][:3]
            output.append({"comment_id": comment_id, "themes": themes,
                           "date": str(item.get("date") or "")})
        output.sort(key=lambda item: item.get("date", ""), reverse=True)
        return output
    except Exception as exc:
        log(f"Demandes de priere non disponibles: {exc}")
        return []


def _affecter_demandes_priere(plan, demandes, maximum=2):
    """Assign up to two distinct real prayer requests to pending Short slots."""
    assigned_ids = {str((slot.get("prayer_request") or {}).get("comment_id"))
                    for slot in plan if slot.get("prayer_request")}
    candidates = [item for item in demandes
                  if item.get("comment_id") and str(item["comment_id"]) not in assigned_ids]
    assigned_count = sum(1 for slot in plan if slot.get("type") == "short" and slot.get("prayer_request"))
    target_count = min(maximum, assigned_count + len(candidates))
    for slot in plan:
        if assigned_count >= target_count:
            break
        if slot.get("type") != "short" or slot.get("statut") == "fait" or slot.get("prayer_request"):
            continue
        if not candidates:
            break
        slot["prayer_request"] = candidates.pop(0)
        assigned_count += 1
    return assigned_count


# ── Boucle principale ────────────────────────────────────────────────────
def executer(cfg):
    log("=== PROGRAMMATION HEBDOMADAIRE ===")
    etat = charger_etat()
    if not etat or not etat.get("plan"):
        plan = construire_planning(cfg)
        etat = {"actif": True, "demarre_le": datetime.now().isoformat(),
                "plan": plan, "index": 0}
    else:
        plan = etat["plan"]
        etat["actif"] = True
    batch_path = Path(etat.get("batch_path") or (paths.PROJECTS_DIR / f"lot_youtube_{datetime.now().strftime('%Y%m%d_%H%M%S')}")).resolve()
    batch_path.mkdir(parents=True, exist_ok=True)
    etat["batch_path"] = str(batch_path)
    sauvegarder_etat(etat)

    deja_utilises = set()
    # Inclut aussi les titres d'un planning repris afin qu'une relance ne
    # recrée pas une publication déjà préparée avant une interruption.
    titres_utilises = {str(slot.get("titre", "")).strip() for slot in plan if str(slot.get("titre", "")).strip()}
    idx = int(etat.get("index", 0))
    total = len(plan)
    log(f"Planning: {total} slot(s) sur {cfg.get('jours')} jour(s)")

    # Résoudre le compte depuis le profil capturé par ce plan, jamais depuis
    # le compte global susceptible d'avoir changé pendant la génération.
    account_id = "default"
    channel = {}
    try:
        from core.channels.context import active_channel
        channel = active_channel(str(cfg.get("profil_id") or ""))
        account_id = str(channel.get("youtube_account_id") or "default")
    except Exception:
        pass

    # Contexte commentaires : charge au debut (analyse fraiche) puis reuse.
    contexte_comments = charger_contexte_commentaires(
        cfg, force=False, expected_channel_id=str(channel.get("youtube_channel_id") or "")
    )
    # Réserver au maximum deux Shorts à des demandes réelles, si l'audit en
    # fournit assez. La réservation est sauvegardée pour rester stable après
    # arrêt/reprise du job et empêche de réutiliser la même demande.
    try:
        requests = _demandes_priere_disponibles(account_id, str(channel.get("youtube_channel_id") or ""))
        assigned_count = _affecter_demandes_priere(plan, requests, maximum=2)
        sauvegarder_etat(etat)
        if assigned_count:
            log(f"Demandes de prière affectées à {assigned_count} Short(s); identités exclues du script.")
    except Exception as exc:
        log(f"Affectation des demandes de prière ignorée: {exc}")

    try:
        while idx < total:
            if STOP_FLAG.exists():
                log("ARRET demande (fichier stop) — fin de boucle.")
                break
            slot = plan[idx]
            if slot.get("statut") == "fait":
                idx += 1
                etat["index"] = idx
                sauvegarder_etat(etat)
                continue

            log(f"Slot {idx + 1}/{total} [{slot['type']}] {slot['date']} {slot['heure']}")
            prayer_request = slot.get("prayer_request") if slot.get("type") == "short" else None
            if prayer_request:
                themes = prayer_request.get("themes") or []
                theme = ", ".join(str(value).strip() for value in themes[:2] if str(value).strip()) or "paix et réconfort"
                # Le thème et le titre restent choisis selon l'audit et le plan
                # de la chaîne. La demande attribuée sert à rendre la prière
                # plus pertinente pour tous les spectateurs concernés; elle ne
                # crée jamais un Short au nom ou à l'intention exclusive d'une
                # personne. Le commentaire-cible reste uniquement une donnée
                # de suivi pour lui envoyer le lien après publication.
                sujet, titre = choisir_sujet(cfg, plan, idx, deja_utilises, titres_utilises, channel)
                request_context = (
                    f"Besoin partagé repéré dans une demande de prière : {theme}. "
                    "Intègre naturellement ce besoin dans la prière générale déjà définie par son titre. "
                    "Adresse la prière à Dieu pour toutes les personnes de l'audience qui traversent une situation semblable. "
                    "Ne change pas le sujet en prière nominative, ne t'adresse pas au demandeur, "
                    "et n'inclus aucun nom, pseudo, citation exacte ni détail privé."
                )
            else:
                sujet, titre = choisir_sujet(cfg, plan, idx, deja_utilises, titres_utilises, channel)
                request_context = contexte_comments
            slot["sujet"] = sujet
            slot["titre"] = titre
            titres_utilises.add(titre)
            sauvegarder_etat(etat)

            publish_at = heure_publication(slot)
            try:
                if slot["type"] == "short":
                    res = generer_un_short(cfg, sujet, titre,
                                           contexte_commentaires=request_context,
                                           batch_path=str(batch_path))
                else:
                    res = generer_un_long(cfg, sujet, titre,
                                          contexte_commentaires=contexte_comments)
                if not res:
                    raise RuntimeError("generation sans resultat")
                slot["projet"] = res.get("projet", "")
                # Conserver les chemins du lot avant l'upload : une miniature
                # peut etre reprise seule si YouTube accepte la video mais
                # refuse temporairement thumbnails.set.
                slot["video"] = res.get("video", "")
                slot["thumbnail"] = res.get("thumbnail", "")
                slot["thumbnail_ok"] = None
                sauvegarder_etat(etat)

                tags = ["priere", "chretien", "foi"] if cfg.get("type_contenu") == "priere" else []
                description = res.get("script") or sujet

                # Upload with retry for transient network errors
                upload_max_retries = 3
                for upload_attempt in range(1, upload_max_retries + 1):
                    up = uploader_video(res["video"], res["titre"], description, tags, publish_at,
                                        res.get("thumbnail", ""), account_id=account_id)
                    if up.get("ok"):
                        break
                    err = up.get("erreur", "?")
                    # Check if error is transient (network timeout, DNS, etc.)
                    is_transient = any(x in str(err).lower() for x in [
                        "10060", "timeout", "connection", "dns", "unreachable",
                        "timed out", "reset", "refused", "network"
                    ])
                    if not is_transient or upload_attempt == upload_max_retries:
                        raise RuntimeError(f"upload: {err}")
                    log(f"Upload transient error (tentative {upload_attempt}/{upload_max_retries}): {err}. Retry in 10s...")
                    time.sleep(10)

                if not up.get("ok"):
                    raise RuntimeError(f"upload: {up.get('erreur', '?')}")

                slot["statut"] = "fait"
                slot["video_id"] = up.get("video_id")
                slot["thumbnail_ok"] = up.get("thumbnail_ok", True)
                slot["thumbnail_error"] = up.get("thumbnail_error", "")
                slot["publish_at"] = publish_at
                if prayer_request and up.get("video_id"):
                    try:
                        from modules.youtube_analyzer.comment_reply_scheduler import enqueue_reply, generate_reply
                        reply_language = str(cfg.get("langue") or cfg.get("channel_language") or "fr").lower()
                        reply_language = "ht" if reply_language.startswith("ht") else "en" if reply_language.startswith("en") else "fr"
                        reply = generate_reply(reply_language, res["titre"],
                                               f"https://youtu.be/{up['video_id']}")
                        queued = enqueue_reply(
                            account_id=account_id, target_video_id=str(up["video_id"]),
                            target_title=res["titre"], not_before=publish_at,
                            source_comment_id=str(prayer_request.get("comment_id") or ""),
                            language=reply_language, reply_text=reply,
                            source="automation_prayer_request",
                        )
                        slot["reply_job_id"] = queued.get("job_id", "")
                        slot["reply_status"] = queued.get("status", "error")
                        slot["reply_error"] = queued.get("error", "")
                        sauvegarder_etat(etat)
                    except Exception as reply_error:
                        slot["reply_status"] = "error"
                        slot["reply_error"] = str(reply_error)[:300]
                        sauvegarder_etat(etat)
                log(f"slot OK [{slot['type']}] {res['titre'][:50]} -> "
                    f"https://youtu.be/{up.get('video_id')} publie {publish_at}")
                if slot["thumbnail_ok"] is False:
                    log(f"slot {idx + 1}: video publiee mais miniature a reprendre: "
                        f"{slot.get('thumbnail_error', '?')}")
            except Exception as e:
                slot["statut"] = "erreur"
                slot["erreur"] = str(e)[:300]
                log(f"ERREUR slot {idx + 1}: {e}")

            idx += 1
            etat["index"] = idx
            sauvegarder_etat(etat)
    except Exception as e:
        log(f"ERREUR globale: {traceback.format_exc()}")

    etat["actif"] = False
    sauvegarder_etat(etat)
    if STOP_FLAG.exists():
        try:
            STOP_FLAG.unlink()
        except OSError:
            pass
    log("TERMINE: programmation hebdomadaire finie")


def dry_run(cfg):
    print("=== DRY RUN — planning programme ===")
    print(json.dumps(cfg, ensure_ascii=False, indent=2))
    plan = construire_planning(cfg)
    print(f"\n{len(plan)} slot(s) sur {cfg.get('jours')} jour(s) :\n")
    for i, s in enumerate(plan, 1):
        pub = heure_publication(s)
        print(f"  {i:>2}. [{s['type']:<5}] {s['date']} {s['heure']} -> publie {pub}")


# ─── Mode slot unique (pour scheduler nocturne) ──────────────────────────────
def run_single_slot(cfg: dict, slot_type: str, sujet: str, titre: str,
                    projet_id: str = "", publish_at: str = "",
                    export_dest: str = "", intro_mode: str = "ai_generated",
                    intro_selected_id: str = "", intro_context: list = None) -> dict:
    """
    Exécute UN SEUL slot de génération (short ou long).
    Utilisé par le scheduler nocturne pour traiter la queue.

    Args:
        cfg: Config programmation (depuis lire_programmation())
        slot_type: "short" ou "long"
        sujet: Sujet du contenu
        titre: Titre de la vidéo
        projet_id: ID projet existant (optionnel, sinon crée nouveau)
        publish_at: ISO UTC pour upload programmé
        export_dest: Destination export custom
        intro_mode: "human_selected" | "ai_generated" | "none"
        intro_selected_id: ID intro librairie si human_selected
        intro_context: Liste contextes pour intro

    Returns:
        dict: {"ok": bool, "video": str, "video_id": str, "projet": str, "erreur": str}
    """
    log(f"=== SLOT UNIQUE [{slot_type}] {titre[:60]} ===")

    # Contexte commentaires (analyse fraîche)
    contexte_comments = charger_contexte_commentaires(cfg, force=True)

    # Heure publication
    slot = {"type": slot_type, "date": datetime.now().date().isoformat(),
            "heure": "00:00", "publish_at": publish_at}
    pub_at = publish_at or heure_publication(slot)

    try:
        if slot_type == "short":
            res = generer_un_short(cfg, sujet, titre, contexte_comments)
        else:
            res = generer_un_long(cfg, sujet, titre, contexte_comments)

        if not res:
            raise RuntimeError("generation sans resultat")

        # Export custom si demandé
        if export_dest:
            try:
                import shutil
                src = Path(res["video"])
                dest_dir = Path(export_dest)
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / src.name
                shutil.copy2(src, dest)
                res["video"] = str(dest)
                log(f"  Vidéo copiée vers export custom: {dest}")
            except Exception as e:
                log(f"  Export custom échoué: {e}")

        # Upload programmé avec retry pour erreurs réseau transitoires
        tags = ["priere", "chretien", "foi"] if cfg.get("type_contenu") == "priere" else []
        description = res.get("script") or sujet

        upload_max_retries = 3
        for upload_attempt in range(1, upload_max_retries + 1):
            up = uploader_video(res["video"], res["titre"], description, tags, pub_at,
                                res.get("thumbnail", ""))
            if up.get("ok"):
                break
            err = up.get("erreur", "?")
            is_transient = any(x in str(err).lower() for x in [
                "10060", "timeout", "connection", "dns", "unreachable",
                "timed out", "reset", "refused", "network"
            ])
            if not is_transient or upload_attempt == upload_max_retries:
                raise RuntimeError(f"upload: {err}")
            log(f"Upload transient error (tentative {upload_attempt}/{upload_max_retries}): {err}. Retry in 10s...")
            time.sleep(10)

        if not up.get("ok"):
            raise RuntimeError(f"upload: {up.get('erreur', '?')}")

        log(f"Slot OK [{slot_type}] {res['titre'][:50]} -> "
            f"https://youtu.be/{up.get('video_id')} publie {pub_at}")

        return {
            "ok": True,
            "video": res["video"],
            "video_id": up.get("video_id"),
            "projet": res.get("projet", ""),
            "thumbnail": res.get("thumbnail", ""),
            "publish_at": pub_at,
            "erreur": ""
        }

    except Exception as e:
        log(f"ERREUR slot unique: {e}")
        return {
            "ok": False,
            "video": "",
            "video_id": "",
            "projet": "",
            "thumbnail": "",
            "publish_at": pub_at,
            "erreur": str(e)[:300]
        }


def main():
    parser = argparse.ArgumentParser(description="Programmation hebdomadaire YouTube")
    parser.add_argument("--dry-run", action="store_true", help="Afficher le planning sans exécuter")
    parser.add_argument("--run-slot", action="store_true", help="Exécuter un seul slot (mode scheduler)")
    parser.add_argument("--slot-type", choices=["short", "long"], help="Type de slot")
    parser.add_argument("--sujet", default="", help="Sujet du contenu")
    parser.add_argument("--titre", default="", help="Titre de la vidéo")
    parser.add_argument("--projet-id", default="", help="ID projet existant")
    parser.add_argument("--publish-at", default="", help="ISO UTC publication programmée")
    parser.add_argument("--export-dest", default="", help="Destination export custom")
    parser.add_argument("--intro-mode", choices=["human_selected", "ai_generated", "none"],
                        default="ai_generated", help="Mode intro")
    parser.add_argument("--intro-id", default="", help="ID intro librairie (human_selected)")
    parser.add_argument("--intro-context", default="", help="Contextes intro (JSON)")
    args = parser.parse_args()

    cfg = lire_programmation()

    if args.dry_run:
        dry_run(cfg)
        return 0

    if args.run_slot:
        if not args.slot_type:
            log("ERREUR: --slot-type requis (short|long)")
            return 1
        if not args.sujet:
            log("ERREUR: --sujet requis")
            return 1
        if not args.titre:
            log("ERREUR: --titre requis")
            return 1

        intro_context = []
        if args.intro_context:
            try:
                intro_context = json.loads(args.intro_context)
            except Exception:
                pass

        res = run_single_slot(
            cfg=cfg,
            slot_type=args.slot_type,
            sujet=args.sujet,
            titre=args.titre,
            projet_id=args.projet_id,
            publish_at=args.publish_at,
            export_dest=args.export_dest,
            intro_mode=args.intro_mode,
            intro_selected_id=args.intro_id,
            intro_context=intro_context,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    executer(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
