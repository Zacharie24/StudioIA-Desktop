# -*- coding: utf-8 -*-
import struct
import wave

from modules.thumbnail.unified_thumbnail import creer_thumbnail
from modules.tts.run_tts import generer_srt_secours


def test_tts_fallback_srt_uses_real_wav_duration(tmp_path):
    wav_path = tmp_path / "chapter.wav"
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(struct.pack("<h", 0) * 16000)  # 2 secondes

    srt_path = tmp_path / "chapter.srt"
    assert generer_srt_secours(
        "Seigneur donne nous ta paix et garde notre famille cette nuit.",
        str(wav_path), str(srt_path),
    )
    content = srt_path.read_text(encoding="utf-8")
    assert "Seigneur" in content
    assert "00:00:00,000 -->" in content


def test_thumbnail_uses_explicit_video_title(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "modules.thumbnail.unified_thumbnail.generer_contenu_thumb",
        lambda *args: ("TITRE IA À IGNORER", "Texte court", "Regardez"),
    )
    result = creer_thumbnail(
        tmp_path,
        {
            "sujet": "Un sujet différent",
            "titre_video": "La paix de Dieu dans ta maison",
            "langue": "fr",
            "type_contenu": "priere",
        },
        content_type="long_video",
        style_key="2",
    )
    meta = (tmp_path / "thumbnail" / "thumbnail_meta.json").read_text(encoding="utf-8")
    assert result["png"].is_file()
    assert "La paix de Dieu dans ta maison" in meta


def test_editorial_prayer_thumbnail_composition_is_available(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "modules.thumbnail.unified_thumbnail.generer_contenu_thumb",
        lambda *args: ("TITRE IA", "Voici la clé pour recommencer", "Regardez maintenant"),
    )
    result = creer_thumbnail(
        tmp_path,
        {
            "sujet": "Prière pour un nouveau départ",
            "titre_video": "Nouveau départ, prière fondamentale",
            "thumbnail_composition": "priere_editoriale",
            "langue": "fr",
            "type_contenu": "priere",
        },
        content_type="short",
        style_key="2",
    )
    meta = (tmp_path / "thumbnail" / "thumbnail_meta.json").read_text(encoding="utf-8")
    assert result["png"].is_file()
    assert result["composition"] == "priere_editoriale"
    assert "ÉCOUTER ET PRIER" in meta
