# -*- coding: utf-8 -*-
"""
comment_analyzer.py — Analyse des commentaires YouTube

Collecte les commentaires des videos d'une chaine (API key, publique),
en extrait :
- les THEMES et besoins (requetes de priere, sujets qui touchent)
- les PRIERES ecrites par les spectateurs dans les commentaires
- les mots/expressions recurrents qui montrent ce qui touche les gens
- les commentateurs actifs (noms pouvant etre cites dans une video)

Le resultat est sauvegarde dans data/audits/comments_analysis.json
et sert a orienter la production (content_planner) et les directives
(tache 37 : citer des gens des commentaires).
"""

import json
import re
import sys
import requests
from modules.network import get as http_get
from pathlib import Path
from datetime import datetime
from collections import Counter, defaultdict

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

# Isolement des chemins (Phase 9) : DATA_DIR en mode installe, repli racine.
try:
    from core.paths import DATA_DIR, lire_config as _lire_config_centrale
    CONFIG_PATH = DATA_DIR / "config.json"
    ANALYSIS_DIR = DATA_DIR / "data" / "audits"
except Exception:
    _lire_config_centrale = None
    CONFIG_PATH = Path(__file__).parent.parent.parent / "config.json"
    ANALYSIS_DIR = Path(__file__).parent.parent.parent / "data" / "audits"
ANALYSIS_FILE = ANALYSIS_DIR / "comments_analysis.json"
# Archive local de collecte. Il est volontairement distinct du rapport résumé :
# il permet de reprendre une collecte longue et d'afficher les commentaires les
# plus anciens sans gonfler le JSON utilisé par la génération de contenu.
ARCHIVE_FILE = ANALYSIS_DIR / "comments_archive.json"

# Mots/expressions qui signalent une priere ecrite ou une demande
PATRON_PRIERE = re.compile(
    r"\b(prie(?:r|s|z)?|priere|amen|seigneur|pere|mon dieu|jesus|christ|"
    r"benediction|gueris|protege|delivre|repose|merci mon dieu|"
    r"protège|bénis|bénissez|pardon|foi|gloire|loue|louange)\b",
    re.IGNORECASE,
)

# Une bénédiction ou un « Amen » n'est pas automatiquement une demande
# personnelle. Ce motif permet de restituer exactement la demande formulée.
PATRON_DEMANDE_PRIERE = re.compile(
    r"\b(pri(?:e|è)re\s+(?:pour|de)|priez\s+(?:pour|s'il)|prie[rz]?\s+(?:pour|s'il)|"
    r"merci\s+de\s+prier|besoin\s+de\s+pri(?:e|è)re|"
    r"portez?[\s\-]moi\s+dans\s+vos\s+pri(?:e|è)res|interc[eé]dez?\s+pour)\b",
    re.IGNORECASE,
)

MOTS_BESOINS = {
    "guerison": ["gueris", "guerir", "guerison", "maladie", "douleur", "sante", "malade", "tumeur", "cancer", "infirmite", "souffre"],
    "protection": ["protege", "protection", "protège", "garde", "securite", "danger", "ennemi"],
    "repos": ["repos", "dormir", "sommeil", "insomnie", "anxiete", "angoisse", "stress", "nuit"],
    "travail": ["travail", "emploi", "travail", "boulot", "chomage", "carriere", "projet"],
    "famille": ["famille", "enfants", "epouse", "mari", "couple", "mariage", "maison", "mere", "pere"],
    "finances": ["argent", "finance", "dette", "richesse", "prosperite", "travail"],
    "foi": ["foi", "croire", "croyance", "esprit", "ame", "confiance", "abandon"],
    "reconnaissance": ["merci", "grace", "reconnaissance", "remercie", "action de grace"],
}

_COMMENT_INTENTS = (
    ("demande_priere", re.compile(r"\b(priez? pour|prière pour|besoin de prière|intercédez pour|pray for me|please pray)\b", re.I)),
    ("temoignage", re.compile(r"\b(je témoigne|je temoigne|mon témoignage|mon temoignage|Dieu m'a guéri|Dieu m’a guéri|God healed|my testimony)\b", re.I)),
    ("remerciement", re.compile(r"\b(merci|je remercie|thank you|thanks|grateful|reconnaissant)\b", re.I)),
    ("question", re.compile(r"\?|\b(comment|pourquoi|est-ce que|how|why|what)\b", re.I)),
    ("suggestion", re.compile(r"\b(sujet|parlez de|faites une vidéo|propose|suggest|topic|please make)\b", re.I)),
)

