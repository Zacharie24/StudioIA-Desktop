import json, os, sys, subprocess, shutil, random
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

from modules.utils.filenames import nom_fichier_sur

# Import audio cleanup module
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "audio"))
from audio_cleanup import get_combined_audio_filter, nettoyer_audio_complet, verifier_audio_avec_whisper

# Import media library (StudioIA-Next)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "services"))
from media.media_library import preparer_medias, MediaLibrary

# Import cancellation system for FFmpeg process tracking
try:
    from modules.automation.cancellation import (
        register_ffmpeg_process, unregister_ffmpeg_process,
        cancel_ffmpeg_processes as _cancel_ffmpeg, get_active_ffmpeg_count
    )
except ImportError:
    # Fallback si cancellation module n'est pas disponible
    def register_ffmpeg_process(job_id: str, proc: subprocess.Popen):
        pass
    def unregister_ffmpeg_process(job_id: str, proc: subprocess.Popen):
        pass
    def _cancel_ffmpeg(job_id: str) -> int:
        return 0
    def get_active_ffmpeg_count(job_id: str) -> int:
        return 0

FFMPEG = str(paths.FFMPEG)
FFPROBE = str(paths.FFPROBE)

def log(msg, job_id: str = None):
    """Log avec préfixe job_id pour traçabilité structurée."""
    line = f"[JOB:{job_id}] [VIDEO] {msg}" if job_id else f"[VIDEO] {msg}"
    try:
        print(line)
    except UnicodeEncodeError:
        # Une console Windows cp1252 ne doit jamais arrêter un montage parce
        # qu'un libellé de log contient une flèche ou un accent.
        encoding = getattr(sys.stdout, "encoding", None) or "cp1252"
        print(line.encode(encoding, errors="replace").decode(encoding, errors="replace"))


def _segment_utilise_le_tts_attendu(segment_path, audio_path):
    """Un segment reprenable doit conserver le format de la voix TTS."""
    try:
        commande = [FFPROBE, "-v", "error", "-select_streams", "a:0",
                    "-show_entries", "stream=sample_rate,channels", "-of", "json", segment_path]
        segment = json.loads(subprocess.run(commande, capture_output=True, text=True, timeout=20).stdout)
        commande[-1] = audio_path
        audio = json.loads(subprocess.run(commande, capture_output=True, text=True, timeout=20).stdout)
        a_seg = segment.get("streams", [{}])[0]
        a_tts = audio.get("streams", [{}])[0]
        return (a_seg.get("sample_rate") == a_tts.get("sample_rate")
                and a_seg.get("channels") == a_tts.get("channels"))
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, IndexError):
        return False


def _watermark_vf(nom_chaine):
    """Watermark texte en bas a droite - style classe et discret.

    CORRIGE 08/08 : on force un fontfile explicite. Sans lui, le filtre drawtext
    resout la police via fontconfig, or ce build ffmpeg (gyan.dev 8.1.1,
    --enable-fontconfig) SEGFAULT quand fontconfig n'a pas de config
    (rc 0xC0000005) — chaque segment de video longue crashe en ~2s, la boucle
    ne produit aucun seg_*.mp4, puis build_video fait sys.exit(1) et le pipeline
    reste fige a 75% sans jamais appeler progress_fin. On charge une police
    Windows directement via freetype pour contourner fontconfig.

    NOUVEAU 08/08 : style plus elegant (semi-transparent, ombre douce, police serif).
    """
    if not nom_chaine:
        return None
    windir = os.environ.get("WINDIR", r"C:\Windows")
    for nom in ("georgia.ttf", "Georgia.ttf", "times.ttf", "Times New Roman.ttf", "segoeui.ttf", "arial.ttf", "Arial.ttf", "tahoma.ttf"):
        police = os.path.join(windir, "Fonts", nom)
        if os.path.exists(police):
            police_esc = police.replace("\\", "/").replace("C:", "C\\:")
            return (f"drawtext=fontfile='{police_esc}':text='{nom_chaine}':"
                    f"fontsize=18:fontcolor=white@0.5:x=w-tw-15:y=h-th-15:"
                    f"shadowx=2:shadowy=2:shadowcolor=black@0.3"
                    f":box=1:boxcolor=black@0.15:boxborderw=8")
    # Secours (aucune police trouvee) : drawtext simple, comportement d'origine
    return (f"drawtext=text='{nom_chaine}':fontsize=18:fontcolor=white@0.5:"
            f"x=w-tw-15:y=h-th-15:shadowx=2:shadowy=2:shadowcolor=black@0.3")


def _run_ffmpeg(cmd, timeout=1800, job_id: str = None):
    """subprocess.run avec timeout — un ffmpeg qui ne finit jamais ne doit pas
    geler le pipeline (cause des « figes a 75% » successifs).

    NOUVEAU: Enregistre le processus FFmpeg avec le système de cancellation
    pour permettre l'arrêt propre (terminate) via /api/automation/stop.
    """
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (FileNotFoundError, PermissionError, OSError) as exc:
        log(f"FFmpeg impossible à démarrer: {exc}", job_id)
        return None
    if job_id:
        register_ffmpeg_process(job_id, proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        result = subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
        if proc.returncode != 0:
            log(f"FFmpeg échec (code {proc.returncode}): {stderr.decode('utf-8', errors='replace')[-300:]}", job_id)
        return result
    except subprocess.TimeoutExpired:
        log(f"FFmpeg timeout après {timeout}s — commande abandonnée", job_id)
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return None
    finally:
        if job_id:
            unregister_ffmpeg_process(job_id, proc)

def lire_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)

def ecrire_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

STYLES_SOUS_TITRES = {
    "1": {"nom": "Or élégant",      "couleur": "&H00FFD700&", "contour": "&H00000000&", "taille": 16, "police": "Georgia"},
    "2": {"nom": "Blanc pur",       "couleur": "&H00FFFFFF&", "contour": "&H00000000&", "taille": 16, "police": "Georgia"},
    "3": {"nom": "Cyan spirituel",  "couleur": "&H00FFFF00&", "contour": "&H00800000&", "taille": 16, "police": "Georgia"},
    "4": {"nom": "Rose doux",       "couleur": "&H00FF69B4&", "contour": "&H00000000&", "taille": 16, "police": "Georgia"},
    "5": {"nom": "Vert émeraude",   "couleur": "&H0050C878&", "contour": "&H00000000&", "taille": 16, "police": "Georgia"},
    "6": {"nom": "Ivoire chaleureux","couleur": "&H00FFFFF0&", "contour": "&H008B4513&", "taille": 16, "police": "Georgia"},
    "7": {"nom": "Aléatoire",       "couleur": None,           "contour": None,           "taille": 16, "police": "Georgia"},
}

EFFETS_PARTICULES = {
    "1": "pluie_or",
    "2": "etincelles",
    "3": "lueurs",
    "4": "neige",
    "5": "aleatoire",
    "6": "aucun",
}

EFFETS_KENBURNS = [
    "zoom_in_centre","zoom_out_centre","pan_gauche_droite",
    "pan_droite_gauche","zoom_in_gauche","zoom_in_droite","pan_haut_bas",
]

def get_kenburns_vf(effet, w, h, duree):
    fps = 25
    frames = int(duree * fps)
    if effet == "zoom_in_centre":
        zp = f"z='min(1+on/{frames}*0.3,1.3)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "zoom_out_centre":
        zp = f"z='if(lte(on,1),1.3,max(1.0,1.3-on/{frames}*0.3))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "pan_gauche_droite":
        zp = f"z=1.2:x='on/{frames}*(iw-(iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "pan_droite_gauche":
        zp = f"z=1.2:x='(iw-(iw/zoom))-on/{frames}*(iw-(iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "zoom_in_gauche":
        zp = f"z='min(1+on/{frames}*0.3,1.3)':x='0':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    elif effet == "zoom_in_droite":
        zp = f"z='min(1+on/{frames}*0.3,1.3)':x='iw-(iw/zoom)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}"
    else:
        zp = f"z=1.2:x='iw/2-(iw/zoom/2)':y='on/{frames}*(ih-(ih/zoom))':d={frames}:s={w}x{h}:fps={fps}"
    return f"scale=8000:-1,zoompan={zp}"

def get_particules_vf(effet):
    if effet == "pluie_or":
        return "noise=alls=25:allf=t+u,colorchannelmixer=rr=1.3:gg=1.15:bb=0.6:aa=1"
    elif effet == "etincelles":
        return "noise=alls=30:allf=t+u,colorchannelmixer=rr=1.4:gg=1.3:bb=1.0:aa=1"
    elif effet == "lueurs":
        return "gblur=sigma=4,colorchannelmixer=rr=1.15:gg=1.08:bb=0.85:aa=1,noise=alls=12:allf=t"
    elif effet == "neige":
        return "noise=alls=28:allf=t+u,colorchannelmixer=rr=1.0:gg=1.0:bb=1.3:aa=1"
    return None

