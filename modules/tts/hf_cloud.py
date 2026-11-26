"""Synthèse vocale distante via une infrastructure Hugging Face contrôlée.

Un token ``Inference Providers`` donne accès aux modèles texte proposés par les
providers partenaires, mais ne garantit pas un modèle TTS. Pour la synthèse
vocale stable (notamment en français), Studio IA utilise donc un Inference
Endpoint ou un Space API appartenant au compte de l'utilisateur. Aucun moteur
local ou service vocal tiers ne doit être démarré en remplacement.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
import json
import hashlib
import os
import tempfile
import time
import wave
import re


class HuggingFaceTTSError(RuntimeError):
    """Une voix Hugging Face n'a pas pu être générée."""


class HuggingFaceWaitCancelled(HuggingFaceTTSError):
    """L'utilisateur a arrêté un pipeline pendant l'attente du Space public."""


class HuggingFaceLocalFallbackRequested(HuggingFaceTTSError):
    """L'utilisateur a demandé de reprendre immédiatement avec XTTS local."""


_ZERO_GPU_QUOTA_CACHE = {"key": "", "checked_at": 0.0, "remaining": None}


def _zero_gpu_remaining(config: dict[str, Any]) -> float | None:
    """Lit brièvement le quota personnel avant d'y basculer; None si illisible."""
    import requests

    hf = config.get("huggingface") or {}
    tts = config.get("tts") or {}
    token = str(hf.get("api_key") or tts.get("hf_api_key") or "").strip()
    if not token:
        return None
    cache_key = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = time.monotonic()
    if _ZERO_GPU_QUOTA_CACHE["key"] == cache_key and now - _ZERO_GPU_QUOTA_CACHE["checked_at"] < 30:
        return _ZERO_GPU_QUOTA_CACHE["remaining"]
    try:
        response = requests.get(
            "https://huggingface.co/api/spaces/zero-gpu/quota",
            headers={"Authorization": f"Bearer {token}"}, timeout=12,
        )
        response.raise_for_status()
        raw = response.json()
        remaining = max(0.0, float(raw.get("remaining", raw.get("current", 0)) or 0))
        _ZERO_GPU_QUOTA_CACHE.update(key=cache_key, checked_at=now, remaining=remaining)
        return remaining
    except Exception:
        return None


def _tts_settings(config: dict[str, Any]) -> tuple[str, str, str]:
    tts = config.get("tts") or {}
    hf = config.get("huggingface") or {}
    token = str(hf.get("api_key") or tts.get("hf_api_key") or "").strip()
    endpoint = str(tts.get("hf_endpoint_url") or "").strip().rstrip("/")
    model = str(tts.get("hf_model") or "").strip()
    return token, endpoint, model


def _qwen_space_audio(text: str, config: dict[str, Any], base_url: str | None = None,
                      authenticated: bool = True, timeout_seconds: int = 300) -> bytes:
    """Appelle le Space Qwen avec une voix nommée fixe ou l'ancien Voice Design."""
    import requests

    tts = config.get("tts") or {}
    token = str((config.get("huggingface") or {}).get("api_key") or tts.get("hf_api_key") or "").strip()
    base = str(base_url or tts.get("hf_space_url") or "https://qwen-qwen3-tts.hf.space").rstrip("/")
    # Le Space Qwen propose une langue d'interface. Certains créoles ne sont
    # pas encore listés ; le français garde alors une prononciation caribéenne
    # plus stable tandis que le texte et la direction vocale restent créoles.
    language = str(tts.get("hf_language") or "French").strip() or "French"
    mode = str(tts.get("hf_mode") or "qwen_voice_design").lower()
    if mode == "qwen_voice_clone":
        voice_id = str(tts.get("hf_voice_id") or "").strip()
        if voice_id not in {"01", "02", "04", "06", "07", "08"}:
            raise HuggingFaceTTSError("Identifiant de voix Hugging Face préférée invalide.")
        api_name = "generate_preferred_voice"
        payload = [text, language, voice_id]
    elif mode == "qwen_custom_voice":
        speaker = str(tts.get("hf_voice_speaker") or "Uncle_Fu").strip()
        instruction = str(tts.get("hf_voice_instruction") or "Speak calmly and clearly.").strip()
        api_name = "generate_custom_voice"
        payload = [text, language, speaker, instruction]
        # Le Space public Qwen expose aussi un sélecteur de taille du modèle;
        # notre Space ZeroGPU privé ne charge que 1.7B et expose quatre entrées.
        if not authenticated:
            payload.append("1.7B")
    else:
        description = str(tts.get("hf_voice_description") or (
            "A calm mature French male voice, warm and deep, speaking slowly like a peaceful prayer."
        ))
        api_name = "generate_voice_design"
        payload = [text, language, description]
    try:
        started = requests.post(
            f"{base}/gradio_api/call/{api_name}",
            headers={"Authorization": f"Bearer {token}"} if token and authenticated else {},
            json={"data": payload}, timeout=min(60, timeout_seconds),
        )
        started.raise_for_status()
        event_id = str(started.json()["event_id"])
        stream = requests.get(
            f"{base}/gradio_api/call/{api_name}/{event_id}",
            headers={"Authorization": f"Bearer {token}"} if token and authenticated else {}, stream=True, timeout=timeout_seconds,
        )
        stream.raise_for_status()
        file_url = ""
        for line in stream.iter_lines(decode_unicode=True):
            if line.startswith("data: "):
                data = json.loads(line[6:])
                # Gradio peut émettre ``data: null`` pendant l'allocation
                # ZeroGPU avant l'évènement final contenant le fichier.
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    file_url = str(data[0].get("url") or data[0].get("path") or "")
                    if file_url:
                        break
        if not file_url:
            raise HuggingFaceTTSError("Le Space Qwen n'a pas retourné de fichier audio.")
        audio = requests.get(file_url, headers={"Authorization": f"Bearer {token}"} if token and authenticated else {}, timeout=120)
        audio.raise_for_status()
        return audio.content
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise HuggingFaceTTSError(f"Voix Qwen Hugging Face indisponible : {exc}") from exc