TITRES = ["PRIERES", "THEMES", "BESOINS", "COMMENTATEURS", "ANALYSE"]


def log(msg):
    print(f"[COMMENTS] {msg}")


def _lire_config():
    if _lire_config_centrale:
        return _lire_config_centrale()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _api_key():
    config = _lire_config()
    return config.get("youtube_api_key") or None


def _chaine_cible():
    """Chaîne visée par l'audit.

    Le profil Zach Prod actif est la source de vérité. ``chaine_cible`` est
    conservé seulement comme compatibilité avec les anciens projets : sans
    cette priorité, un ancien audit (par exemple Unspoken) pouvait continuer
    à être analysé alors que l'utilisateur travaillait sur une autre chaîne.
    """
    try:
        from core.channels import get_channel_manager
        active = get_channel_manager().default() or {}
        channel_id = str(active.get("youtube_channel_id") or "").strip()
        if channel_id:
            return {
                "channel_id": channel_id,
                "profile_id": str(active.get("id") or ""),
                "profile_name": str(active.get("name") or ""),
            }
    except Exception:
        pass
    config = _lire_config()
    return config.get("chaine_cible") or {}


# ---------------------------------------------------------------
# Collecte brute (API key, commentThreads.list)
# ---------------------------------------------------------------

def _ecrire_json_atomique(path, data):
    """Ecrit un JSON critique sans jamais laisser de fichier tronqué."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporaire = path.with_suffix(path.suffix + ".tmp")
    with open(temporaire, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        try:
            import os
            os.fsync(handle.fileno())
        except OSError:
            pass
    temporaire.replace(path)


def _lire_archive(channel_id):
    """Archive valable pour cette chaîne, ou une nouvelle base de reprise."""
    base = {
        "version": 1, "channel_id": channel_id, "status": "collecting",
        "video_ids": [], "completed_video_ids": [], "comments": [],
        "updated_at": datetime.now().isoformat(),
    }
    try:
        archive = json.loads(ARCHIVE_FILE.read_text(encoding="utf-8"))
        if archive.get("channel_id") == channel_id and isinstance(archive.get("comments"), list):
            archive.setdefault("video_ids", [])
            archive.setdefault("completed_video_ids", [])
            return archive
    except (OSError, json.JSONDecodeError):
        pass
    return base


def _playlist_imports(channel_id):
    """Identifie la playlist officielle « uploads » de la chaîne."""
    cle = _api_key()
    if not cle:
        return None
    try:
        r = http_get("https://www.googleapis.com/youtube/v3/channels", params={
            "part": "contentDetails", "id": channel_id, "key": cle
        }, timeout=20)
        if r.status_code != 200:
            log(f"Chaîne YouTube inaccessible ({r.status_code})")
            return None
        items = r.json().get("items", [])
        return (items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
                if items else None)
    except Exception as e:
        log(f"Erreur playlist uploads: {e}")
        return None


def _vider_video_ids(channel_id, max_videos=None, on_progress=None):
    """Tous les IDs publics de la chaîne, paginés depuis la playlist uploads."""
    cle = _api_key()
    playlist_id = _playlist_imports(channel_id)
    if not cle or not playlist_id:
        return []

    ids, page_token = [], None
    try:
        while True:
            params = {"part": "contentDetails", "playlistId": playlist_id,
                      "maxResults": 50, "key": cle}
            if page_token:
                params["pageToken"] = page_token
            r = http_get("https://www.googleapis.com/youtube/v3/playlistItems", params=params, timeout=25)
            if r.status_code != 200:
                log(f"Liste des vidéos inaccessible ({r.status_code})")
                break
            data = r.json()
            ids.extend(item.get("contentDetails", {}).get("videoId") for item in data.get("items", [])
                       if item.get("contentDetails", {}).get("videoId"))
            if on_progress:
                on_progress({"stage": "inventaire", "current": len(ids), "total": 0,
                             "message": f"Inventaire de l'historique — {len(ids)} vidéos trouvées"})
            if max_videos and len(ids) >= max_videos:
                return ids[:max_videos]
            page_token = data.get("nextPageToken")
            if not page_token:
                break
    except Exception as e:
        log(f"Erreur liste des vidéos: {e}")
    return ids


def _commentaires_dune_video(video_id, max_commentaires=None):
    """Tous les commentaires de premier niveau d'une vidéo, avec pagination."""
    cle = _api_key()
    if not cle:
        return []
    resultats = []
    try:
        page_token = None
        while True:
            params = {"part": "snippet", "videoId": video_id, "maxResults": 100,
                      "textFormat": "plainText", "key": cle}
            if page_token:
                params["pageToken"] = page_token
            r = http_get("https://www.googleapis.com/youtube/v3/commentThreads", params=params, timeout=25)
            if r.status_code != 200:
                # Les commentaires peuvent être désactivés sur une vidéo : ce
                # n'est pas une panne de l'archive et la vidéo est marquée lue.
                log(f"Commentaires {video_id} indisponibles ({r.status_code})")
                break
            data = r.json()
            for item in data.get("items", []):
                sn = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
                texte = sn.get("textDisplay", "").strip()
                if texte:
                    resultats.append({"comment_id": item.get("snippet", {}).get("topLevelComment", {}).get("id", ""),
                                      "author_channel_id": sn.get("authorChannelId", {}).get("value", ""),
                                      "auteur": sn.get("authorDisplayName", ""), "texte": texte,
                                      "likes": int(sn.get("likeCount", 0)),
                                      "date": sn.get("publishedAt", ""), "video_id": video_id})
            if max_commentaires and len(resultats) >= max_commentaires:
                return resultats[:max_commentaires]
            page_token = data.get("nextPageToken")
            if not page_token:
                break
    except Exception as e:
        log(f"Erreur commentaires {video_id}: {e}")
    return resultats


