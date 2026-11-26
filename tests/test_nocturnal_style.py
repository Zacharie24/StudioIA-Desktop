import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.media import nocturnal as n
from services.media.christian_safety import metadata_appropriees


def test_opt_in_validation():
    assert n.validate_style(None) == "default"
    assert n.validate_style(n.STYLE) == n.STYLE
    with pytest.raises(ValueError):
        n.validate_style("unknown")
    assert len({n.cache_theme(q) for q in n.QUERIES}) == 3
    assert all(n.cache_theme(q).startswith("nocturnal_") for q in n.QUERIES)


@pytest.mark.parametrize("levels,accepted", [([30,40,35],True), ([0,0,0],False),
    ([180,180,180],False), ([30,90,30],False)])
def test_luminance(levels, accepted):
    assert n.assess_frames([bytes([v])*2304 for v in levels]) is accepted


def test_incomplete_samples_rejected():
    assert not n.assess_frames([b"x"])


def test_metadata_requires_actual_object_and_excludes_people():
    candle = n.QUERIES[0]
    assert metadata_appropriees({"url":"https://example.org/candle-flame-on-table"}, candle)
    assert not metadata_appropriees({}, candle)
    assert not metadata_appropriees({"tags":"woman praying candle"}, candle)
    assert not metadata_appropriees({"tags":"candle saint statue"}, candle)
    assert not metadata_appropriees({"tags":"candle"}, n.QUERIES[1])
    assert metadata_appropriees({"tags":"open bible wooden table"}, n.QUERIES[1])


def test_library_uses_only_dedicated_validated_clips(monkeypatch):
    from services.media import media_library as lib
    monkeypatch.setattr(lib, "approvisionner_theme", lambda *a, **kw: None)
    monkeypatch.setattr(lib, "lister_par_theme", lambda theme, root: [Path(theme)/"accepted.mp4",Path(theme)/"bright.mp4"])
    monkeypatch.setattr(lib, "media_cache_verifie", lambda p: True)
    monkeypatch.setattr(n, "verify_clip", lambda p: p.name == "accepted.mp4")
    monkeypatch.setattr(lib, "suggerer_themes_pour_sujet", lambda *a, **kw: pytest.fail("Generic queries must not run"))
    instance = lib.MediaLibrary()
    def select(themes, available, seconds, ratio, *args):
        assert themes == list(n.QUERIES) and ratio == 1
        assert all("bright" not in p for values in available.values() for p in values)
        return [{"chemin":p} for values in available.values() for p in values]
    monkeypatch.setattr(instance, "_selectionner_videos", select)
    result = instance.preparer_medias_pour_projet("Prayer",10800,"images",visual_style=n.STYLE,
                                                 visual_queries=["sunny beach"])
    assert result["mode"] == "videos" and len(result["videos"]) == 3
    monkeypatch.setattr(instance, "_selectionner_videos", lambda *a: [])
    with pytest.raises(RuntimeError, match="aucun clip"):
        instance.preparer_medias_pour_projet("Prayer",7200,visual_style=n.STYLE)


def test_render_loop_real_ffmpeg(tmp_path):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg unavailable")
    source = tmp_path / "source.mp4"
    subprocess.run([ffmpeg,"-v","error","-f","lavfi","-i","testsrc2=size=160x90:rate=25",
                    "-t","4","-c:v","libx264","-threads","1",str(source)],check=True,timeout=30)
    original = source.read_bytes()
    def run(cmd,timeout,job_id):
        return subprocess.run(cmd,capture_output=True,timeout=timeout)
    output = n.prepare_loop(source,ffmpeg,4,run)
    info = json.loads(subprocess.check_output([ffprobe,"-v","error","-show_streams","-show_format",
                                              "-of","json",output],text=True))
    assert abs(float(info["format"]["duration"])-3) < .1
    assert not any(s["codec_type"] == "audio" for s in info["streams"])
    assert source.read_bytes() == original
    assert n.prepare_loop(source,ffmpeg,4,lambda *a,**kw: pytest.fail("Must reuse cached loop")) == output

    # Exercise the real chapter renderer too: narration must outlast the
    # stock clip, with no stock audio or change to its expected duration.
    from modules.video import build_video as renderer
    narration = tmp_path / "narration.wav"
    final = tmp_path / "chapter.mp4"
    subprocess.run([ffmpeg,"-v","error","-f","lavfi","-i","sine=frequency=400:sample_rate=24000",
                    "-t","6",str(narration)],check=True,timeout=30)
    assert renderer.construire_segment_video(str(source),str(narration),"",str(final),
                    "320x180",{},config={"visual_style":n.STYLE},preset="ultrafast")
    info = json.loads(subprocess.check_output([ffprobe,"-v","error","-show_streams","-show_format",
                                              "-of","json",str(final)],text=True))
    assert abs(float(info["format"]["duration"])-6) < .15
    assert sum(s["codec_type"] == "audio" for s in info["streams"]) == 1


def test_loop_failure_preserves_source(tmp_path):
    source = tmp_path/"source.mp4"
    source.write_bytes(b"original")
    with pytest.raises(RuntimeError):
        n.prepare_loop(source,"ffmpeg",4,lambda *a,**kw: SimpleNamespace(returncode=1))
    assert source.read_bytes() == b"original"
    assert not list(tmp_path.rglob("*.partial.mp4"))


def test_style_wired_to_api_metadata_and_renderer():
    root = Path(__file__).resolve().parents[1]
    api = (root/"web/main.py").read_text(encoding="utf-8")
    ui = (root/"web/templates/edition.html").read_text(encoding="utf-8")
    renderer = (root/"modules/video/build_video.py").read_text(encoding="utf-8")
    assert 'visual_style=visual_style' in api
    assert 'visual_style: document.getElementById(\'lvVisualStyle\').value' in ui
    assert 'if nocturnal:\n        # A stale semantic mapping' in renderer
    assert 'style_matches' in renderer
