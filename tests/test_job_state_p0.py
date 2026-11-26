import json
import subprocess
from pathlib import Path

import pytest

from modules.automation.artifacts import Validation, chapter_set, image_set, project_json, srt_file, text_file
from modules.automation.job_state import JobCancelled, JobStateStore, JobStatus, StepStatus
from modules.lang.language_config import normalize_language, provider_support, select_tts_provider
from modules.lang.text_validation import validate_text
from modules.automation.retry import retry_call


def test_job_state_is_atomic_and_recovers_from_interruption(tmp_path: Path):
    store = JobStateStore(tmp_path, "job-test")
    store.start_step("chapters", "ch01.txt")
    store.finish_step("chapters", "ch01.txt")
    assert json.loads((tmp_path / ".job_state.json").read_text(encoding="utf-8"))["steps"]["chapters"]["status"] == "completed"

    resumed = JobStateStore(tmp_path)
    assert resumed.state.steps["chapters"].last_success == "ch01.txt"
    resumed.fail_step("tts", "service indisponible", recoverable=True)
    assert resumed.state.status == JobStatus.RECOVERABLE.value
    resumed.resume()
    assert resumed.state.status == JobStatus.QUEUED.value


def test_job_only_completes_when_every_step_is_validated(tmp_path: Path):
    store = JobStateStore(tmp_path)
    with pytest.raises(RuntimeError):
        store.complete()
    for step in store.state.steps:
        store.start_step(step)
        store.finish_step(step)
    store.complete()
    assert store.state.status == JobStatus.COMPLETED.value


def test_corrupt_state_is_preserved_and_marked_recoverable(tmp_path: Path):
    (tmp_path / ".job_state.json").write_text("{broken", encoding="utf-8")
    store = JobStateStore(tmp_path)
    assert store.state.status == JobStatus.RECOVERABLE.value
    assert list(tmp_path.glob(".job_state.corrupt.*.json"))


def test_cancellation_prevents_new_task(tmp_path: Path):
    store = JobStateStore(tmp_path)
    store.request_cancel()
    with pytest.raises(JobCancelled):
        store.start_step("tts", "ch05.wav")
    assert store.state.status == JobStatus.CANCEL_REQUESTED.value
    log = tmp_path / "logs" / "job.jsonl"
    assert log.exists()
    assert any(json.loads(line)["event"] == "cancel_requested" for line in log.read_text(encoding="utf-8").splitlines())


def test_chapter_set_detects_missing_and_partial_chapter(tmp_path: Path):
    chapters = tmp_path / "chapters"
    chapters.mkdir()
    (chapters / "ch01.txt").write_text("Texte valable pour le premier chapitre.", encoding="utf-8")
    assert not chapter_set(tmp_path, 2).valid
    (chapters / "ch02.txt").write_text("court", encoding="utf-8")
    assert not chapter_set(tmp_path, 2).valid
    (chapters / "ch02.txt").write_text("Texte valable pour le deuxième chapitre.", encoding="utf-8")
    assert chapter_set(tmp_path, 2).valid


def test_srt_validator_rejects_overlap(tmp_path: Path):
    srt = tmp_path / "audio.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nBonjou\n\n2\n00:00:01,000 --> 00:00:03,000\nAyiti", encoding="utf-8")
    assert not srt_file(srt).valid


def test_project_json_validator(tmp_path: Path):
    path = tmp_path / "project.json"
    path.write_text("{", encoding="utf-8")
    assert not project_json(path).valid
    path.write_text('{"id":"demo"}', encoding="utf-8")
    assert project_json(path).valid


def test_language_normalization_and_no_silent_creole_fallback():
    assert normalize_language("fr") == "fr-FR"
    assert normalize_language("ht_HT") == "ht-HT"
    assert provider_support("ht", "edge") == "unsupported"
    with pytest.raises(ValueError, match="Aucun fallback"):
        select_tts_provider("ht-HT", "edge")


def test_image_set_rejects_missing_or_invalid_images(tmp_path: Path):
    assert not image_set(tmp_path, [{"fichier": "images/missing.jpg"}]).valid
    image = tmp_path / "images" / "bad.jpg"
    image.parent.mkdir()
    image.write_text("not an image", encoding="utf-8")
    assert not image_set(tmp_path, [{"fichier": "images/bad.jpg"}]).valid


def test_tts_timeout_returns_recoverable_failure(tmp_path: Path, monkeypatch):
    from modules.tts import run_tts
    chapter = tmp_path / "chapter.txt"
    chapter.write_text("Texte suffisamment long pour le test TTS.", encoding="utf-8")
    monkeypatch.setattr(run_tts.paths, "TEMP_DIR", tmp_path)
    monkeypatch.setattr(run_tts.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(a[0], 1)))
    assert run_tts.generer_chapitre_tts(chapter, tmp_path / "audio.wav", "xtts", "voice", "test", str(tmp_path), 1) is None