def recuperer_commentaires(channel_id=None, max_videos=None, max_par_video=None,
                           on_progress=None):
    """
    Collecte des commentaires publics de la chaine cible (ou OAuth).
    Retourne une liste de dicts commentaires.
    """
    if not channel_id:
        cible = _chaine_cible()
        channel_id = cible.get("channel_id")
    if not channel_id:
        # Fallback : identifier sa propre chaine via OAuth
        try:
            from modules.youtube_analyzer.channel_audit import identifier_ma_chaine
            ma = identifier_ma_chaine()
            if ma.get("ok"):
                channel_id = ma["channel_id"]
        except Exception:
            pass
    if not channel_id:
        return []

    ids = _vider_video_ids(channel_id, max_videos=max_videos, on_progress=on_progress)
    if not ids:
        return []
    archive = _lire_archive(channel_id)
    archive["video_ids"] = ids
    deja_lues = set(archive.get("completed_video_ids", []))
    commentaires = list(archive.get("comments", []))
    total = len(ids)
    for index, vid in enumerate(ids, 1):
        if vid in deja_lues:
            if on_progress:
                on_progress({"stage": "reprise", "current": index, "total": total,
                             "message": f"Archive locale vérifiée — vidéo {index}/{total}"})
            continue
        if on_progress:
            on_progress({"stage": "collecte", "current": index, "total": total,
                         "message": f"Lecture des commentaires — vidéo {index}/{total}"})
        commentaires.extend(_commentaires_dune_video(vid, max_par_video))
        archive["comments"] = commentaires
        archive.setdefault("completed_video_ids", []).append(vid)
        archive["status"] = "collecting"
        archive["updated_at"] = datetime.now().isoformat()
        _ecrire_json_atomique(ARCHIVE_FILE, archive)
    archive["comments"] = commentaires
    archive["status"] = "completed"
    archive["completed_at"] = datetime.now().isoformat()
    archive["updated_at"] = archive["completed_at"]
    _ecrire_json_atomique(ARCHIVE_FILE, archive)
    return commentaires


# ---------------------------------------------------------------
# Analyse des commentaires
# ---------------------------------------------------------------

def _normaliser(texte):
    return texte.lower()


def _analyser_besoins(texte):
    """Detecte les besoins/themes presents dans un commentaire."""
    t = _normaliser(texte)
    trouves = []
    for theme, mots in MOTS_BESOINS.items():
        for m in mots:
            if m in t:
                trouves.append(theme)
                break
    return trouves


def _est_priere(texte):
    return bool(PATRON_PRIERE.search(texte))