def _voice_lock_path(output_path: Path) -> Path | None:
    return output_path.parent / "tts_provider_lock.json" if output_path.parent.name.lower() == "audio" else None


def _read_voice_lock(output_path: Path) -> dict[str, Any]:
    path = _voice_lock_path(output_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _write_hf_voice_lock(output_path: Path, **values: Any) -> None:
    """Verrouille une voix Qwen et une route HF pour tout le projet."""
    path = _voice_lock_path(output_path)
    if not path:
        return
    try:
        old = _read_voice_lock(output_path)
        # Ne jamais remplacer le verrou XTTS si un fallback a déjà eu lieu.
        if old.get("engine") == "xtts":
            return
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({**old, **values}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        print(f"[TTS HF] Verrou de voix non sauvegardé : {exc}")


def _qwen_with_retry(text: str, config: dict[str, Any], base_url: str, authenticated: bool,
                     attempts: int, label: str, timeout_seconds: int = 300) -> bytes:
    """Réessaie progressivement sans marteler un Space occupé."""
    delays = (15, 30, 60, 120, 300, 600)
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            return _qwen_space_audio(text, config, base_url, authenticated, timeout_seconds)
        except Exception as exc:
            last_error = exc
            message = str(exc).lower()
            quota_error = "quota" in message and any(marker in message for marker in ("zerogpu", "zero gpu", "gpu"))
            if quota_error or (
                "zerogpu" in label.lower() and "429" in message
            ):
                raise HuggingFaceTTSError(
                    f"Quota ou limite ZeroGPU atteinte sur {label}. Les morceaux déjà générés sont conservés; "
                    "reprends ce projet lorsque le quota sera renouvelé."
                ) from exc
            if attempt + 1 >= max(1, attempts):
                break
            delay = delays[min(attempt, len(delays) - 1)]
            print(f"[TTS HF] {label} occupé/indisponible — nouvelle tentative dans {delay}s ({attempt + 1}/{attempts})")
            time.sleep(delay)
    raise HuggingFaceTTSError(f"{label} n'a pas répondu après {attempts} tentative(s) : {last_error}")


def _is_transient_public_error(error: Exception) -> bool:
    """Identifie les indisponibilités temporaires du Space public, pas les erreurs de requête."""
    message = str(error).lower()
    if re.search(r"\b(408|425|429|500|502|503|504)\b", message):
        return True
    return any(marker in message for marker in (
        "connecttimeout", "readtimeout", "timed out", "timeout",
        "connectionerror", "connection reset", "remote end closed",
        "name resolution", "temporary failure", "max retries exceeded",
        "network is unreachable", "failed to establish a new connection",
        # Le Space Qwen public peut terminer une requête Gradio sans fichier
        # lorsque le Space dort, est en surcharge ou perd son worker. Cette
        # réponse était auparavant classée comme erreur permanente : après
        # l'épuisement ZeroGPU, cela faisait échouer le pipeline au lieu
        # d'entrer dans la veille avec nouvelles tentatives toutes les 5 min.
        "n'a pas retourné de fichier audio", "n’a pas retourné de fichier audio",
        "did not return an audio file", "no audio file was returned",
    ))


def _raise_if_cancelled_for_project(project_id: str) -> None:
    """Rend l'attente longue annulable par le bouton d'arrêt de Studio IA."""
    try:
        from modules.automation.progress import get as get_progress
        from modules.automation.cancellation import is_job_cancelled
        state = get_progress()
        if state.get("project_id") == project_id and state.get("job_id") and is_job_cancelled(state["job_id"]):
            raise HuggingFaceWaitCancelled("Attente Hugging Face annulée à la demande de l’utilisateur.")
    except HuggingFaceTTSError:
        raise
    except Exception:
        # L'annulation ne doit pas devenir une nouvelle cause d'échec TTS.
        return


def _public_space_audio_waiting(text: str, config: dict[str, Any], base_url: str,
                                on_route=None, project_id: str = "",
                                first_error: Exception | None = None,
                                route: str = "personal_then_public", provider: str = "public_space",
                                authenticated: bool = False, target: Path | None = None) -> bytes:
    """Attend une panne réseau réversible, puis réessaie la même source HF.

    Le Space public peut dormir, être surchargé ou perdre temporairement le réseau.
    Les erreurs de configuration/entrée (400, 401, 403, 404, 422) restent fatales
    afin de ne pas laisser un pipeline attendre indéfiniment pour une faute fixe.
    """
    interval = 5 * 60
    attempt = 1 if first_error is not None else 0
    last_error = first_error
    while True:
        if last_error is None:
            attempt += 1
            try:
                label = "Space public Qwen" if provider == "public_space" else "ZeroGPU personnel"
                return _qwen_with_retry(text, config, base_url, authenticated, 1, label)
            except Exception as exc:
                if not _is_transient_public_error(exc):
                    raise
                last_error = exc
        retry_at = time.time() + interval
        message = (
            f"{provider} Hugging Face indisponible (essai {attempt}). "
            "Le pipeline attend et réessaiera automatiquement dans 5 minutes; "
            "les morceaux audio déjà terminés sont conservés."
        )
        if on_route:
            on_route(state="waiting_provider", provider=provider, route=route,
                     retry_at=retry_at, retry_interval_seconds=interval,
                     error=str(last_error), message=message)
        print(f"[TTS HF] {message}")
        for _ in range(interval):
            _raise_if_cancelled_for_project(project_id)
            if target and _read_runtime_status(target).get("fallback_requested"):
                _write_runtime_status(target, fallback_requested=False)
                raise HuggingFaceLocalFallbackRequested(
                    "XTTS_FALLBACK_REQUIRED: bascule locale demandée pendant l'attente Hugging Face."
                )
            time.sleep(1)
        last_error = None


def _haitian_creole_audio(text: str, config: dict[str, Any]) -> bytes:
    """Appelle exclusivement le modele creole haitien du Space personnel."""
    import requests

    tts = config.get("tts") or {}
    token = str((config.get("huggingface") or {}).get("api_key") or tts.get("hf_api_key") or "").strip()
    base = str(tts.get("hf_space_url") or "").strip().rstrip("/")
    if not base:
        raise HuggingFaceTTSError("Le Space personnel creole haitien n'est pas configure.")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        started = requests.post(
            f"{base}/gradio_api/call/generate_haitian_creole",
            headers=headers, json={"data": [text]}, timeout=90,
        )
        started.raise_for_status()
        event_id = str(started.json()["event_id"])
        stream = requests.get(
            f"{base}/gradio_api/call/generate_haitian_creole/{event_id}",
            headers=headers, stream=True, timeout=360,
        )
        stream.raise_for_status()
        file_url = ""
        for line in stream.iter_lines(decode_unicode=True):
            if not line.startswith("data: "):
                continue
            data = json.loads(line[6:])
            if isinstance(data, list) and data and isinstance(data[0], dict):
                file_url = str(data[0].get("url") or "")
                if file_url:
                    break
        if not file_url:
            raise HuggingFaceTTSError("Le modele creole haitien n'a pas retourne d'audio.")
        response = requests.get(file_url, headers=headers, timeout=120)
        response.raise_for_status()
        return response.content
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise HuggingFaceTTSError(f"Voix creole haitien indisponible : {exc}") from exc


def _haitian_creole_with_retry(text: str, config: dict[str, Any]) -> bytes:
    delays = (15, 30, 60, 120)
    last_error: Exception | None = None
    for attempt in range(len(delays) + 1):
        try:
            return _haitian_creole_audio(text, config)
        except Exception as exc:
            last_error = exc
            if attempt >= len(delays):
                break
            delay = delays[attempt]
            print(f"[TTS HF] Modele creole haitien en attente — nouvelle tentative dans {delay}s.")
            time.sleep(delay)
    raise HuggingFaceTTSError(
        "Le modele creole haitien personnel n'a pas repondu. Il n'a pas ete remplace "
        f"par une voix francaise. Detail : {last_error}"
    )


def _vits_haitian_creole_audio(text: str, config: dict[str, Any]) -> bytes:
    """Voix VITS créole haïtien depuis le Space d'audition personnel."""
    import requests

    tts = config.get("tts") or {}
    token = str((config.get("huggingface") or {}).get("api_key") or tts.get("hf_api_key") or "").strip()
    base = str(tts.get("hf_vits_space_url") or "https://zach509-studioia-kreyol-vits.hf.space").rstrip("/")
    speaker = str(tts.get("hf_vits_speaker") or "SPEAKER_00_Haitian Creole")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        started = requests.post(
            f"{base}/gradio_api/call/generate_haitian_vits",
            headers=headers, json={"data": [text, speaker]}, timeout=90,
        )
        started.raise_for_status()
        event_id = str(started.json()["event_id"])
        stream = requests.get(
            f"{base}/gradio_api/call/generate_haitian_vits/{event_id}",
            headers=headers, stream=True, timeout=360,
        )
        stream.raise_for_status()
        file_url = ""
        for line in stream.iter_lines(decode_unicode=True):
            if line.startswith("data: "):
                data = json.loads(line[6:])
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    file_url = str(data[0].get("url") or "")
                    if file_url:
                        break
        if not file_url:
            raise HuggingFaceTTSError("La voix VITS créole n'a pas retourné d'audio.")
        response = requests.get(file_url, headers=headers, timeout=120)
        response.raise_for_status()
        return response.content
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise HuggingFaceTTSError(f"Voix VITS créole indisponible : {exc}") from exc


def _vits_haitian_creole_with_retry(text: str, config: dict[str, Any]) -> bytes:
    delays = (15, 30, 60, 120)
    last_error: Exception | None = None
    for attempt in range(len(delays) + 1):
        try:
            return _vits_haitian_creole_audio(text, config)
        except Exception as exc:
            last_error = exc
            if attempt >= len(delays):
                break
            time.sleep(delays[attempt])
    raise HuggingFaceTTSError(f"La voix VITS créole n'a pas répondu : {last_error}")


def _qwen_audio_with_route(text: str, config: dict[str, Any], on_route=None,
                           preferred_provider: str = "", project_id: str = "",
                           runtime_target: Path | None = None) -> bytes:
    """Appelle les Spaces Hugging Face selon la route publique/personnelle choisie."""
    tts = config.get("tts") or {}
    route = str(tts.get("hf_voice_route") or "personal_then_public").lower()
    personal = str(tts.get("hf_space_url") or "").strip()
    public = str(tts.get("hf_public_space_url") or "https://qwen-qwen3-tts.hf.space").strip()
    # La route publique effectue un appel initial puis, si les deux sources
    # échouent temporairement, les sondages persistants sont espacés de 5 min.
    public_retries = 1
    routes = {
        "public_then_personal": [("public_space", public, False, public_retries), ("personal_zerogpu", personal, True, 1)],
        "personal_then_public": [("personal_zerogpu", personal, True, 1), ("public_space", public, False, public_retries)],
        "public": [("public_space", public, False, public_retries)],
        "personal": [("personal_zerogpu", personal, True, 1)],
    }
    selected = routes.get(route)
    if not selected:
        raise HuggingFaceTTSError(f"Route Hugging Face inconnue : {route}")
    # Les voix préférées sont des références personnelles enregistrées dans
    # le Space privé. Le Space public n'a ni ces références ni leur endpoint.
    if str((config.get("tts") or {}).get("hf_mode") or "").lower() == "qwen_voice_clone":
        selected = [item for item in selected if item[0] == "personal_zerogpu"]
        if not selected:
            raise HuggingFaceTTSError(
                "Cette voix Hugging Face personnalisée exige le Space privé ZeroGPU."
            )
    # Quand le quota ZeroGPU est déjà à zéro, éviter le Space public qui peut
    # rester en attente plusieurs minutes : le moteur appelant basculera alors
    # immédiatement le chapitre complet sur XTTS local.
    if ((bool(tts.get("hf_xtts_fallback_enabled", True)) or not bool(tts.get("hf_wait_for_network", False)))
            and route in {"personal", "personal_then_public"}):
        remaining = _zero_gpu_remaining(config)
        if remaining is not None and remaining <= 0:
            raise HuggingFaceTTSError(
                "XTTS_FALLBACK_REQUIRED: quota ZeroGPU personnel épuisé; "
                "bascule immédiate vers XTTS local."
            )
    if preferred_provider:
        # Une voix Qwen est décrite à chaque requête. Passer du Space personnel
        # au Space public au milieu d'un chapitre peut changer le timbre. Une
        # fois le premier morceau réussi, on garde exactement le même
        # fournisseur; s'il tombe, l'appelant reprend le chapitre entier en XTTS.
        selected = [item for item in selected if item[0] == preferred_provider]
        if not selected:
            raise HuggingFaceTTSError(
                f"XTTS_FALLBACK_REQUIRED: fournisseur Hugging Face verrouillé indisponible : {preferred_provider}."
            )
    failures = []
    public_transient_error = None
    for index, (provider, base, authenticated, attempts) in enumerate(selected):
        if not base:
            failures.append(f"{provider}: URL absente")
            continue
        if provider == "personal_zerogpu":
            remaining = _zero_gpu_remaining(config)
            if remaining is not None and remaining <= 0:
                message = "Quota ZeroGPU personnel épuisé. Les morceaux déjà générés sont conservés; reprends ce projet après le renouvellement du quota."
                failures.append(f"{provider}: {message}")
                if on_route:
                    on_route(state="provider_failed", provider=provider, route=route, error=message)
                continue
        if on_route:
            on_route(state="connecting", provider=provider, route=route)
        try:
            audio = _qwen_with_retry(
                text, config, base, authenticated, attempts,
                "Space public Qwen" if provider == "public_space" else "ZeroGPU personnel",
                timeout_seconds=(
                    max(15, min(120, int(tts.get("hf_public_fallback_timeout_seconds") or 45)))
                    if provider == "public_space" and bool(tts.get("hf_xtts_fallback_enabled", True))
                    else 300
                ),
            )
            if on_route:
                on_route(state="provider_ready", provider=provider, route=route)
            return audio
        except Exception as exc:
            if isinstance(exc, HuggingFaceWaitCancelled):
                raise
            failures.append(f"{provider}: {exc}")
            transient = _is_transient_public_error(exc)
            if transient and bool(tts.get("hf_wait_for_network", False)):
                remaining = _zero_gpu_remaining(config) if provider == "personal_zerogpu" else None
                quota_available = provider != "personal_zerogpu" or remaining is None or remaining > 0
                if quota_available:
                    return _public_space_audio_waiting(
                        text, config, base, on_route=on_route, project_id=project_id,
                        first_error=exc, route=route, provider=provider,
                        authenticated=authenticated, target=runtime_target,
                    )
            elif transient and not bool(tts.get("hf_wait_for_network", False)):
                raise HuggingFaceTTSError(
                    f"XTTS_FALLBACK_REQUIRED: coupure réseau Hugging Face sur {provider}; "
                    "bascule automatique vers XTTS local."
                ) from exc
            if provider == "public_space" and transient:
                public_transient_error = exc
            if on_route:
                on_route(state="provider_failed", provider=provider, route=route, error=str(exc))
            if index + 1 < len(selected):
                print(f"[TTS HF] {provider} indisponible — tentative sur l'autre route configurée.")
    # Après l'échec des deux sources, une panne temporaire du Space public
    # n'est pas terminale : on garde le pipeline vivant et on le sonde toutes
    # les cinq minutes. Les erreurs fixes (URL, autorisation, requête) restent
    # affichées immédiatement au lieu de bloquer indéfiniment.
    if public_transient_error is not None:
        # Si l'utilisateur a activé le secours XTTS, ne pas laisser le chapitre
        # attendre indéfiniment le Space public : l'appelant pourra reprendre
        # ce chapitre complet en local, sans mélanger deux voix dans le même WAV.
        if bool(tts.get("hf_xtts_fallback_enabled", True)):
            raise HuggingFaceTTSError(
                "XTTS_FALLBACK_REQUIRED: Space public Hugging Face indisponible; "
                "le chapitre courant doit être repris entièrement avec XTTS local."
            ) from public_transient_error
        public_base = next((item[1] for item in selected if item[0] == "public_space"), "")
        if public_base:
            return _public_space_audio_waiting(
                text, config, public_base, on_route=on_route, project_id=project_id,
                first_error=public_transient_error, route=route,
            )
    if preferred_provider and failures:
        raise HuggingFaceTTSError(
            f"XTTS_FALLBACK_REQUIRED: la voix Hugging Face verrouillée ({preferred_provider}) est indisponible. "
            + " | ".join(failures)
        )
    raise HuggingFaceTTSError("Aucune route Hugging Face n'a pu produire ce morceau. " + " | ".join(failures))


def _split_for_qwen(text: str, maximum: int = 420) -> list[str]:
    """Évite de dépasser la taille sûre du Space tout en gardant les phrases."""
    words = (text or "").split()
    chunks, current = [], []
    for word in words:
        proposal = " ".join(current + [word])
        if current and len(proposal) > maximum:
            chunks.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        chunks.append(" ".join(current))
    return chunks or [""]


def _merge_wav_bytes(parts: list[bytes], target: Path) -> None:
    """Assemble les courtes réponses du Space dans un WAV unique."""
    import io
    parameters = None
    frames: list[bytes] = []
    for raw in parts:
        with wave.open(io.BytesIO(raw), "rb") as source:
            current = (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getcomptype())
            if parameters is None:
                parameters = current
            elif current != parameters:
                raise HuggingFaceTTSError("Format audio incohérent retourné par le Space Qwen.")
            frames.append(source.readframes(source.getnframes()))
    if not parameters:
        raise HuggingFaceTTSError("Aucun audio Qwen à assembler.")
    temporary = target.with_name(f".{target.name}.partial")
    try:
        with wave.open(str(temporary), "wb") as output:
            output.setnchannels(parameters[0])
            output.setsampwidth(parameters[1])
            output.setframerate(parameters[2])
            output.setcomptype(parameters[3], "not compressed")
            output.writeframes(b"".join(frames))
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _write_runtime_status(target: Path, **fields) -> None:
    """Persiste l'état du routage pour l'écran Edition et après redémarrage."""
    try:
        from core import paths
        status_path = Path(paths.DATA_DIR) / "hf_tts_status.json"
        status_path.parent.mkdir(parents=True, exist_ok=True)
        project_id = target.parent.parent.name
        try:
            previous = json.loads(status_path.read_text(encoding="utf-8"))
            if not isinstance(previous, dict) or previous.get("project_id") != project_id:
                previous = {}
        except (OSError, ValueError):
            previous = {}
        payload = {**previous, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "project_id": project_id, **fields}
        handle, temporary = tempfile.mkstemp(prefix=".hf_tts_status_", suffix=".tmp", dir=str(status_path.parent))
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, status_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    except Exception:
        pass


def _read_runtime_status(target: Path) -> dict[str, Any]:
    try:
        from core import paths
        status_path = Path(paths.DATA_DIR) / "hf_tts_status.json"
        data = json.loads(status_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("project_id") == target.parent.parent.name else {}
    except Exception:
        return {}


def generate_huggingface_tts(text: str, output_path: str | Path, config: dict[str, Any],
                             voice_key: str | None = None) -> str:
    """Génère un audio uniquement sur Hugging Face.

    ``hf_endpoint_url`` est prioritaire : c'est le chemin fiable pour les
    modèles TTS qui ne sont pas servis par les Inference Providers mutualisés.
    Sans endpoint, un appel ``InferenceClient`` est essayé pour les rares
    modèles TTS pris en charge par un provider, puis une erreur explicite est
    levée — sans fallback ElevenLabs, Edge, XTTS ou Piper.
    """
    # Le profil choisi dans la liste Edition prime sur la voix par défaut de
    # Configuration. Chaque tâche reçoit une copie : aucun profil ne modifie
    # les réglages globaux des autres générations.
    effective_config = dict(config or {})
    effective_tts = dict(effective_config.get("tts") or {})
    selected_voice_key = str(voice_key or "")
    if selected_voice_key.isdigit():
        try:
            from .voix_config import VOIX_DISPONIBLES
            selected_voice_key = str(VOIX_DISPONIBLES.get(selected_voice_key, {}).get("voix") or selected_voice_key)
        except Exception:
            pass
    if not selected_voice_key and str(effective_config.get("tts_voix") or "").isdigit():
        try:
            from .voix_config import VOIX_DISPONIBLES
            selected_voice_key = str(VOIX_DISPONIBLES.get(str(effective_config["tts_voix"]), {}).get("voix") or "")
        except Exception:
            pass
    if selected_voice_key:
        try:
            from .voix_config import get_huggingface_voice_profile
            profile = get_huggingface_voice_profile(selected_voice_key)
        except Exception:
            profile = None
        if profile:
            effective_tts["hf_mode"] = str(profile.get("mode") or "qwen_custom_voice")
            if effective_tts["hf_mode"] == "qwen_voice_clone":
                effective_tts["hf_voice_id"] = str(profile["voice_id"])
                effective_tts["hf_voice_speaker"] = f"Voix préférée {profile['voice_id']}"
            else:
                effective_tts["hf_voice_speaker"] = profile["speaker"]
                effective_tts["hf_voice_instruction"] = profile["instruction"]
            effective_tts["hf_language"] = profile["language"]
    # La génération de production ne crée plus un timbre neuf à chaque appel.
    # Même une ancienne configuration Voice Design est ramenée vers un locuteur fixe.
    if str(effective_tts.get("hf_mode") or "").lower() in {"", "qwen_voice_design", "qwen_custom_voice"}:
        effective_tts["hf_mode"] = "qwen_custom_voice"
        effective_tts["hf_voice_speaker"] = str(effective_tts.get("hf_voice_speaker") or "Uncle_Fu")
        effective_tts["hf_voice_instruction"] = str(
            effective_tts.get("hf_voice_instruction")
            or "Speak calmly and clearly, with a warm, measured narration style."
        )
        effective_tts["hf_language"] = str(effective_tts.get("hf_language") or "French")
    effective_config["tts"] = effective_tts

    token, endpoint, model = _tts_settings(effective_config)
    if not token:
        raise HuggingFaceTTSError("Token Hugging Face absent.")
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tts = effective_config.get("tts") or {}
    mode = str(tts.get("hf_mode") or "").lower()
    if mode == "mms_haitian_creole":
        # Pas de repli Qwen : ce rendu doit rester une voix faite pour le creole.
        target.write_bytes(_haitian_creole_with_retry(text, effective_config))
        if target.stat().st_size <= 44:
            target.unlink(missing_ok=True)
            raise HuggingFaceTTSError("Le modele creole haitien a renvoye un audio vide.")
        return str(target)
    if mode == "vits_haitian_creole":
        target.write_bytes(_vits_haitian_creole_with_retry(text, effective_config))
        if target.stat().st_size <= 44:
            target.unlink(missing_ok=True)
            raise HuggingFaceTTSError("La voix VITS créole a renvoyé un audio vide.")
        return str(target)
    if mode == "qwen_voice_design":
        chunks = _split_for_qwen(text)
        fingerprint = hashlib.sha256(json.dumps({
            "text": text, "voice_key": voice_key or "",
            "language": tts.get("hf_language") or "French",
            "description": tts.get("hf_voice_description") or "", "model": model,
        }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:14]
        pieces = []
        previous_status = _read_runtime_status(target)
        preferred_provider = str(previous_status.get("preferred_provider") or "")
        _write_runtime_status(target, state="running", route=tts.get("hf_voice_route") or "personal_then_public",
                              provider="starting", voice_key=voice_key or "", chunks_completed=0,
                              chunks_total=len(chunks), message="Préparation de l'audio Hugging Face.")
        for index, chunk in enumerate(chunks, 1):
            cached = target.with_name(f"{target.stem}.hf_{fingerprint}_part{index:04d}.wav")
            if cached.is_file() and cached.stat().st_size > 44:
                pieces.append(cached.read_bytes())
                print(f"[TTS HF] Partie {index} déjà prête : reprise sans régénération.")
                _write_runtime_status(target, state="running", route=tts.get("hf_voice_route") or "personal_then_public",
                                      provider="cached", voice_key=voice_key or "", chunk=index,
                                      chunks_completed=len(pieces), chunks_total=len(chunks),
                                      preferred_provider=preferred_provider,
                                      message=f"Morceau {index}/{len(chunks)} récupéré du cache.")
                continue
            last_provider = {"name": ""}
            def on_route(**event):
                if event.get("state") == "provider_ready":
                    last_provider["name"] = str(event.get("provider") or "")
                    event["preferred_provider"] = last_provider["name"]
                _write_runtime_status(target, voice_key=voice_key or "", chunk=index,
                                      chunks_completed=len(pieces), chunks_total=len(chunks), **event)
            try:
                audio_part = _qwen_audio_with_route(chunk, effective_config, on_route=on_route,
                                                    preferred_provider=preferred_provider,
                                                    project_id=target.parent.parent.name,
                                                    runtime_target=target)
                temporary = cached.with_name(f".{cached.name}.partial")
                temporary.write_bytes(audio_part)
                os.replace(temporary, cached)
            except Exception as exc:
                _write_runtime_status(target, state="paused", route=tts.get("hf_voice_route") or "personal_then_public",
                                      provider="unavailable", voice_key=voice_key or "", chunk=index,
                                      chunks_completed=len(pieces), chunks_total=len(chunks), error=str(exc),
                                      message="Arrêt propre; les morceaux déjà sauvegardés restent prêts à la reprise.")
                raise
            pieces.append(audio_part)
            preferred_provider = last_provider["name"] or preferred_provider
            _write_runtime_status(target, state="running", route=tts.get("hf_voice_route") or "personal_then_public",
                                  provider=last_provider["name"] or "saved", voice_key=voice_key or "", chunk=index,
                                  chunks_completed=len(pieces), chunks_total=len(chunks),
                                  preferred_provider=preferred_provider,
                                  message=f"Morceau {index}/{len(chunks)} sauvegardé.")
        _merge_wav_bytes(pieces, target)
        _write_runtime_status(target, state="completed", route=tts.get("hf_voice_route") or "personal_then_public",
                              provider="complete", voice_key=voice_key or "", chunks_completed=len(chunks),
                              chunks_total=len(chunks), message="Audio Hugging Face assemblé et sauvegardé.")
        return str(target)
    if mode in {"qwen_custom_voice", "qwen_voice_clone"}:
        chunks = _split_for_qwen(text)
        speaker = str(tts.get("hf_voice_speaker") or "Uncle_Fu")
        instruction = str(tts.get("hf_voice_instruction") or "Speak calmly and clearly.")
        fingerprint = hashlib.sha256(json.dumps({
            "text": text, "voice_key": selected_voice_key or "", "speaker": speaker,
            "voice_id": tts.get("hf_voice_id") or "",
            "instruction": instruction, "language": tts.get("hf_language") or "French",
            "model": model, "mode": mode,
        }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:14]
        pieces = []
        voice_lock = _read_voice_lock(target)
        same_voice_lock = (
            voice_lock.get("engine") == "huggingface"
            and str(voice_lock.get("voice_key") or "") == str(selected_voice_key or "")
            and str(voice_lock.get("speaker") or "") == speaker
        )
        previous_status = _read_runtime_status(target)
        preferred_provider = (
            str(voice_lock.get("provider") or "") if same_voice_lock
            else str(previous_status.get("preferred_provider") or "")
        )
        _write_runtime_status(target, state="running", route=tts.get("hf_voice_route") or "personal_then_public",
                              provider="starting", voice_key=selected_voice_key or "", speaker=speaker,
                              chunks_completed=0, chunks_total=len(chunks),
                              preferred_provider=preferred_provider,
                              message=f"Voix Hugging Face verrouillée : {speaker}.")
        for index, chunk in enumerate(chunks, 1):
            cached = target.with_name(f"{target.stem}.hf_{fingerprint}_part{index:04d}.wav")
            if cached.is_file() and cached.stat().st_size > 44:
                pieces.append(cached.read_bytes())
                _write_runtime_status(target, state="running", route=tts.get("hf_voice_route") or "personal_then_public",
                                      provider="cached", voice_key=selected_voice_key or "", speaker=speaker,
                                      chunk=index, chunks_completed=len(pieces), chunks_total=len(chunks),
                                      preferred_provider=preferred_provider,
                                      message=f"Morceau {index}/{len(chunks)} récupéré pour la voix fixe {speaker}.")
                continue
            last_provider = {"name": ""}
            def on_route(**event):
                if event.get("state") == "provider_ready":
                    last_provider["name"] = str(event.get("provider") or "")
                    event["preferred_provider"] = last_provider["name"]
                    _write_hf_voice_lock(
                        target, engine="huggingface", provider=last_provider["name"],
                        voice_key=str(selected_voice_key or ""), speaker=speaker,
                        label=str(selected_voice_key or speaker), reason="fixed_qwen_custom_voice",
                        locked_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                    )
                _write_runtime_status(target, voice_key=selected_voice_key or "", speaker=speaker,
                                      chunk=index, chunks_completed=len(pieces),
                                      chunks_total=len(chunks), **event)
            try:
                    audio_part = _qwen_audio_with_route(
                    chunk, effective_config, on_route=on_route,
                    preferred_provider=preferred_provider,
                    project_id=target.parent.parent.name,
                    runtime_target=target,
                )
                temporary = cached.with_name(f".{cached.name}.partial")
                temporary.write_bytes(audio_part)
                os.replace(temporary, cached)
            except Exception as exc:
                _write_runtime_status(target, state="paused", route=tts.get("hf_voice_route") or "personal_then_public",
                                      provider="unavailable", voice_key=selected_voice_key or "", speaker=speaker,
                                      chunk=index, chunks_completed=len(pieces), chunks_total=len(chunks),
                                      error=str(exc), preferred_provider=preferred_provider,
                                      message="Arrêt propre; les morceaux sauvegardés restent prêts à reprendre.")
                raise
            pieces.append(audio_part)
            preferred_provider = last_provider["name"] or preferred_provider
            _write_runtime_status(target, state="running", route=tts.get("hf_voice_route") or "personal_then_public",
                                  provider=last_provider["name"] or "saved", voice_key=selected_voice_key or "",
                                  speaker=speaker, chunk=index, chunks_completed=len(pieces),
                                  chunks_total=len(chunks), preferred_provider=preferred_provider,
                                  message=f"Morceau {index}/{len(chunks)} sauvegardé avec {speaker}.")
        _merge_wav_bytes(pieces, target)
        _write_runtime_status(target, state="completed", route=tts.get("hf_voice_route") or "personal_then_public",
                              provider="complete", voice_key=selected_voice_key or "", speaker=speaker,
                              chunks_completed=len(chunks), chunks_total=len(chunks),
                              preferred_provider=preferred_provider,
                              message=f"Audio assemblé avec la voix fixe {speaker}.")
        return str(target)
    if not model and not endpoint:
        raise HuggingFaceTTSError(
            "Voix Hugging Face non configurée : indique un endpoint TTS Hugging Face "
            "ou un modèle réellement disponible chez un Inference Provider."
        )
    if endpoint:
        import requests

        try:
            response = requests.post(
                endpoint,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"inputs": text},
                timeout=300,
            )
        except requests.RequestException as exc:
            raise HuggingFaceTTSError(f"Endpoint vocal Hugging Face inaccessible : {exc}") from exc
        if not response.ok:
            detail = response.text[:500].strip()
            raise HuggingFaceTTSError(
                f"Endpoint vocal Hugging Face en erreur HTTP {response.status_code}: {detail}"
            )
        audio = response.content
    else:
        try:
            from huggingface_hub import InferenceClient
            audio = InferenceClient(provider="auto", api_key=token, timeout=300).text_to_speech(
                text, model=model
            )
        except Exception as exc:
            raise HuggingFaceTTSError(
                "Le modèle TTS n'est pas disponible via les Inference Providers. "
                "Crée un Hugging Face Inference Endpoint puis renseigne son URL dans Configuration. "
                f"Détail : {exc}"
            ) from exc

    target.write_bytes(audio)
    if target.stat().st_size <= 44:
        target.unlink(missing_ok=True)
        raise HuggingFaceTTSError("Hugging Face a renvoyé un audio vide.")
    return str(target)