def fix_srt(srt_path, output_path, max_chars=26):
    import re
    try:
        with open(srt_path, "r", encoding="utf-8") as f:
            contenu = f.read()
        blocs = contenu.strip().split("\n\n")
        nouveau = []
        compteur = 1
        for bloc in blocs:
            lignes = bloc.strip().split("\n")
            if len(lignes) < 3:
                continue
            timing = lignes[1]
            texte = " ".join(lignes[2:]).strip()
            texte = re.sub(r'\s+', ' ', texte)
            if len(texte) <= max_chars:
                nouveau.append(f"{compteur}\n{timing}\n{texte}")
                compteur += 1
            else:
                match = re.match(r'(\d+:\d+:\d+,\d+) --> (\d+:\d+:\d+,\d+)', timing)
                if not match:
                    nouveau.append(f"{compteur}\n{timing}\n{texte[:max_chars]}")
                    compteur += 1
                    continue
                def tc_ms(tc):
                    h,m,s = tc.replace(',','.').split(':')
                    return int(float(h)*3600000+float(m)*60000+float(s)*1000)
                def ms_tc(ms):
                    h=ms//3600000; ms%=3600000; m=ms//60000; ms%=60000
                    s=ms//1000; ms%=1000
                    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
                d_ms = tc_ms(match.group(1))
                f_ms = tc_ms(match.group(2))
                mots = texte.split()
                groupes = []
                buf = ""
                for mot in mots:
                    test = (buf+" "+mot).strip()
                    if len(test) <= max_chars:
                        buf = test
                    else:
                        if buf: groupes.append(buf)
                        buf = mot
                if buf: groupes.append(buf)
                dpg = (f_ms - d_ms) // max(len(groupes),1)
                for j, g in enumerate(groupes):
                    td = d_ms + j*dpg
                    tf = td + dpg - 50
                    nouveau.append(f"{compteur}\n{ms_tc(td)} --> {ms_tc(tf)}\n{g}")
                    compteur += 1
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n\n".join(nouveau))
        return True
    except Exception as e:
        log(f"Erreur SRT fix: {e}")
        return False


def _subtitle_font_size(style_st, resolution, config):
    """Retourne une taille de sous-titre lisible, proportionnelle à la vidéo.

    Les anciens réglages (16) étaient des points UI, mais finissaient rendus
    presque tels quels en pixels sur les vidéos 1080p. On les convertit en
    taille relative à la hauteur tout en conservant un réglage utilisateur.
    """
    try:
        height = int(str(resolution).split("x", 1)[1])
    except (IndexError, TypeError, ValueError):
        height = 1080
    try:
        configured = float((config or {}).get("subtitle_size", style_st.get("taille", 16)) or 16)
    except (TypeError, ValueError):
        configured = 16.0
    proportional = round(height * 0.043 * (configured / 16.0))
    minimum = round(height * 0.034)
    maximum = round(height * 0.052)
    return max(minimum, min(maximum, proportional))


def _subtitle_margin_v(resolution, config):
    """Garde les sous-titres lisibles et au-dessus des commandes d'écran."""
    try:
        height = int(str(resolution).split("x", 1)[1])
    except (IndexError, TypeError, ValueError):
        height = 1080
    try:
        configured = int(float((config or {}).get("subtitle_margin", 0) or 0))
    except (TypeError, ValueError):
        configured = 0
    return max(configured, round(height * 0.075))


def _subtitle_track_for_render(srt_path, style_st, resolution, config):
    """Crée une piste ASS animée, discrète et lisible pour les vidéos longues.

    Le SRT reste la source modifiable du projet. L'ASS n'est qu'un dérivé de
    rendu : chaque sous-titre entre doucement par le bas et s'efface sans
    masquer l'image. Le mode statique reste disponible dans Configuration.
    """
    if str((config or {}).get("subtitle_motion") or "float").lower() == "static":
        return srt_path
    try:
        width, height = (int(v) for v in str(resolution).split("x", 1))
        raw = Path(srt_path).read_text(encoding="utf-8-sig")
        blocks = [block.strip() for block in raw.strip().split("\n\n") if block.strip()]
        def ass_time(value):
            hours, minutes, seconds = value.replace(",", ".").split(":")
            return f"{int(hours)}:{int(minutes):02d}:{float(seconds):05.2f}"
        def clean_text(value):
            return value.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")
        font_size = _subtitle_font_size(style_st, resolution, config)
        margin = _subtitle_margin_v(resolution, config)
        color = str(style_st.get("couleur") or "&H00F9F0E4&")
        outline = str(style_st.get("contour") or "&H00120E0B&")
        font = str(style_st.get("police") or "Georgia")
        header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: StudioCaption,{font},{font_size},{color},{color},{outline},&H8A120E0B,-1,0,0,0,100,100,0,0,3,3,1,2,80,80,{margin},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
        events = []
        final_y = max(120, height - margin)
        for block in blocks:
            lines = block.splitlines()
            if len(lines) < 3 or " --> " not in lines[1]:
                continue
            start, end = (part.strip() for part in lines[1].split(" --> ", 1))
            text = clean_text(" ".join(lines[2:]).strip())
            if text:
                # Mouvement très court : l'oeil perçoit une arrivée vivante,
                # sans défilement continu qui fatiguerait sur deux heures.
                tags = rf"{{\fad(110,160)\move({width // 2},{final_y + 12},{width // 2},{final_y},0,220)}}"
                events.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},StudioCaption,,0,0,{margin},,{tags}{text}")
        if not events:
            return srt_path
        ass_path = Path(srt_path).with_name(Path(srt_path).stem + "_animated.ass")
        ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
        return str(ass_path)
    except Exception as exc:
        log(f"Sous-titres animés indisponibles, repli SRT : {exc}")
        return srt_path


def _subtitle_filter(srt_path, style_st, resolution, config):
    """Retourne un filtre FFmpeg de sous-titres, animé si possible."""
    source = _subtitle_track_for_render(srt_path, style_st, resolution, config)
    escaped = str(source).replace("\\", "/").replace("C:", "C\\:")
    if str(source).lower().endswith(".ass"):
        return f"subtitles='{escaped}'"
    couleur = style_st["couleur"]
    contour = style_st["contour"]
    taille = _subtitle_font_size(style_st, resolution, config)
    police = style_st.get("police", "Georgia")
    margin = _subtitle_margin_v(resolution, config)
    return (f"subtitles='{escaped}':force_style='FontName={police},FontSize={taille},"
            f"PrimaryColour={couleur},OutlineColour={contour},Outline=3,Shadow=1,"
            f"Alignment=2,MarginV={margin},BorderStyle=1,Blur=0.5'")

def get_denoiser_af(config):
    """Retourne le filtre audio FFmpeg pour le denoiser (léger)"""
    if not config.get("denoiser_enabled", False):
        return None
    strength = config.get("denoiser_strength", "light")
    # NOUVEAUX seuils conservateurs — ne pas casser la voix
    nf_map = {"light": "-42", "medium": "-38", "strong": "-35"}
    nf = nf_map.get(strength, "-42")
    # highpass=60 garde les basses naturelles de la voix
    return f"highpass=f=60,afftdn=nf={nf}:nt=w"