def _est_demande_priere(texte):
    return bool(PATRON_DEMANDE_PRIERE.search(texte or ""))


def _texte_demande_exacte(texte, limite=600):
    """Garde les mots de la personne, sans lui inventer une situation."""
    return re.sub(r"\s+", " ", str(texte or "")).strip()[:limite].rstrip()


def _classer_intention_commentaire(texte):
    for intent, pattern in _COMMENT_INTENTS:
        if pattern.search(str(texte or "")):
            return intent
    return "ordinaire"


def _angles_analyse(commentaires, besoins, demandes, mots):
    """Angles factuels, variables seulement lorsque les données le justifient."""
    angles = []
    if demandes:
        angles.append({"id": "demandes_personnelles", "label": "Demandes de prière personnelles",
                       "raison": f"{len(demandes)} demande(s) explicite(s) relevée(s)"})
    if besoins:
        theme, nombre = besoins.most_common(1)[0]
        angles.append({"id": "besoin_dominant", "label": "Besoin spirituel dominant",
                       "raison": f"{theme} apparaît {nombre} fois"})
    dates = [str(c.get("date") or "") for c in commentaires if c.get("date")]
    if dates:
        angles.append({"id": "evolution_recente", "label": "Évolution récente",
                       "raison": f"commentaires observés jusqu’au {max(dates)[:10]}"})
    if mots:
        angles.append({"id": "vocabulaire_audience", "label": "Vocabulaire de l’audience",
                       "raison": "mots récurrents extraits des commentaires"})
    return angles or [{"id": "vue_generale", "label": "Vue générale",
                        "raison": "volume de commentaires insuffisant pour un angle spécialisé"}]


def analyser_commentaires(commentaires):
    """
    Analyse une liste de commentaires :
    - prieres ecrites (texte entier conserve)
    - themes/besoins (compteurs)
    - mots frequents significatifs
    - commentateurs actifs (auteurs + extrait)
    """
    # L'ordre de collecte dépend de la pagination des vidéos et de l'état de
    # l'archive locale. Il ne représente donc pas nécessairement la date. La
    # vue utilisateur et les extraits d'apprentissage partent toujours des
    # commentaires les plus récents.
    commentaires = sorted(commentaires or [], key=lambda c: c.get("date", ""), reverse=True)
    uniques, vus = [], set()
    for c in commentaires:
        comment_id = str(c.get("comment_id") or "").strip()
        identity = comment_id or "|".join((str(c.get("author_channel_id") or c.get("auteur") or "").lower(),
            str(c.get("video_id") or ""), str(c.get("date") or ""), re.sub(r"\s+", " ", str(c.get("texte") or "").strip().lower())))
        if identity in vus:
            continue
        vus.add(identity)
        uniques.append(c)
    commentaires = uniques
    prieres = []
    besoins = Counter()
    commentaires_par_besoin = defaultdict(list)
    mots = Counter()
    auteurs = Counter()
    texte_prieres = []
    demandes_priere = []
    intents = Counter()
    personnes_par_besoin = defaultdict(set)

    for c in commentaires:
        texte = c.get("texte", "")
        auteur = c.get("auteur", "")
        if not texte:
            continue
        auteurs[auteur] += 1
        intents[_classer_intention_commentaire(texte)] += 1
        person_key = str(c.get("author_channel_id") or auteur or "").strip().lower()

        # Prieres / demandes
        if _est_priere(texte):
            prieres.append({
                "auteur": auteur,
                "texte": texte[:600],
                "likes": c.get("likes", 0),
                "date": c.get("date", "")
            })
            texte_prieres.append(texte)

        if _est_demande_priere(texte):
            demandes_priere.append({
                "comment_id": c.get("comment_id", ""),
                "author_channel_id": c.get("author_channel_id", ""),
                "auteur": auteur,
                "demande_exacte": _texte_demande_exacte(texte),
                "themes": _analyser_besoins(texte),
                "likes": c.get("likes", 0),
                "date": c.get("date", ""),
                "video_id": c.get("video_id", ""),
            })

        # Besoins
        for b in _analyser_besoins(texte):
            besoins[b] += 1
            if person_key:
                personnes_par_besoin[b].add(person_key)
            commentaires_par_besoin[b].append({
                "auteur": auteur,
                "texte": texte[:1000],
                "likes": c.get("likes", 0),
                "date": c.get("date", ""),
                "video_id": c.get("video_id", ""),
                "est_priere": _est_priere(texte),
            })

        # Mots significatifs (3+ lettres, sans stopwords)
        t = _normaliser(texte)
        t = re.sub(r"[^a-z0-9àâäéèêëîïôöùûüç ]", " ", t)
        for mot in t.split():
            if len(mot) > 3 and mot not in {
                "pour", "avec", "dans", "cette", "comment", "notre", "votre",
                "tout", "tous", "the", "and", "that", "this", "avec", "mais",
                "plus", "vous", "nous", "merci", "seigneur", "dieu", "amen",
                "priere", "prière", "protège", "toujours"
            }:
                mots[mot] += 1

    # Commentateurs actifs (ceux qui ecrivent des prieres ou beaucoup)
    commentateurs = []
    for auteur, nb in auteurs.most_common(15):
        extrait = ""
        for p in prieres:
            if p["auteur"] == auteur:
                extrait = p["texte"][:140]
                break
        commentateurs.append({"nom": auteur, "nb_commentaires": nb, "extrait": extrait})

    return {
        "nb_commentaires": len(commentaires),
        "nb_commentaires_dedoublonnes": len(commentaires),
        "intentions": [{"type": key, "nb_commentaires": value} for key, value in intents.most_common()],
        "personnes_uniques_par_besoin": [{"theme": key, "nb_personnes": len(value)} for key, value in personnes_par_besoin.items()],
        "nb_prieres": len(prieres),
        "prieres": prieres[:30],
        "nb_demandes_priere": len(demandes_priere),
        "demandes_priere": demandes_priere,
        "angle_analyse": _angles_analyse(commentaires, besoins, demandes_priere, mots)[0],
        "angles_secondaires": _angles_analyse(commentaires, besoins, demandes_priere, mots)[1:4],
        "besoins": [
            {"theme": k, "nb": v, "commentaires": commentaires_par_besoin[k]}
            for k, v in besoins.most_common(10)
        ],
        "mots_frequents": [{"mot": m, "nb": n} for m, n in mots.most_common(25)],
        "commentateurs_actifs": commentateurs,
        "commentaires_recents": [
            {"auteur": c.get("auteur", ""), "texte": c.get("texte", "")[:200],
             "likes": c.get("likes", 0), "date": c.get("date", ""),
             "video_id": c.get("video_id", "")}
            for c in commentaires[:15]
        ]
    }


