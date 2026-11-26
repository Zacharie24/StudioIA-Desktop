from modules.automation import preflight


def test_preflight_reports_required_contract(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight, "_command", lambda name, **kwargs: {"ok": True, "executable": name, "message": "OK"})
    monkeypatch.setattr(preflight, "_disk", lambda path: {"ok": True, "free_gib": 10, "required_gib": 5, "message": "OK"})
    report = preflight.run_preflight({"pexels_api_key": "configured"}, tmp_path)
    assert report["ok"] is True
    assert report["blocking"] == []
    assert set(("disk", "ffmpeg", "ffprobe")).issubset(report["checks"])


def test_preflight_blocks_missing_ffmpeg(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight, "_disk", lambda path: {"ok": True, "message": "OK"})
    monkeypatch.setattr(preflight, "_command", lambda name, **kwargs: {"ok": name != "ffmpeg", "message": name})
    report = preflight.run_preflight({}, tmp_path)
    assert report["ok"] is False
    assert "ffmpeg" in report["blocking"]