def get_duree_audio(wav_path):
    try:
        result = subprocess.run([FFMPEG, "-i", wav_path], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return 60
    for line in result.stderr.split("\n"):
        if "Duration" in line:
            t = line.strip().split("Duration:")[1].split(",")[0].strip()
            h, m, s = t.split(":")
            return float(h)*3600 + float(m)*60 + float(s)
    return 60

def get_filtre_video_simple(w, h):
    """Filtre simple sans zoompan - beaucoup plus rapide"""
    return f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p"

def construire_segment(img_path, audio_path, srt_path, output_path,
                       kenburns, particules, style_st, resolution,
                       logo_path="", langue="fr", nom_chaine="", crf="23", preset="fast",
                       config=None, job_id: str = None):
    if config is None:
        config = {}
    w, h = resolution.split("x")
    duree = get_duree_audio(audio_path)

    kb_vf   = get_kenburns_vf(kenburns, w, h, duree)
    part_vf = get_particules_vf(particules)

    if part_vf and particules != "aucun":
        vf = f"{kb_vf},{part_vf},format=yuv420p"
    else:
        vf = f"{kb_vf},format=yuv420p"

    # Une transition discrète rend l'alternance image / clip moins abrupte.
    # Le fondu est suffisamment court pour ne pas décaler narration ni SRT.
    if config.get("scene_fades", True) and duree >= 2:
        fade_duration = min(0.35, duree / 8)
        fade_start = max(0.0, duree - fade_duration)
        vf += f",fade=t=in:st=0:d={fade_duration:.3f},fade=t=out:st={fade_start:.3f}:d={fade_duration:.3f}"

    # Sous-titres corriges - style plus elegant
    if srt_path and os.path.exists(srt_path):
        srt_fixed = srt_path.replace(".srt", "_fixed.srt")
        # Un sous-titre bref protège l'image : pas de bloc de 3-4 lignes qui
        # masque le décor ou un personnage. 26 caractères tient sur une ligne
        # dans les résolutions usuelles et reste lisible sur mobile.
        fix_srt(srt_path, srt_fixed, max_chars=int(config.get("subtitle_max_chars", 26) or 26))
        srt_use = srt_fixed if os.path.exists(srt_fixed) else srt_path
        vf += "," + _subtitle_filter(srt_use, style_st, resolution, config)

    # Watermark texte si pas de logo (fontfile explicite — evite le segfault
    # fontconfig de ce build ffmpeg, voir _watermark_vf)
    if not logo_path:
        wm = _watermark_vf(nom_chaine)
        if wm:
            vf += f",{wm}"

    cmd = [
        FFMPEG, "-y",
        "-loop", "1", "-i", img_path,
        "-i", audio_path,
        "-vf", vf,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-r", "25", "-t", str(duree),
        "-c:a", "aac", "-b:a", "192k", "-ar", "24000", "-ac", "1",
        "-shortest", "-movflags", "+faststart",
    ]

    # Ajouter le denoiser + gate audio si configuré (combiné)
    combined_af = get_combined_audio_filter(config)
    if combined_af:
        cmd.extend(["-af", combined_af])

    cmd.append(output_path)

    # Ajouter logo PNG si present
    if logo_path and os.path.exists(logo_path):
        cmd = [
            FFMPEG, "-y",
            "-loop", "1", "-i", img_path,
            "-i", audio_path,
            "-i", logo_path,
            "-filter_complex",
            f"[0:v]{vf}[bg];[bg][2:v]overlay=W-w-20:H-h-20:format=auto,format=yuv420p[out]",
            "-map", "[out]", "-map", "1:a",
            "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-r", "25", "-t", str(duree),
            "-c:a", "aac", "-b:a", "192k", "-ar", "24000", "-ac", "1",
            "-shortest", "-movflags", "+faststart",
        ]
        # Ajouter le denoiser + gate audio si configuré
        if combined_af:
            cmd.extend(["-af", combined_af])
        cmd.append(output_path)

    result = _run_ffmpeg(cmd, timeout=1800, job_id=job_id)
    if result is None:
        try:
            os.remove(output_path)
        except OSError:
            pass
        return False
    if result.returncode != 0:
        log(f"Erreur FFmpeg : {result.stderr[-300:]}", job_id)
    return result.returncode == 0

def construire_segment_video(video_path, audio_path, srt_path, output_path,
                              resolution, style_st, config=None,
                              logo_path="", langue="fr", nom_chaine="",
                              crf="23", preset="fast", job_id: str = None):
    """
    Construit un segment vidéo avec une vidéo de fond au lieu d'une image fixe.
    La vidéo est bouclée si nécessaire et redimensionnée pour s'adapter.

    Args:
        video_path: chemin vers la vidéo de fond
        audio_path: chemin vers l'audio (voix off)
        srt_path: chemin vers les sous-titres
        output_path: chemin de sortie
        resolution: "1920x1080" par exemple
        style_st: style des sous-titres
        config: configuration globale
        logo_path: chemin du logo PNG
        langue: langue du projet
        nom_chaine: nom de la chaîne pour watermark
        crf: qualité vidéo
        preset: preset de compression
    """
    if config is None:
        config = {}
    w, h = resolution.split("x")
    duree = get_duree_audio(audio_path)

    if config.get("visual_style") == "prayer_nocturnal":
        from services.media.nocturnal import prepare_loop
        video_path = prepare_loop(video_path, FFMPEG, get_duree_audio(video_path), _run_ffmpeg, job_id)

    # Filtre de redimensionnement pour la vidéo
    vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
    if config.get("scene_fades", True) and duree >= 2:
        fade_duration = min(2.0 if config.get("visual_style") == "prayer_nocturnal" else 0.35, duree / 8)
        fade_start = max(0.0, duree - fade_duration)
        vf += f",fade=t=in:st=0:d={fade_duration:.3f},fade=t=out:st={fade_start:.3f}:d={fade_duration:.3f}"

    # Sous-titres - style plus elegant
    if srt_path and os.path.exists(srt_path):
        srt_fixed = srt_path.replace(".srt", "_fixed.srt")
        fix_srt(srt_path, srt_fixed, max_chars=int(config.get("subtitle_max_chars", 26) or 26))
        srt_use = srt_fixed if os.path.exists(srt_fixed) else srt_path
        vf += "," + _subtitle_filter(srt_use, style_st, resolution, config)

    # Watermark texte si pas de logo (fontfile explicite — evite le segfault
    # fontconfig de ce build ffmpeg, voir _watermark_vf)
    if not logo_path:
        wm = _watermark_vf(nom_chaine)
        if wm:
            vf += f",{wm}"

    # Construction de la commande FFmpeg
    # La vidéo est stream_loop -1 pour boucler si elle est plus courte que l'audio
    cmd = [
        FFMPEG, "-y",
        "-stream_loop", "-1", "-i", video_path,
        "-i", audio_path,
        "-vf", vf,
        # Le son natif du clip Pexels est toujours ignoré ; seul le TTS est mappé.
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", crf,
        "-r", "25", "-t", str(duree),
        "-c:a", "aac", "-b:a", "192k", "-ar", "24000", "-ac", "1",
        "-shortest", "-movflags", "+faststart",
    ]

    # Ajouter le denoiser + gate audio si configuré
    combined_af = get_combined_audio_filter(config)
    if combined_af:
        cmd.extend(["-af", combined_af])

    cmd.append(output_path)

    # Ajouter logo PNG si présent (plus complexe avec overlay)
    if logo_path and os.path.exists(logo_path):
        cmd = [
            FFMPEG, "-y",
            "-stream_loop", "-1", "-i", video_path,
            "-i", audio_path,
            "-i", logo_path,
            "-filter_complex",
            f"[0:v]{vf}[bg];[bg][2:v]overlay=W-w-20:H-h-20:format=auto,format=yuv420p[out]",
            "-map", "[out]", "-map", "1:a",
            "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-r", "25", "-t", str(duree),
            "-c:a", "aac", "-b:a", "192k", "-ar", "24000", "-ac", "1",
            "-shortest", "-movflags", "+faststart",
        ]
        if combined_af:
            cmd.extend(["-af", combined_af])
        cmd.append(output_path)

    result = _run_ffmpeg(cmd, timeout=1800, job_id=job_id)
    if result is None:
        try:
            os.remove(output_path)
        except OSError:
            pass
        return False
    if result.returncode != 0:
        log(f"Erreur FFmpeg vidéo : {result.stderr[-300:]}", job_id)
    return result.returncode == 0


def _verifier_audio_track(video_path):
    """Verifie que la video a au moins une piste audio (ffprobe)"""
    try:
        cmd = [
            FFPROBE, "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=index", "-of", "csv=p=0", video_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        # Si stdout est vide, pas de piste audio
        return bool(result.stdout.strip())
    except Exception as e:
        log(f"Erreur verification piste audio: {e}")
        return False


def fusionner_videos(segments, output_path, temp_dir, job_id: str = None):
    # Verifier que chaque segment a un fichier audio non vide AVANT la fusion
    for seg in segments:
        # Chercher le WAV correspondant (meme nom que segment mais .wav)
        wav_path = seg.replace(".mp4", ".wav").replace("seg_", "audio/")
        # Fallback: chercher dans temp_dir ou project audio/
        if not os.path.exists(wav_path):
            # Essayer de déduire depuis le nom du segment
            seg_name = os.path.basename(seg).replace("seg_", "").replace(".mp4", "")
            # Chercher dans le dossier audio du projet
            project_audio = os.path.join(os.path.dirname(temp_dir), "audio", f"{seg_name}.wav")
            if os.path.exists(project_audio):
                wav_path = project_audio

        if os.path.exists(wav_path):
            taille = os.path.getsize(wav_path)
            if taille == 0:
                log(f"⚠ WAV VIDE détecté: {wav_path} ({taille} octets) — ECHEC PREVENTIF")
                raise RuntimeError(f"Fichier audio VIDE: {wav_path} — impossible de produire une video avec son")

    liste_path = os.path.join(temp_dir, "liste.txt")
    with open(liste_path, "w", encoding="utf-8") as f:
        for seg in segments:
            f.write(f"file '{seg.replace(chr(92), '/')}'\n")
    # Le concat demuxer traite les timestamps internes des MP4 comme source
    # d'autorité. Certains de nos segments possèdent des PTS non continus : il
    # produisait alors une vidéo de 61 min à partir de 175 min de médias.
    # Le filtre concat reçoit chaque piste séparément et les reconstruit dans
    # l'ordre, sans réutiliser ces timestamps de conteneur.
    cmd = [FFMPEG, "-y"]
    for seg in segments:
        cmd.extend(["-i", seg])
    filtre_entrees = "".join(f"[v{index}][a{index}]" for index in range(len(segments)))
    filtres = []
    for index in range(len(segments)):
        filtres.extend([
            # Un clip stock peut garder un SAR légèrement différent malgré le
            # scale/pad (ex. 2026:2025). Le concat FFmpeg l'interdit : chaque
            # segment doit donc aussi avoir des pixels carrés explicites.
            f"[{index}:v:0]setpts=PTS-STARTPTS,setsar=1/1,format=yuv420p[v{index}]",
            f"[{index}:a:0]asetpts=PTS-STARTPTS,aresample=24000,aformat=channel_layouts=mono[a{index}]",
        ])
    filtre_concat = ";".join(filtres) + ";" + f"{filtre_entrees}concat=n={len(segments)}:v=1:a=1[vout][aout]"
    cmd.extend([
        "-filter_complex", filtre_concat,
        "-map", "[vout]", "-map", "[aout]",
        "-vsync", "cfr", "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        # Sortie finale cohérente : 48 kHz stéréo, même lorsque la vidéo ne
        # contient exceptionnellement que la voix TTS mono.
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", output_path,
    ])
    # Un assemblage de plusieurs heures est légitime : le délai de 10 minutes
    # faisait échouer des projets valides sur CPU.
    result = _run_ffmpeg(cmd, timeout=7200, job_id=job_id)
    if result is None:
        return False
    if result.returncode != 0:
        return False

    # Verification FINALE: la video fusionnee a-t-elle une piste audio ?
    if not _verifier_audio_track(output_path):
        log("❌ ERREUR CRITIQUE: Video fusionnee SANS piste audio !")
        raise RuntimeError("VIDEO SANS PISTE AUDIO — ffprobe ne detecte aucun stream audio dans le fichier final")

    expected_duration = sum(get_duree_audio(segment) for segment in segments)
    actual_duration = get_duree_audio(output_path)
    if expected_duration and abs(actual_duration - expected_duration) / expected_duration > 0.02:
        raise RuntimeError(
            f"DUREE FUSION INCOHERENTE: {actual_duration:.1f}s produites, "
            f"{expected_duration:.1f}s attendues"
        )

    return True

def ajouter_musique(video_path, music_path, output_path, music_volume=0.10, voice_volume=1.0, reverb=0.0, delay=0.0, eq_preset="normal", job_id: str = None, config=None):
    """
    Ajoute de la musique de fond à une vidéo avec mixage contrôlé.
    La voix reçoit une égalisation très légère et une réverbération courte,
    uniquement dans le master final : le WAV TTS original reste intact.
    """
    # ``config`` est optionnelle pour préserver les appels externes historiques.
    # L'ancien code la référencait sans l'avoir reçue, ce qui faisait échouer
    # toute reprise au moment du mixage final (NameError: config).
    if not isinstance(config, dict):
        config = {}
    voice_vol_str = f"{voice_volume:.2f}"
    music_vol_str = f"{music_volume:.2f}"

    # Traitement de voix discret : enlève un peu de grave inutile, ajoute une
    # présence douce et colle la narration à l'instrumentale sans écho audible.
    try:
        niveau_reverb = max(0.0, min(float(reverb), 1.0))
    except (TypeError, ValueError):
        niveau_reverb = 0.30
    reverb_wet = min(0.12, niveau_reverb * 0.12)
    # Compression légère pour rapprocher les passages faibles et forts. Le
    # limiteur empêche les crêtes de saturer après le makeup gain.
    voice_fx = (
        "highpass=f=70,"
        "equalizer=f=180:width_type=o:width=1:g=-1.2,"
        "equalizer=f=2800:width_type=o:width=1.2:g=1.2,"
        "acompressor=threshold=0.14:ratio=2.8:attack=15:release=240:makeup=1.20"
    )
    if reverb_wet >= 0.01:
        voice_fx += f",aecho=0.75:0.45:45:{reverb_wet:.3f}"
    voice_fx += f",volume={voice_vol_str},alimiter=limit=0.95:level=false"

    # La musique reste derrière la voix : on enlève les attaques synthétiques
    # et on libère la zone d'intelligibilité (2–4 kHz).  Le sidechain plus bas
    # la baisse encore automatiquement pendant les phrases parlées.
    try:
        music_tempo = max(0.90, min(float(config.get("music_tempo", 0.96)), 1.0))
    except (TypeError, ValueError):
        music_tempo = 0.96
    try:
        music_reverb = max(0.0, min(float(config.get("music_reverb", 0.65)), 1.0)) * 0.30
    except (TypeError, ValueError):
        music_reverb = 0.20

    music_softening = (
        f"atempo={music_tempo:.3f},"
        "equalizer=f=2600:width_type=h:width=1800:g=-4,"
        "equalizer=f=4200:width_type=h:width=2400:g=-3,"
        "lowpass=f=9500,"
        "acompressor=threshold=0.10:ratio=2.5:attack=20:release=280:makeup=1"
    )
    if music_reverb >= 0.01:
        music_softening += f",aecho=0.80:0.70:120:{music_reverb:.3f}"

    # EQ optionnel sur la musique, en complément du profil doux ci-dessus.
    music_eq = ""
    if eq_preset == "chaleur":
        music_eq = ",equalizer=f=100:width_type=h:width=200:g=2"
    elif eq_preset == "clarte":
        music_eq = ",equalizer=f=10000:width_type=h:width=2000:g=-2"
    elif eq_preset == "basses":
        music_eq = ",equalizer=f=60:width_type=h:width=100:g=4"
    elif eq_preset == "voix":
        music_eq = ",equalizer=f=1000:width_type=h:width=500:g=3"

    # La musique reste basse et reçoit un ducking doux; la voix est légèrement
    # comprimée et protégée des crêtes avant le mixage.
    cmd = [
        FFMPEG, "-y", "-i", video_path,
        "-stream_loop", "-1", "-i", music_path,
        "-filter_complex",
        f"[0:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,{voice_fx}[voice];"
        f"[1:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,{music_softening},volume={music_vol_str}{music_eq}[music];"
        "[music][voice]sidechaincompress=threshold=0.035:ratio=6:attack=25:release=450[ducked_music];"
        "[voice][ducked_music]amix=inputs=2:duration=first:dropout_transition=3[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-shortest", output_path
    ]
    # Le mixage d'une vidéo de plusieurs heures est une vraie étape de rendu,
    # pas une opération de quelques secondes.
    result = _run_ffmpeg(cmd, timeout=3600, job_id=job_id)
    if result is None:
        return False
    if result.returncode != 0:
        return False
    expected_duration = get_duree_audio(video_path)
    actual_duration = get_duree_audio(output_path)
    return bool(actual_duration and (not expected_duration or abs(actual_duration - expected_duration) / expected_duration <= 0.02))

def choisir_image(images_data, index):
    bgs = images_data.get("backgrounds", [])
    if not bgs: return None
    # Ensure we don't use the same image for first frame - prioritize non-fallback
    non_fallback = [bg for bg in bgs if bg.get("mot_cle", "") != "fallback"]
    if non_fallback and index < len(non_fallback):
        return non_fallback[index % len(non_fallback)]["fichier"]
    return bgs[index % len(bgs)]["fichier"]


def get_visual_mapping(project_path):
    """Lit le mapping visuel sémantique depuis project.json (généré par script_analysis.py)."""
    try:
        pjson = os.path.join(project_path, "project.json")
        with open(pjson, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data.get("visual_mapping", {})
    except Exception:
        return {}


def choisir_media_pour_chapitre(ch_id, images_data, videos_data, visual_mapping, index, mode_visuel):
    """
    Choisit le meilleur média (image ou vidéo) pour un chapitre donné.

    Priorité :
    1. Mapping sémantique explicite (script_analysis.py)
    2. Fallback séquentiel selon mode_visuel
    """
    # 1. Mapping sémantique (priorité absolue)
    if ch_id in visual_mapping:
        mapping = visual_mapping[ch_id]
        chemin = mapping.get("chemin", "")
        mtype = mapping.get("type", "image")
        score = mapping.get("score", 0.0)
        if chemin and os.path.exists(os.path.join(os.path.dirname(project_path) if False else project_path, chemin)):
            log(f"  {ch_id}: mapping sémantique → {mtype} (score={score:.2f})")
            return chemin, mtype
        else:
            log(f"  {ch_id}: mapping sémantique invalide (fichier absent), fallback")

    # 2. Fallback séquentiel (comportement existant)
    if mode_visuel in ("videos", "mix", "intelligent") and videos_data:
        # Utiliser une vidéo
        video_idx = index % len(videos_data)
        return videos_data[video_idx]["chemin"], "video"
    else:
        # Utiliser une image
        img_rel = choisir_image(images_data, index)
        if img_rel:
            return os.path.join(project_path, img_rel), "image"
        return None, None

def choisir_musique(music_path, project_path=None):
    """Choisir une musique : d'abord ComposIA dans audio/, puis music_path"""
    from modules.audio.music_selection import musique_sans_percussion
    # 1. Chercher musique ComposIA dans le dossier audio du projet
    if project_path:
        audio_dir = Path(project_path) / "audio"
        if audio_dir.exists():
            fichiers = sorted(
                list(audio_dir.glob("musique_fond*.mp3")) + list(audio_dir.glob("musique_fond*.wav")),
                key=lambda path: path.name.casefold(),
            )
            fichiers = [path for path in fichiers if musique_sans_percussion(path)]
            if fichiers:
                return str(fichiers[0])

    # 2. Fallback vers le chemin de config
    music_dir = Path(music_path)
    if not music_dir.exists(): return None
    fichiers = sorted(
        (path for path in list(music_dir.glob("*.mp3")) + list(music_dir.glob("*.wav"))
         if musique_sans_percussion(path)),
        key=lambda path: path.name.casefold(),
    )
    return str(fichiers[0]) if fichiers else None

def choisir_style(defaut="7"):
    import sys
    sys.path.insert(0, str(paths.MODULES_DIR / "utils"))
    from timeout_input import choisir_avec_timeout
    print("\n[VIDEO] Style sous-titres :")
    for k, v in STYLES_SOUS_TITRES.items():
        print(f"  [{k}] {v['nom']}")
    choix = choisir_avec_timeout(STYLES_SOUS_TITRES, defaut, 10, "Style sous-titres")
    if choix == "7":
        return random.choice([v for k,v in STYLES_SOUS_TITRES.items() if k != "7"])
    return STYLES_SOUS_TITRES.get(choix, STYLES_SOUS_TITRES["1"])

def choisir_particules(defaut="5"):
    from timeout_input import choisir_avec_timeout
    print("\n[VIDEO] Effet particules :")
    for k, v in EFFETS_PARTICULES.items():
        print(f"  [{k}] {v}")
    choix = choisir_avec_timeout(EFFETS_PARTICULES, defaut, 10, "Effet particules")
    if choix == "5":
        return random.choice([v for k,v in EFFETS_PARTICULES.items() if k not in ["5","6"]])
    return EFFETS_PARTICULES.get(choix, "aucun")

def choisir_kenburns(defaut="8"):
    from timeout_input import choisir_avec_timeout
    print("\n[VIDEO] Mouvement image :")
    for i, e in enumerate(EFFETS_KENBURNS, 1):
        print(f"  [{i}] {e}")
    print("  [8] Aleatoire par chapitre")
    opts = {str(i+1): e for i, e in enumerate(EFFETS_KENBURNS)}
    opts["8"] = "aleatoire"
    choix = choisir_avec_timeout(opts, defaut, 10, "Mouvement image")
    if choix == "8": return "aleatoire"
    try: return EFFETS_KENBURNS[int(choix)-1]
    except: return "aleatoire"

def lire_video_config(project_path):
    cfg_path = os.path.join(project_path, "video_config.json")
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    # Mouvement doux et aléatoire par défaut pour éviter les images figées.
    return {"qualite": "1", "audio_fmt": "1", "zoompan": "2"}

def get_parametres_qualite(qualite_choix, zoompan_choix):
    qualites = {
        "1": {"crf": "28", "preset": "veryfast"},
        "2": {"crf": "23", "preset": "fast"},
        "3": {"crf": "18", "preset": "slow"}
    }
    zoompan_map = {"0": False, "1": True, "2": True}
    q = qualites.get(qualite_choix, qualites["1"])
    # If an old or malformed project config omits this field, keep the gentle
    # Ken Burns motion enabled; only an explicit "0" disables it.
    z = zoompan_map.get(str(zoompan_choix), True)
    return q["crf"], q["preset"], z

def _decider_mode_segment(mode_visuel, index_segment, total_segments,
                           index_video_deja_utilise, videos_data,
                           images_data, medias_info=None):
    """
    Décide si un segment doit utiliser une image ou une vidéo selon le mode.

    Args:
        mode_visuel: "images", "videos", "mix", "intelligent"
        index_segment: index du segment dans la séquence
        total_segments: nombre total de segments
        index_video_deja_utilise: combien de vidéos déjà utilisées
        videos_data: liste des vidéos disponibles
        images_data: dict des images disponibles
        medias_info: infos d'ambiance (mode intelligent)

    Returns:
        bool: True si on utilise une vidéo, False pour une image
    """
    # Vérifier qu'on a encore des vidéos disponibles
    if index_video_deja_utilise >= len(videos_data):
        return False

    # Vérifier qu'on a des images disponibles (fallback)
    bgs = images_data.get("backgrounds", [])
    if not bgs:
        return True  # Pas d'images → forcer vidéo

    if mode_visuel == "images":
        return False
    elif mode_visuel == "videos":
        return True
    elif mode_visuel == "mix":
        # Alternance : vidéo aux segments pairs
        return index_segment % 2 == 0
    elif mode_visuel == "intelligent":
        if not medias_info:
            return index_segment % 2 == 0

        # Mode intelligent : utiliser l'ambiance pour décider
        ambiance = medias_info.get("ambiance", {})
        rythme = ambiance.get("rythme", "modere")

        # Distribution selon le rythme
        if rythme == "lent":
            # Plus de vidéos, moins de transitions
            return index_segment % 3 != 1  # 2 vidéos sur 3
        elif rythme == "dynamique":
            # Plus d'images, coupes plus rapides
            return index_segment % 3 == 0  # 1 vidéo sur 3
        else:
            # Modéré : équilibré
            return index_segment % 2 == 0

    return False


def _map_videos_to_chapters(videos_data, chapitres, project_path, data, config):
    """
    Mappe explicitement les vidéos aux chapitres basé sur les thèmes/mots-clés.

    Args:
        videos_data: liste des vidéos disponibles avec leur thème
        chapitres: liste des chapitres du projet
        project_path: chemin du projet
        data: données du projet (contient 'sujet', etc.)
        config: configuration

    Returns:
        dict: {ch_id: video_item} mapping explicite chapitre → vidéo
    """
    import re

    if not videos_data:
        return {}

    # Extraire les mots-clés de chaque chapitre depuis le fichier script
    chapitre_keywords = {}
    for ch in chapitres:
        ch_id = ch["id"]
        ch_file = os.path.join(project_path, ch.get("script_file", ""))
        if os.path.exists(ch_file):
            try:
                with open(ch_file, "r", encoding="utf-8") as f:
                    texte = f.read().lower()
                # Extraire mots significatifs (>3 lettres, pas stop words)
                mots = re.findall(r'\b[a-zàâäéèêëïîôöùûüç]{4,}\b', texte)
                # Stop words français courants
                stop = {"dans", "pour", "avec", "sans", "sous", "sur", "plus", "mais", "très", "bien", "comme", "dont", "quel", "quels", "quelles", "cette", "celles", "ceux", "chacun", "chacune", "chaque", "chaques"}
                keywords = [m for m in mots if m not in stop]
                # Garder les 10 mots les plus fréquents/uniques
                from collections import Counter
                freq = Counter(keywords)
                chapitre_keywords[ch_id] = [w for w, _ in freq.most_common(10)]
            except Exception as e:
                log(f"Erreur extraction mots-clés {ch_id}: {e}")
                chapitre_keywords[ch_id] = []
        else:
            chapitre_keywords[ch_id] = []

    # Extraire le thème principal de chaque vidéo
    video_themes = {}
    for idx, video in enumerate(videos_data):
        theme = video.get("theme", "").lower()
        video_themes[idx] = theme

    # Créer le mapping : pour chaque chapitre, trouver la vidéo la plus pertinente
    mapping = {}
    used_videos = set()

    for ch in chapitres:
        ch_id = ch["id"]
        keywords = chapitre_keywords.get(ch_id, [])

        if not keywords:
            continue

        # Calculer le score de correspondance pour chaque vidéo non utilisée
        best_score = 0
        best_idx = None

        for idx, theme in video_themes.items():
            if idx in used_videos:
                continue

            score = 0
            # Score basé sur les mots-clés du thème présents dans le chapitre
            theme_words = theme.split("_") + theme.split("-") + theme.split(" ")
            for kw in keywords:
                if kw in theme_words:
                    score += 2
                # Correspondance partielle
                for tw in theme_words:
                    if kw in tw or tw in kw:
                        score += 1

            if score > best_score:
                best_score = score
                best_idx = idx

        if best_idx is not None and best_score > 0:
            mapping[ch_id] = videos_data[best_idx]
            used_videos.add(best_idx)
            log(f"Mapping chapitre → vidéo: {ch_id} → {videos_data[best_idx].get('nom', '?')} (score={best_score}, thème={videos_data[best_idx].get('theme')})")
        else:
            log(f"Pas de correspondance vidéo thématique pour {ch_id}, mots-clés: {keywords[:5]}")

    # Pour les chapitres sans mapping, assigner les vidéos restantes séquentiellement
    remaining_videos = [v for i, v in enumerate(videos_data) if i not in used_videos]
    remaining_idx = 0

    for ch in chapitres:
        ch_id = ch["id"]
        if ch_id not in mapping and remaining_idx < len(remaining_videos):
            mapping[ch_id] = remaining_videos[remaining_idx]
            log(f"Mapping fallback: {ch_id} → {remaining_videos[remaining_idx].get('nom', '?')}")
            remaining_idx += 1

    return mapping


def ajouter_intro_humaine(project_path, video_finale):
    """
    Touche humaine : fusionne l'enregistrement vocal de l'utilisateur
    en DEBUT de la video finale (si l'option est activee ET qu'une intro
    a ete enregistree pour ce projet).

    Returns:
        str or None: chemin de la video avec intro (remplace video_finale)
    """
    try:
        # Config de StudioIA-Next (ou vit l'option touche humaine)
        root_next = Path(__file__).parent.parent.parent
        sys.path.insert(0, str(root_next))
        from modules.human_touch.intro_voice import (
            get_intro_projet,
            fusionner_intro,
            fusionner_srt_intro,
            get_parametres,
        )
        from modules.human_touch.intro_library import get_intro_by_id

        params = get_parametres()
        project_data = {}
        try:
            project_data = lire_json(Path(project_path) / "project.json")
        except Exception:
            pass
        intro_mode = project_data.get("intro_mode", "none")
        selected_id = str(project_data.get("intro_selected_id") or "").strip()
        explicit_selection = intro_mode == "human_selected" and bool(selected_id)

        if not params.get("actif") and not explicit_selection:
            log("Touche humaine inactive — pas d'intro.")
            return None

        projet_nom = Path(project_path).name
        intro = None
        if explicit_selection:
            selected = get_intro_by_id(selected_id)
            audio = (selected or {}).get("audio_path", "")
            if selected and audio and Path(audio).is_file():
                intro = {
                    "ok": True, "audio": audio, "intro_id": selected_id,
                    "texte": selected.get("transcription", ""),
                    "source": "selected_library",
                }
                log(f"Intro explicitement sélectionnée: {selected_id}")
        if not intro:
            intro = get_intro_projet(projet_nom)
        if not intro.get("ok"):
            log(f"Touche humaine active mais AUCUNE intro enregistree pour '{projet_nom}'.")
            log("  Enregistre ta voix dans la page /human-touch puis relance la video.")
            return None

        intro_audio = intro.get("audio")
        intro_text = str(intro.get("texte") or "").strip()
        intro_srt = Path(project_path) / "subtitles" / "intro_humaine.srt"
        # Nom de sortie distinct (ffmpeg refuse d'ecrire sur le fichier d'entree)
        video_avec_intro = video_finale.replace("_final.mp4", "_avec_intro.mp4")
        if video_avec_intro == video_finale:
            video_avec_intro = video_finale.rsplit(".", 1)[0] + "_avec_intro.mp4"
        res = fusionner_intro(
            video_finale,
            intro_audio,
            video_avec_intro,
            intro_text=intro_text,
            intro_srt_path=intro_srt,
        )
        if res.get("ok"):
            os.replace(video_avec_intro, video_finale)  # la video avec intro devient la finale
            srt_global = Path(project_path) / "subtitles" / "subtitles_global.srt"
            if res.get("intro_srt") and srt_global.is_file():
                srt_sans_intro = srt_global.with_name("subtitles_sans_intro.srt")
                shutil.copy2(srt_global, srt_sans_intro)
                fusionner_srt_intro(
                    res["intro_srt"],
                    srt_sans_intro,
                    srt_global,
                    res.get("intro_duree", 0),
                )
                log("Sous-titres de l'intro ajoutés au SRT global")
            log(f"INTRO VOCALE ajoutee au debut de la video ({res.get('message')})")
            return video_finale
        log(f"Echec fusion intro: {res.get('message')}")
    except Exception as e:
        log(f"Erreur touche humaine: {e}")
    return None


def main():
    project_path = sys.argv[1]
    pjson = os.path.join(project_path, "project.json")
    # Récupérer job_id depuis ligne de commande (optionnel, -j JOB_ID)
    job_id = None
    if "-j" in sys.argv:
        idx = sys.argv.index("-j")
        if idx + 1 < len(sys.argv):
            job_id = sys.argv[idx + 1]
    elif len(sys.argv) > 6:
        job_id = sys.argv[6] if len(sys.argv) > 6 else None
    config    = lire_json(paths.config_path())
    data      = lire_json(pjson)
    # Couche visuelle professionnelle : le preset est déterminé par le sujet,
    # le type de contenu et le format. Aucun réglage manuel n'est requis et
    # les paramètres FFmpeg existants restent le secours universel.
    from modules.video.hyperframes_adapter import apply_ffmpeg_preset, render_finish
    config, visual_preset = apply_ffmpeg_preset(
        config, data, is_short=bool(data.get("short") or data.get("format") == "short")
    )
    data["visual_preset"] = visual_preset["id"]
    from services.media.nocturnal import STYLE, validate_style
    nocturnal = validate_style(data.get("visual_style")) == STYLE
    config["visual_style"] = data.get("visual_style", "default")
    if nocturnal:
        config["scene_fades"] = True
    vid_cfg   = lire_video_config(project_path)
    crf, preset, use_zoompan = get_parametres_qualite(
        vid_cfg.get("qualite","1"),
        vid_cfg.get("zoompan","2")
    )
    audio_fmt = {"1":"mp3","2":"aac","3":"wav"}.get(vid_cfg.get("audio_fmt","1"),"mp3")
    log(f"Qualite : CRF {crf} / {preset}")
    log(f"Zoompan : {use_zoompan}")
    log(f"Audio   : {audio_fmt}")

    langue       = data.get("langue", "fr")
    type_contenu = data.get("type_contenu", "priere")
    chapitres    = data.get("chapitres", [])
    images_data  = data.get("images_data", {})
    resolution   = config.get("video_resolution", "1920x1080")
    logo_path    = data.get("logo_path", "")

    # Nom chaine depuis config.json (chaine_cible.nom) — PRIORITE sur tout fallback
    nom_chaine = config.get("chaine_cible", {}).get("nom", "")
    if not nom_chaine:
        # Fallbacks intelligents selon type de contenu
        if type_contenu == "priere" and langue == "fr":
            nom_chaine = "Prière Connection Divine"
        elif langue == "en":
            nom_chaine = "Unspoken"
        else:
            nom_chaine = "StudioIA"

    # Vérifier que les fichiers de chapitres existent
    chapitres_manquants = []
    for ch in chapitres:
        ch_file = os.path.join(project_path, ch.get("script_file", ""))
        if not os.path.exists(ch_file):
            chapitres_manquants.append(ch.get("id", "inconnu"))
    if chapitres_manquants:
        log(f"ATTENTION: {len(chapitres_manquants)} chapitre(s) manquant(s): {', '.join(chapitres_manquants)}")
        log("Le projet semble incomplet (generation script interrompue).")
        log("Correction: on ne traite que les chapitres presentes.")
        # Filtrer pour ne garder que les chapitres avec fichier
        chapitres = [ch for ch in chapitres if os.path.exists(os.path.join(project_path, ch.get("script_file", "")))]
        if not chapitres:
            raise RuntimeError(f"Aucun chapitre valide trouve. Manquants: {', '.join(chapitres_manquants)}. "
                               f"Le script n'a pas ete genere completement.")

    temp_dir   = os.path.join(project_path, "temp_video")
    export_dir = os.path.join(project_path, "export", "video")
    os.makedirs(temp_dir, exist_ok=True)
    os.makedirs(export_dir, exist_ok=True)

        # Parametres depuis ligne de commande ou interactif
    if len(sys.argv) > 3:
        st_map = {"1": STYLES_SOUS_TITRES["1"],"2": STYLES_SOUS_TITRES["2"],"3": STYLES_SOUS_TITRES["3"],"4": STYLES_SOUS_TITRES["4"],"5": STYLES_SOUS_TITRES["5"],"6": STYLES_SOUS_TITRES["6"],"7": random.choice([v for k,v in STYLES_SOUS_TITRES.items() if k != "7"])}
        part_map = {"1":"pluie_or","2":"etincelles","3":"lueurs","4":"neige","5":random.choice(["pluie_or","etincelles","lueurs","neige"]),"6":"aucun"}
        kb_map = {"1":"zoom_in_centre","2":"zoom_out_centre","3":"pan_gauche_droite","4":"pan_droite_gauche","5":"zoom_in_gauche","6":"zoom_in_droite","7":"pan_haut_bas","8":"aleatoire"}
        style_st   = st_map.get(sys.argv[2], random.choice([v for k,v in STYLES_SOUS_TITRES.items() if k != "7"]))
        particules = part_map.get(sys.argv[3], "aleatoire")
        kenburns   = kb_map.get(sys.argv[4] if len(sys.argv) > 4 else "8", "aleatoire")
        logo_candidate = sys.argv[5] if len(sys.argv) > 5 else ""
        # Les options additionnelles (ex. --force-segments) ne sont jamais
        # des chemins de logo. Cela permet de lancer le script sans logo.
        logo_path = "" if str(logo_candidate).startswith("--") else logo_candidate
    else:
        # Valeurs par defaut si pas de parametres ligne de commande
        style_st   = choisir_style("7")
        particules = choisir_particules("5")
        kenburns   = choisir_kenburns("8")

    log(f"Sous-titres : {style_st['nom']}")
    log(f"Particules  : {particules}")
    log(f"Mouvement   : {kenburns}")
    log(f"Chaine      : {nom_chaine}")
    log(f"Logo        : {logo_path if logo_path else 'aucun'}")

    # ================================================================
    # MODE VISUEL : Préparer les médias vidéo si nécessaire
    # ================================================================
    # Le choix fait dans l'interface appartient au projet et ne doit pas être
    # remplacé silencieusement par le réglage global.
    mode_visuel = data.get("mode_visuel", config.get("mode_visuel", "images"))
    if nocturnal:
        mode_visuel = "videos"
    medias_info = None
    videos_data = []

    # Si le mode inclut des vidéos, préparer la bibliothèque média
    if mode_visuel in ("videos", "mix", "intelligent"):
        try:
            duree_totale = sum(get_duree_audio(
                os.path.join(project_path, "audio", f"{ch['id']}.wav")
            ) for ch in chapitres if os.path.exists(
                os.path.join(project_path, "audio", f"{ch['id']}.wav")
            ))
            if duree_totale == 0:
                duree_totale = 3600  # fallback 1h

            lib = MediaLibrary(config)
            medias_info = lib.preparer_medias_pour_projet(
                sujet=data.get("sujet", "Vidéo"),
                duree_secondes=duree_totale,
                mode_visuel=mode_visuel,
                langue=langue,
                projet_id=data.get("id", "projet"),
                visual_style=data.get("visual_style", "default"),
            )
            videos_data = medias_info.get("videos", [])
            log(f"{len(videos_data)} vidéos disponibles pour ce projet")
        except Exception as e:
            if nocturnal:
                raise RuntimeError(f"Prière nocturne : préparation des scènes impossible : {e}") from e
            log(f"Erreur préparation médias vidéo: {e}")
            log("Fallback: mode images uniquement")
            mode_visuel = "images"
    else:
        mode_visuel = "images"

    data["etapes"]["video"] = "en_cours"
    ecrire_json(pjson, data)

    # ================================================================
    # MAPPING VISUEL SÉMANTIQUE (script_analysis.py) + FALLBACK
    # ================================================================
    # Lire le mapping sémantique généré par pipeline.py (script_analysis)
    visual_mapping = get_visual_mapping(project_path)
    if nocturnal:
        # A stale semantic mapping must never bypass this project's style.
        visual_mapping = {}
        if not videos_data:
            raise RuntimeError("Prière nocturne : aucun clip validé disponible")
        videos_data = [videos_data[i % len(videos_data)] for i in range(len(chapitres))]
    if visual_mapping:
        log(f"Mapping sémantique chargé: {len(visual_mapping)} chapitres")

    # Ancien mapping explicite (Phase 4) pour compatibilité si pas de mapping sémantique
    video_mapping = {}
    if not visual_mapping and mode_visuel in ("videos", "mix", "intelligent") and videos_data:
        video_mapping = ({ch["id"]: videos_data[i] for i, ch in enumerate(chapitres)} if nocturnal
                         else _map_videos_to_chapters(videos_data, chapitres, project_path, data, config))
        log(f"Mapping vidéo (fallback): {len(video_mapping)} chapitres sur {len(chapitres)} mappés")

    segments_ok = []
    index_video = 0  # compteur pour alterner les vidéos (fallback séquentiel)
    force_segments = "--force-segments" in sys.argv
    if force_segments:
        log("Régénération forcée des segments : les pistes audio des clips externes seront écartées.")

    for i, ch in enumerate(chapitres):
        ch_id      = ch["id"]
        audio_path = os.path.join(project_path, "audio", f"{ch_id}.wav")
        srt_path   = os.path.join(project_path, "audio", f"{ch_id}.srt")
        seg_output = os.path.join(temp_dir, f"seg_{ch_id}.mp4")
        style_marker = Path(seg_output).with_suffix(".visual.json")
        expected_style = {"style": STYLE, "source": video_mapping.get(ch_id, {}).get("chemin"), "version": 1}
        style_matches = True
        if nocturnal:
            try:
                style_matches = json.loads(style_marker.read_text(encoding="utf-8")) == expected_style
            except (OSError, ValueError):
                style_matches = False

        if os.path.exists(seg_output) and not force_segments and style_matches:
            if _segment_utilise_le_tts_attendu(seg_output, audio_path):
                log(f"{ch_id} deja existe et son TTS est valide.")
                segments_ok.append(seg_output)
                continue
            log(f"{ch_id} segment invalide (audio de clip ou format différent) : régénération.")
            try:
                os.remove(seg_output)
            except OSError:
                log(f"{ch_id} impossible de supprimer le segment invalide.")
                continue

        if not os.path.exists(audio_path):
            log(f"{ch_id} audio manquant.")
            continue

        # NOUVEAU : Utiliser le mapping sémantique unifié
        if visual_mapping:
            # Le mapping sémantique contient déjà le choix image/vidéo
            mapping = visual_mapping.get(ch_id)
            if mapping:
                chemin = mapping.get("chemin", "")
                mtype = mapping.get("type", "image")
                if chemin and os.path.exists(os.path.join(project_path, chemin)):
                    if mtype == "video":
                        log(f"Segment {i+1}/{len(chapitres)} : {ch_id} [VIDEO] (sémantique, score={mapping.get('score', 0):.2f})")
                        ok = construire_segment_video(
                            os.path.join(project_path, chemin), audio_path, srt_path, seg_output,
                            resolution, style_st, config,
                            logo_path, langue, nom_chaine,
                            crf=crf, preset=preset, job_id=job_id
                        )
                    else:
                        # Zoompan desactive si qualite rapide
                        if not use_zoompan:
                            kb = "aucun"
                        else:
                            kb = random.choice(EFFETS_KENBURNS) if kenburns == "aleatoire" else kenburns
                        log(f"Segment {i+1}/{len(chapitres)} : {ch_id} [IMAGE] (sémantique, score={mapping.get('score', 0):.2f}) [{kb}]")
                        ok = construire_segment(
                            os.path.join(project_path, chemin), audio_path, srt_path, seg_output,
                            kb, particules, style_st, resolution,
                            logo_path, langue, nom_chaine,
                            crf=crf, preset=preset, config=config, job_id=job_id
                        )
                    if ok:
                        segments_ok.append(seg_output)
                        log(f"{ch_id} OK")
                    else:
                        log(f"{ch_id} ECHEC")
                    continue
                else:
                    log(f"  {ch_id}: mapping sémantique invalide (fichier absent), fallback")

        # FALLBACK : Ancien comportement (mapping explicite + séquentiel)
        utiliser_video = _decider_mode_segment(
            mode_visuel, i, len(chapitres), index_video, videos_data,
            images_data, medias_info
        )

        # Récupérer la vidéo assignée à ce chapitre (mapping explicite ou fallback)
        video_item = video_mapping.get(ch_id)
        if utiliser_video and video_item:
            # SEGMENT VIDÉO avec mapping explicite
            video_path = video_item["chemin"]

            if not os.path.exists(video_path):
                log(f"{ch_id} vidéo assignée manquante ({video_item.get('nom')}), fallback image")
                utiliser_video = False
            else:
                log(f"Segment {i+1}/{len(chapitres)} : {ch_id} [VIDEO] ({video_item.get('theme', '?')})")

                ok = construire_segment_video(
                    video_path, audio_path, srt_path, seg_output,
                    resolution, style_st, config,
                    logo_path, langue, nom_chaine,
                    crf=crf, preset=preset, job_id=job_id
                )
        elif utiliser_video and index_video < len(videos_data):
            # Fallback séquentiel si pas de mapping explicite
            video_item = videos_data[index_video]
            video_path = video_item["chemin"]

            if not os.path.exists(video_path):
                log(f"{ch_id} vidéo manquante, fallback image")
                utiliser_video = False
            else:
                index_video += 1
                log(f"Segment {i+1}/{len(chapitres)} : {ch_id} [VIDEO] (fallback séquentiel)")

                ok = construire_segment_video(
                    video_path, audio_path, srt_path, seg_output,
                    resolution, style_st, config,
                    logo_path, langue, nom_chaine,
                    crf=crf, preset=preset, job_id=job_id
                )

        if not utiliser_video:
            if nocturnal:
                raise RuntimeError(f"Prière nocturne : clip manquant pour {ch_id}, aucune image hors ambiance substituée")
            # SEGMENT IMAGE (comportement existant)
            img_rel = choisir_image(images_data, i - index_video)
            if not img_rel: continue

            img_path = os.path.join(project_path, img_rel)
            if not os.path.exists(img_path): continue

            # Zoompan desactive si qualite rapide
            if not use_zoompan:
                kb = "aucun"
            else:
                kb = random.choice(EFFETS_KENBURNS) if kenburns == "aleatoire" else kenburns
            log(f"Segment {i+1}/{len(chapitres)} : {ch_id} [{kb}]")

            ok = construire_segment(
                img_path, audio_path, srt_path, seg_output,
                kb, particules, style_st, resolution,
                logo_path, langue, nom_chaine,
                crf=crf, preset=preset, config=config, job_id=job_id
            )
        if ok:
            if nocturnal:
                style_marker.write_text(json.dumps(expected_style), encoding="utf-8")
            segments_ok.append(seg_output)
            log(f"{ch_id} OK")
        else:
            log(f"{ch_id} ECHEC")

    if not segments_ok:
        log("Aucun segment. Arret.")
        # CORRIGE 08/08 : sys.exit(1) n'etait pas attrape par les except Exception
        # (SystemExit herite de BaseException) -> le thread pipeline/completer
        # mourait sans appeler progress_fin -> job fige a 75% pour toujours.
        # On leve une Exception normale pour que l'appelant marque l'echec.
        raise RuntimeError("Aucun segment video produit (audio/images/ffmpeg)")
    if data.get("duration_mode") == "exact" and len(segments_ok) != len(data.get("chapitres", [])):
        raise RuntimeError("Montage incomplet : un chapitre manque. La durée exacte ne doit pas masquer une partie absente.")

    # Assemble the rendered sequence's subtitles before intro insertion and
    # retiming. Shotcut's separate source timeline must not replace this file.
    from modules.video.gen_shotcut import lire_srt, decaler_srt, fusionner_srt
    subtitle_items, subtitle_offset = [], 0.0
    for segment in segments_ok:
        chapter_id = Path(segment).stem.removeprefix("seg_")
        source_srt = Path(project_path) / "audio" / f"{chapter_id}.srt"
        if source_srt.is_file():
            subtitle_items.append({"srt": decaler_srt(lire_srt(source_srt), subtitle_offset)})
        subtitle_offset += get_duree_audio(segment)
    rendered_srt = Path(project_path) / "subtitles" / "subtitles_global.srt"
    rendered_srt.parent.mkdir(parents=True, exist_ok=True)
    rendered_srt.write_text(fusionner_srt(subtitle_items), encoding="utf-8")

    # Kdenlive remplace par Shotcut

    log(f"Fusion {len(segments_ok)} segments...")
    video_brute  = os.path.join(temp_dir, "video_brute.mp4")
    # Utiliser le nom lisible (sujet) pour le nom de la vidéo finale
    nom_lisible = nom_fichier_sur(data.get("nom_lisible") or data.get("sujet") or "video")
    video_finale = os.path.join(export_dir, f"{nom_lisible}_final.mp4")
    if not fusionner_videos(segments_ok, video_brute, temp_dir, job_id=job_id):
        raise RuntimeError("Échec de la fusion des segments vidéo")

    music_file = choisir_musique(str(paths.MUSIC_DIR), project_path)
    mixage_musique_ok = False
    try:
        if music_file:
            log(f"Musique : {os.path.basename(music_file)}")
            # Récupérer les paramètres audio depuis config
            voice_vol = config.get("voice_volume", 1.0)
            music_vol = config.get("music_volume", 0.10)
            reverb = config.get("reverb_level", 0.3)
            delay = config.get("delay_level", 0.2)
            eq_preset = config.get("eq_preset", "normal")
            log(f"Paramètres audio: voix={voice_vol:.1f}x, musique={music_vol:.2f}, reverb={reverb}, delay={delay}, eq={eq_preset}")
            ok_m = ajouter_musique(video_brute, music_file, video_finale,
                                   music_vol, voice_vol, reverb, delay, eq_preset,
                                   job_id=job_id, config=config)
            if not ok_m:
                raise RuntimeError("FFmpeg n'a pas produit le mix voix + musique")
            mixage_musique_ok = True
        else:
            log("Pas de musique — export de la vidéo voix seule.")
    except Exception as e:
        # Une musique demandée est une dépendance du rendu final : ne jamais
        # masquer son échec par une vidéo voix seule.
        raise RuntimeError(f"Mixage musique échoué: {e}")

    # Sans musique disponible, le rendu voix seule reste le comportement
    # explicite. Si une musique existait, l'échec a déjà été levé ci-dessus.
    if not os.path.exists(video_finale) or os.path.getsize(video_finale) == 0:
        shutil.copy(video_brute, video_finale)

    shutil.rmtree(temp_dir, ignore_errors=True)

    # Touche humaine : ajouter la voix reelle de l'utilisateur en debut de video
    body_seconds = get_duree_audio(video_finale)
    intro_result = ajouter_intro_humaine(project_path, video_finale)

    # Report the measured final duration, including the personal introduction.
    # A word-count estimate must never be presented as an exact rendered duration.
    measured_seconds = get_duree_audio(video_finale)
    requested_seconds = float(data.get("duree_cible_minutes") or data.get("meta", {}).get("duree_cible") or 0) * 60
    if data.get("duration_mode") == "exact":
        from modules.video.exact_duration import fit_duration
        if data.get("intro_mode") == "human_selected" and not intro_result:
            raise RuntimeError("Introduction personnelle manquante : rendu exact et upload annulés.")
        intro_seconds = max(0, measured_seconds - body_seconds) if intro_result else 0
        log("Ajustement et contrôle de la durée exacte (introduction préservée)...")
        try:
            data["duration_report"] = fit_duration(
                video_finale, requested_seconds, intro=intro_seconds,
                ffmpeg=FFMPEG, ffprobe=FFPROBE, run=_run_ffmpeg, job_id=job_id,
                subtitle=Path(project_path) / "subtitles" / "subtitles_global.srt")
        except Exception as exc:
            data["duration_report"] = {"requested_seconds": requested_seconds,
                                       "actual_seconds": measured_seconds, "error": str(exc),
                                       "within_one_second": False}
            data["etapes"]["video"] = "erreur"
            ecrire_json(pjson, data)
            raise
        measured_seconds = data["duration_report"]["actual_seconds"]
    data["duration_report"] = {
        **data.get("duration_report", {}),
        "requested_seconds": requested_seconds,
        "actual_seconds": measured_seconds,
        "difference_seconds": round(measured_seconds - requested_seconds, 3) if requested_seconds else None,
        "includes_intro": True,
        "within_one_second": bool(requested_seconds and abs(measured_seconds - requested_seconds) <= 1),
    }
    if requested_seconds and abs(measured_seconds - requested_seconds) > 1:
        log(f"Durée mesurée, introduction comprise : {measured_seconds:.1f}s ; "
            f"objectif : {requested_seconds:.1f}s. La durée exacte n'est pas atteinte.")

    # HyperFrames ne remplace jamais le montage FFmpeg : il ajoute une
    # finition HTML/CSS animée aux exports courts compatibles. Un échec ou un
    # rendu trop long conserve la vidéo déjà validée, sans casser le pipeline.
    try:
        hyperframes_result = render_finish(
            video_finale, project_path, data,
            duration_seconds=measured_seconds,
            config=config,
            log=lambda message: log(message, job_id),
        )
        data["hyperframes"] = hyperframes_result
        if hyperframes_result.get("status") == "rendered":
            measured_seconds = get_duree_audio(video_finale)
            data["duration_report"]["actual_seconds"] = measured_seconds
            log(f"HyperFrames : finition appliquée ({hyperframes_result.get('preset')}).", job_id)
        elif hyperframes_result.get("status") == "fallback":
            log(f"HyperFrames : secours FFmpeg conservé ({hyperframes_result.get('reason', 'erreur inconnue')}).", job_id)
        else:
            log(f"HyperFrames : {hyperframes_result.get('status')} ({hyperframes_result.get('reason', '')}).", job_id)
    except Exception as exc:
        # Cette couche est décorative : aucune vidéo terminée ne doit échouer
        # simplement parce qu'un rendu navigateur n'est pas disponible.
        data["hyperframes"] = {"status": "fallback", "reason": str(exc)}
        log(f"HyperFrames : exception non bloquante, FFmpeg conservé ({exc}).", job_id)

    data["etapes"]["video"] = "termine"
    data["mixage_musique"] = mixage_musique_ok
    data["fichier_final"]   = f"export/video/{nom_lisible}_final.mp4"
    ecrire_json(pjson, data)

    taille = os.path.getsize(video_finale) / (1024*1024)
    log(f"Video finale : {video_finale}")
    log(f"Taille       : {taille:.1f} Mo")
    log("VIDEO TERMINEE !")

    # Verification Whisper post-traitement
    if config.get("verification_enabled", True):
        log("\n=== VERIFICATION AUDIO WHISPER ===")
        try:
            result_whisper = verifier_audio_avec_whisper(project_path, config)
            if result_whisper.get("problemes", 0) > 0:
                log(f"⚠  {result_whisper['problemes']} segments problématiques")
            else:
                log("✅ Vérification audio OK")
        except Exception as e:
            log(f"Erreur vérification: {e}")
    else:
        log("Vérification Whisper désactivée")

    # Generer projet Shotcut automatiquement
    log("Generation projet Shotcut...")
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "gen_shotcut",
            str(paths.MODULES_DIR / "video" / "gen_shotcut.py")
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.generer_mlt(project_path, auto=True)
        log("Projet Shotcut cree !")
    except Exception as e:
        log(f"Shotcut erreur : {e}")

if __name__ == "__main__":
    main()