def synthese_ia(analyse):
    """
    Resume par le LLM local (Ollama) : quels besoins, quel ton,
    quelle prochaine priere faire. Fallback heuristique si indisponible.
    """
    try:
        from modules.brain.generate_script import appeler_ollama
        besoins_txt = ", ".join(f"{b['theme']} ({b['nb']})" for b in analyse.get("besoins", [])[:6])
        prieres_txt = "\n".join(f"- {p['auteur']}: {p['texte'][:160]}" for p in analyse.get("prieres", [])[:6])
        demandes_txt = "\n".join(f"- {p['auteur']}: {p['demande_exacte'][:180]}" for p in analyse.get("demandes_priere", [])[:6])
        angle = (analyse.get("angle_analyse") or {}).get("label") or "Vue générale"
        prompt = f"""Tu es un pasteur qui anime une chaine YouTube de prieres chretiennes.

Voici ce que les spectateurs ecrivent dans les commentaires :
{prieres_txt}

Demandes de prière explicites (à résumer fidèlement, sans inventer) :
{demandes_txt}

Besoins les plus frequent : {besoins_txt}

Angle de ce rapport : {angle}.

En 4 lignes maximum : quel est le besoin spirituel dominant, quel ton
adopter dans les prochaines videos, et quel sujet de priere faire en priorite.
Adapte l'accent de la synthèse à l'angle lorsque les données le justifient.
"""
        # Une synthèse est accessoire : elle ne doit jamais immobiliser une
        # archive historique déjà collectée pendant douze minutes.
        texte, _ = appeler_ollama(prompt, modele="qwen2.5:7b", temperature=0.4, timeout=90)
        return {"texte": texte.strip(), "modele": "ollama"}
    except Exception as e:
        return {"texte": None, "erreur": str(e)}


# ---------------------------------------------------------------
# Orchestration + persistance
# ---------------------------------------------------------------