def test_text_validation_preserves_haitian_creole_and_rejects_bad_unicode():
    assert validate_text("Bondye, tanpri beni fanmi mwen.", "ht-HT").valid
    result = validate_text("Bonjou \ufffd", "ht")
    assert not result.valid
    assert "Unicode" in result.errors[0]


def test_retry_is_bounded_and_succeeds_after_temporary_failure(monkeypatch):
    from modules.automation import retry
    monkeypatch.setattr(retry.time, "sleep", lambda _: None)
    attempts = {"count": 0}
    def operation():
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise ConnectionError("temporaire")
        return "ok"
    assert retry_call(operation, max_retries=2, retry_on=(ConnectionError,)) == "ok"
    assert attempts["count"] == 3


def test_resume_keeps_valid_chapters_and_targets_first_missing_one(tmp_path: Path):
    chapters = tmp_path / "chapters"
    chapters.mkdir()
    for number in (1, 2):
        (chapters / f"ch{number:02d}.txt").write_text("Chapitre valide avec assez de contenu pour être conservé.", encoding="utf-8")
    store = JobStateStore(tmp_path)
    store.start_step("chapters", "ch03.txt")
    store.fail_step("chapters", "Ollama indisponible", recoverable=True)
    restarted = JobStateStore(tmp_path)
    restarted.resume()
    assert chapter_set(tmp_path, 2).valid
    assert not chapter_set(tmp_path, 3).valid
    assert restarted.state.steps["chapters"].last_success == ""


def test_ffmpeg_runner_fails_cleanly_when_binary_is_missing():
    from modules.video.build_video import _run_ffmpeg
    assert _run_ffmpeg(["C:/missing/ffmpeg.exe", "-version"], timeout=1) is None


def test_local_cache_reuses_a_valid_local_asset(tmp_path: Path, monkeypatch):
    from services.media import local_cache
    monkeypatch.setattr(local_cache, "CACHE_ROOT", tmp_path / "cache")
    monkeypatch.setattr(local_cache, "MANIFEST", tmp_path / "cache" / "manifest.json")
    source = tmp_path / "source.bin"
    source.write_bytes(b"local-media")
    valid = lambda path: Validation(Path(path).is_file() and Path(path).stat().st_size > 0)
    from services.media.licensing import provenance
    assert local_cache.put("https://example.test/clip", source, "videos", valid, metadata=provenance("local"))
    destination = tmp_path / "destination.bin"
    assert local_cache.get("https://example.test/clip", destination, valid)
    assert destination.read_bytes() == b"local-media"
    query_destination = tmp_path / "query.bin"
    assert local_cache.put("https://example.test/query", source, "videos", valid, query="ocean calme", metadata=provenance("local"))
    assert local_cache.get_by_query("videos", "ocean calme", query_destination, valid)


def test_ollama_inactivity_timeout_is_bounded_and_retried(monkeypatch):
    import requests
    from modules import llm
    attempts = {"count": 0}

    def no_activity(*args, **kwargs):
        attempts["count"] += 1
        assert kwargs["timeout"] == (10, 30)
        raise requests.exceptions.ReadTimeout("serveur fige")

    monkeypatch.setattr(llm, "_lire_config", lambda: {
        "ollama_inactivity_timeout": 30,
        "ollama_max_retries": 2,
    })
    monkeypatch.setattr(llm.requests, "post", no_activity)
    recoveries = {"count": 0}
    monkeypatch.setattr(llm, "_diagnostiquer_et_recuperer_ollama",
                        lambda model: recoveries.update(count=recoveries["count"] + 1) or
                        {"action": "reload_model", "ok": True, "message": "recharge"})
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="Ollama indisponible"):
        llm._appeler_ollama_generate("test", "mistral", 0.2, 20, None, 720)
    assert attempts["count"] == 3
    assert recoveries["count"] == 2


def test_ollama_recovery_starts_server_when_api_is_down(monkeypatch):
    from core import ollama, services
    from modules import llm
    states = iter((False, True))
    monkeypatch.setattr(ollama, "test_connexion", lambda timeout=5: next(states))
    monkeypatch.setattr(ollama, "modele_present", lambda model, timeout=5: True)
    monkeypatch.setattr(services, "demarrer_serveur", lambda: (True, "Ollama demarre"))
    monkeypatch.setattr(services, "detecter_executable", lambda: None)
    result = llm._diagnostiquer_et_recuperer_ollama("mistral")
    assert result["server_active"] is True
    assert result["model_present"] is True
    assert result["action"] == "none"


def test_short_tts_never_silently_falls_back_to_another_voice(tmp_path, monkeypatch):
    from modules.shorts import generate_shorts
    calls = []
    monkeypatch.setattr(generate_shorts, "_run_tts_script",
                        lambda text, output, engine, voice, **kwargs: calls.append((engine, voice)) or False)
    assert not generate_shorts.generer_audio_short(
        "Texte français suffisamment long.", str(tmp_path / "audio.wav"), "fr", "2"
    )
    assert calls == [("xtts", "xtts_clone_vwa_soft")]
