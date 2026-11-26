import math
import struct
import wave
from pathlib import Path

import modules.human_touch.intro_voice as intro_voice
import modules.human_touch.recording_editor as editor


def _make_wav(path: Path, duration: float, frequency: float = 330.0) -> None:
    sample_rate = 24_000
    frames = int(sample_rate * duration)
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(sample_rate)
        payload = bytearray()
        for index in range(frames):
            sample = int(9_000 * math.sin(2 * math.pi * frequency * index / sample_rate))
            payload.extend(struct.pack("<h", sample))
        stream.writeframes(bytes(payload))


def test_split_transcription_respecte_les_paragraphes():
    parts = editor.split_transcription(
        "Bienvenue dans cette introduction.\n\nNous allons maintenant commencer la prière."
    )
    assert parts == [
        "Bienvenue dans cette introduction.",
        "Nous allons maintenant commencer la prière.",
    ]


def test_session_punch_undo_redo_et_master(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(editor, "SESSIONS_DIR", tmp_path / "sessions")
    monkeypatch.setattr(
        intro_voice,
        "sauvegarder_enregistrement",
        lambda *args, **kwargs: {"ok": True, "intro_id": "intro-test", "message": "ok"},
    )
    session = editor.create_session(
        "Premier paragraphe à enregistrer.\n\nDeuxième paragraphe à enregistrer.",
        "projet_test",
    )
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    correction = tmp_path / "correction.wav"
    _make_wav(first, 1.0, 330)
    _make_wav(second, 0.8, 440)
    _make_wav(correction, 0.7, 550)

    state = editor.save_take(session["id"], 0, first, "wav")
    assert state["segments"][0]["take_count"] == 1
    state = editor.save_take(session["id"], 0, correction, "wav", punch_at=0.5)
    assert state["segments"][0]["kind"] == "PUNCH_IN"
    assert 1.05 < state["segments"][0]["duration"] < 1.25

    state = editor.change_take(session["id"], 0, -1)
    assert state["segments"][0]["active_index"] == 0
    state = editor.change_take(session["id"], 0, 1)
    assert state["segments"][0]["active_index"] == 1

    state = editor.save_take(session["id"], 1, second, "wav")
    assert state["progress_pct"] == 100
    rendered = editor.render_session(session["id"])
    assert rendered["status"] == "COMPLETED"
    assert rendered["intro_id"] == "intro-test"
    assert rendered["master_duration"] > 1.7