def analyser_comments_chaine(channel_id=None, on_progress=None):
    """
    Analyse complete : collecte -> analyse -> synthese IA -> sauvegarde.

    Returns:
        dict: {"ok": bool, "analyse": dict, "synthese": dict, "erreur": str}
    """
    if on_progress:
        on_progress({"stage": "preparation", "current": 0, "total": 0,
                     "message": "Identification de la chaîne…"})
    cible = _chaine_cible()
    channel_id = channel_id or cible.get("channel_id")
    commentaires = recuperer_commentaires(channel_id, on_progress=on_progress)
    if not commentaires:
        if not _api_key():
            erreur = "Clé API YouTube absente : ajoute-la dans Configuration."
        elif not channel_id:
            erreur = "Aucune chaîne cible : active un profil de chaîne avec un identifiant YouTube."
        else:
            archive = _lire_archive(channel_id)
            nb_videos = len(archive.get("video_ids", []))
            nom = cible.get("profile_name") or channel_id
            erreur = f"Aucun commentaire public trouvé sur {nb_videos} vidéo(s) de « {nom} »."
        return {"ok": False, "analyse": {"nb_commentaires": 0},
                "synthese": {}, "erreur": erreur, "chaine_cible": cible}

    if on_progress:
        on_progress({"stage": "analyse", "current": len(commentaires), "total": len(commentaires),
                     "message": f"Analyse locale de {len(commentaires)} commentaires…"})
    analyse = analyser_commentaires(commentaires)
    if on_progress:
        on_progress({"stage": "synthese", "current": len(commentaires), "total": len(commentaires),
                     "message": "Synthèse IA en cours…"})
    synthese = synthese_ia(analyse)

    resultat = {
        "date_analyse": datetime.now().isoformat(),
        "chaine_cible": _chaine_cible(),
        "nb_commentaires": analyse["nb_commentaires"],
        "analyse": analyse,
        "synthese": synthese
    }
    sauvegarder_analyse(resultat)
    if on_progress:
        on_progress({"stage": "termine", "current": len(commentaires), "total": len(commentaires),
                     "message": "Analyse terminée."})
    return {"ok": True, **resultat}


def sauvegarder_analyse(data):
    try:
        ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
        ANALYSIS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception as e:
        log(f"Erreur sauvegarde analyse: {e}")
        return False


def lire_derniere_analyse():
    """Analyse de commentaires la plus recente (pour content_planner / directives)."""
    if ANALYSIS_FILE.exists():
        try:
            return json.loads(ANALYSIS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return None


def lire_archive_commentaires(offset=0, limit=25, ordre="recent"):
    """Page de commentaires archivés pour l'interface, sans relancer l'API.

    L'archive est locale et la pagination évite de transférer des milliers de
    commentaires au navigateur. Par défaut les commentaires les plus récents
    arrivent en premier; les pages suivantes remontent progressivement dans
    l'historique.
    """
    try:
        archive = json.loads(ARCHIVE_FILE.read_text(encoding="utf-8"))
        commentaires = archive.get("comments", [])
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "erreur": "Aucune archive de commentaires disponible."}

    try:
        offset = max(0, int(offset))
        limit = min(100, max(1, int(limit)))
    except (TypeError, ValueError):
        offset, limit = 0, 25
    commentaires = sorted(commentaires, key=lambda c: c.get("date", ""),
                           reverse=(ordre != "ancien"))
    page = commentaires[offset:offset + limit]
    return {
        "ok": True, "total": len(commentaires), "offset": offset, "limit": limit,
        "archive_status": archive.get("status", "unknown"),
        "comments": [{"auteur": c.get("auteur", ""), "texte": c.get("texte", ""),
                      "likes": c.get("likes", 0), "date": c.get("date", ""),
                      "video_id": c.get("video_id", "")} for c in page],
    }


def commentateurs_a_citer(max_noms=5):
    """
    Noms des commentateurs actifs (a citer dans une video).
    Retourne une liste de noms ou [] si rien.
    """
    analyse = lire_derniere_analyse()
    if not analyse:
        return []
    actifs = analyse.get("analyse", {}).get("commentateurs_actifs", [])
    return [c["nom"] for c in actifs[:max_noms]]


if __name__ == "__main__":
    r = analyser_comments_chaine()
    print(json.dumps(r, ensure_ascii=False, indent=2)[:3000])
