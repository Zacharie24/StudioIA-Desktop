import json

from modules.youtube_analyzer.upload_discovery import _metadata_for


def test_manual_youtube_thumbnail_override_is_used_for_project_video(tmp_path):
    project = tmp_path / "project"
    video = project / "export" / "final.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"video")
    custom = project / "thumbnail" / "youtube_manual_test.png"
    custom.parent.mkdir(parents=True)
    custom.write_bytes(b"png")
    (project / "youtube_thumbnail_overrides.json").write_text(
        json.dumps({"export/final.mp4": "thumbnail/youtube_manual_test.png"}), encoding="utf-8"
    )

    result = _metadata_for(project, video, {"titre_video": "Un titre"}, {})

    assert result["thumbnail"] == str(custom)
    assert result["content_type"] == "long_video"


def test_thumbnail_override_cannot_escape_project(tmp_path):
    project = tmp_path / "project"
    video = project / "export" / "final.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"video")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"png")
    (project / "youtube_thumbnail_overrides.json").write_text(
        json.dumps({"export/final.mp4": "../outside.png"}), encoding="utf-8"
    )

    result = _metadata_for(project, video, {"titre_video": "Un titre"}, {})

    assert result["thumbnail"] == ""
