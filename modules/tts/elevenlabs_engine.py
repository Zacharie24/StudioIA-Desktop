"""Client ElevenLabs TTS : sortie WAV normalisée pour le pipeline StudioIA."""
from __future__ import annotations

import subprocess
from pathlib import Path

import requests

from core import paths


API_ROOT = "https://api.elevenlabs.io/v1/text-to-speech"


def _config() -> dict:
    return paths.lire_config()


def is_configured() -> bool:
    return bool(str(_config().get("elevenlabs_api_key") or "").strip())


def list_voices() -> list[dict]:
    """Liste les voix accessibles au compte sans jamais renvoyer la clé API."""
    key = str(_config().get("elevenlabs_api_key") or "").strip()
    if not key:
        raise RuntimeError("Enregistre d'abord la clé API ElevenLabs.")
    response = requests.get("https://api.elevenlabs.io/v2/voices", headers={"xi-api-key": key}, params={"page_size": 100}, timeout=35)
    if not response.ok:
        raise RuntimeError(f"ElevenLabs HTTP {response.status_code}: {response.text[:300]}")
    raw = response.json().get("voices") or []
    result = []
    for item in raw:
        labels = item.get("labels") or {}
        result.append({
            "id": str(item.get("voice_id") or ""), "name": str(item.get("name") or "Voix sans nom"),
            "category": str(item.get("category") or ""), "gender": str(labels.get("gender") or item.get("gender") or ""),
            "accent": str(labels.get("accent") or item.get("accent") or ""),
            "language": str(labels.get("language") or item.get("language") or ""),
            "description": str(item.get("description") or labels.get("description") or ""),
            "preview_url": str(item.get("preview_url") or ""),
        })
    return [voice for voice in result if voice["id"]]


def search_voice_library(language: str = "", gender: str = "") -> list[dict]:
    """Recherche la bibliothèque publique ElevenLabs avec filtres utiles."""
    key = str(_config().get("elevenlabs_api_key") or "").strip()
    if not key:
        raise RuntimeError("Enregistre d'abord la clé API ElevenLabs.")
    params = {"page_size": 50, "sort": "trending"}
    if language: params["language"] = language
    if gender: params["gender"] = gender
    response = requests.get("https://api.elevenlabs.io/v1/shared-voices", headers={"xi-api-key": key}, params=params, timeout=35)
    if not response.ok:
        raise RuntimeError(f"ElevenLabs HTTP {response.status_code}: {response.text[:300]}")
    return [{
        "id": str(v.get("voice_id") or ""), "owner_id": str(v.get("public_owner_id") or ""),
        "name": str(v.get("name") or "Voix sans nom"), "category": str(v.get("category") or ""),
        "gender": str(v.get("gender") or ""), "accent": str(v.get("accent") or ""),
        "language": str(v.get("language") or ""), "description": str(v.get("description") or v.get("descriptive") or ""),
        "preview_url": str(v.get("preview_url") or ""), "shared": True,
    } for v in (response.json().get("voices") or []) if v.get("voice_id") and v.get("public_owner_id")]


def add_library_voice(owner_id: str, voice_id: str, name: str) -> str:
    """Ajoute une voix publique choisie à « My Voices » avant de l'utiliser."""
    key = str(_config().get("elevenlabs_api_key") or "").strip()
    response = requests.post(
        f"https://api.elevenlabs.io/v1/voices/add/{owner_id}/{voice_id}",
        headers={"xi-api-key": key, "content-type": "application/json"}, json={"new_name": name[:100], "bookmarked": True}, timeout=35,
    )
    if not response.ok:
        raise RuntimeError(f"ElevenLabs HTTP {response.status_code}: {response.text[:300]}")
    return str(response.json().get("voice_id") or voice_id)


def normaliser_vitesse(value, default=0.84) -> float:
    """Limite la vitesse à une plage naturelle et sûre pour FFmpeg atempo."""
    try:
        return max(0.70, min(1.15, float(value)))
    except (TypeError, ValueError):
        return default


def generate(text: str, output_wav: str, voice_id: str = "", *, timeout: int = 150,
             speed: float | None = None) -> str:
    """Synthétise en anglais avec ElevenLabs et produit un WAV lisible.

    Le MP3 renvoyé par l'API est temporaire : le pipeline ne reçoit jamais un
    MP3 déguisé en WAV, source classique d'échecs FFmpeg/SRT.
    """
    cfg = _config()
    key = str(cfg.get("elevenlabs_api_key") or "").strip()
    voice_id = str(voice_id or cfg.get("elevenlabs_voice_id") or "").strip()
    model_id = str(cfg.get("elevenlabs_model") or "eleven_multilingual_v2").strip()
    # Une voix de prière doit respirer avec la musique: 0.84 donne une lecture
    # posée tout en restant naturelle. L'utilisateur peut choisir Normal ou
    # Doux dans Configuration, et l'aperçu utilise exactement ce réglage.
    speed = normaliser_vitesse(speed if speed is not None else cfg.get("elevenlabs_speed", 0.84))
    if not key:
        raise RuntimeError("Clé API ElevenLabs absente : Configuration > ElevenLabs TTS.")
    if not voice_id:
        raise RuntimeError("Voice ID ElevenLabs absent : choisis une voix puis copie son Voice ID dans Configuration.")
    if not str(text or "").strip():
        raise RuntimeError("Texte vide pour ElevenLabs.")

    destination = Path(output_wav)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_mp3 = destination.with_suffix(".elevenlabs.tmp.mp3")
    payload = {
        "text": str(text),
        "model_id": model_id,
        "voice_settings": {"stability": 0.58, "similarity_boost": 0.78, "style": 0.18, "use_speaker_boost": True},
    }
    try:
        response = requests.post(
            f"{API_ROOT}/{voice_id}", json=payload,
            headers={"xi-api-key": key, "accept": "audio/mpeg", "content-type": "application/json"},
            params={"output_format": "mp3_44100_128"}, timeout=timeout,
        )
        if not response.ok:
            detail = response.text[:500].replace("\n", " ")
            raise RuntimeError(f"ElevenLabs HTTP {response.status_code}: {detail}")
        if len(response.content) < 1024:
            raise RuntimeError("ElevenLabs a renvoyé un audio vide ou incomplet.")
        temporary_mp3.write_bytes(response.content)
        audio_filters = [f"atempo={speed:.3f}"] if abs(speed - 1.0) > 0.005 else []
        command = [str(paths.FFMPEG), "-y", "-i", str(temporary_mp3), "-vn"]
        if audio_filters:
            command += ["-af", ",".join(audio_filters)]
        command += ["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(destination)]
        result = subprocess.run(
            command,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        )
        if result.returncode != 0 or not destination.exists() or destination.stat().st_size < 4096:
            raise RuntimeError("Conversion WAV ElevenLabs échouée : " + result.stderr[-500:])
        return str(destination)
    finally:
        temporary_mp3.unlink(missing_ok=True)
