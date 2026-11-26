import asyncio
import json
import wave

from starlette.requests import Request

from web import main


def _request(payload: dict) -> Request:
    body = json.dumps(payload).encode("utf-8")
    consumed = False

    async def receive():
        nonlocal consumed
        if consumed:
            return {"type": "http.request", "body": b"", "more_body": False}
        consumed = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({
        "type": "http", "method": "POST", "path": "/",
        "headers": [(b"content-type", b"application/json")],
    }, receive=receive)


def test_atelier_storyboard_can_be_built_and_locked(monkeypatch, tmp_path):
    project = tmp_path / "story_project"
    (project / "chapters").mkdir(parents=True)
    (project / "audio").mkdir()
    (project / "images").mkdir()
    (project / "chapters" / "ch01.txt").write_text(
        "Marie traverse une forêt calme au lever du soleil. Elle retrouve l'espoir.", encoding="utf-8"
    )
    with wave.open(str(project / "audio" / "ch01.wav"), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 8000)
    (project / "images" / "forest.jpg").write_bytes(b"not-decoded-in-this-api-test")
    (project / "project.json").write_text(json.dumps({
        "id": "story_project", "langue": "fr", "type_contenu": "storytelling",
        "chapitres": [{"id": "ch01", "script_file": "chapters/ch01.txt", "audio_file": "audio/ch01.wav"}],
    }), encoding="utf-8")
    monkeypatch.setattr(main.paths, "PROJECTS_DIR", tmp_path)

    result = asyncio.run(main.api_atelier_storyboard("story_project"))
    assert result["ok"] is True
    beat = result["storyboard"]["beats"][0]
    assert beat["duration"] == 1.0

    updated = asyncio.run(main.api_atelier_storyboard_update(
        "story_project", beat["id"],
        _request({"visual_query": "calm forest sunrise", "media_rel": "images/forest.jpg", "locked": True}),
    ))
    assert updated["ok"] is True
    saved = json.loads((project / "review" / "storyboard.json").read_text(encoding="utf-8"))
    assert saved["beats"][0]["locked"] is True
    project_data = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert project_data["visual_mapping"]["ch01"]["chemin"] == "images/forest.jpg"

