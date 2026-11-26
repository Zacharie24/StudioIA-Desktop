import json
from pathlib import Path

from PIL import Image


def test_thumbnail_retry_targets_remote_video_without_reuploading_mp4(tmp_path: Path, monkeypatch):
    import modules.youtube_analyzer.upload_discovery as discovery
    import modules.youtube_analyzer.youtube_upload as uploader

    project = tmp_path / "project"
    video = project / "export" / "video" / "prayer.mp4"
    thumbnail = project / "thumbnail" / "thumbnail.png"
    video.parent.mkdir(parents=True)
    thumbnail.parent.mkdir(parents=True)
    video.write_bytes(b"final-mp4")
    Image.new("RGB", (1280, 720), (15, 18, 24)).save(thumbnail)
    (project / "project.json").write_text(json.dumps({"titre_video": "Prière"}), encoding="utf-8")

    monkeypatch.setattr(discovery, "_remote_library", lambda account_id: {
        "ok": True, "videos": [{"id": "abc123XYZ", "title": "Prière",
                                "url": "https://www.youtube.com/watch?v=abc123XYZ"}]
    })
    called = {}

    def fake_execute(state_path):
        called["state"] = json.loads(Path(state_path).read_text(encoding="utf-8"))
        return {"thumbnails_completed": 1}

    monkeypatch.setattr(uploader, "executer_lot_upload", fake_execute)
    result = discovery.retry_thumbnail_only(project, "export/video/prayer.mp4", "account", "abc123XYZ")

    assert result["ok"] is True
    assert result["video_uploaded"] is False
    queued = called["state"]["videos"][0]
    assert queued["status"] == "completed"
    assert queued["video_id"] == "abc123XYZ"
    assert queued["thumbnail"] == str(thumbnail)
