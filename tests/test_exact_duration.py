import shutil
import subprocess

import pytest

from modules.video.exact_duration import fit_duration, timing_plan, retime_srt, probe_duration


def test_intro_preserved_and_bounded():
    plan = timing_plan(66, 60, 6)
    assert plan["speed"] == pytest.approx(60/54)
    text = "1\n00:00:01,000 --> 00:00:05,000\nIntro\n\n2\n00:00:06,000 --> 00:01:06,000\nBody\n"
    result = retime_srt(text, plan)
    assert "00:00:01,000 --> 00:00:05,000" in result
    assert "00:00:06,000 --> 00:01:00,000" in result


@pytest.mark.parametrize("actual,target,intro", [(60,30,0),(30,60,0),(60,50,55),(0,60,0),(60,float('nan'),0)])
def test_invalid_or_extreme_target_refused(actual,target,intro):
    with pytest.raises(ValueError):
        timing_plan(actual,target,intro)


@pytest.mark.parametrize("target,intro", [(5.4,0),(6.6,0),(5.4,1),(6.6,1)])
def test_real_ffmpeg_duration_and_subtitles(tmp_path,target,intro):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg not installed")
    video = tmp_path / "source.mp4"
    subprocess.run([ffmpeg,"-v","error","-f","lavfi","-i","testsrc2=size=160x90:rate=30",
                    "-f","lavfi","-i","sine=frequency=400:sample_rate=48000","-t","6",
                    "-c:v","libx264","-threads","1","-c:a","aac",str(video)], check=True, timeout=30)
    srt = tmp_path / "video.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:06,000\nTest\n",encoding="utf-8")
    def run(cmd,timeout,job_id):
        return subprocess.run(cmd,capture_output=True,timeout=timeout)
    report = fit_duration(video,target,intro=intro,ffmpeg=ffmpeg,ffprobe=ffprobe,run=run,subtitle=srt)
    assert report["within_one_second"]
    assert abs(probe_duration(video,ffprobe)-target) <= 0.10
    assert srt.with_suffix(".before_duration.srt").exists()
    assert "Test" in srt.read_text(encoding="utf-8")


def test_failed_encoder_preserves_original(tmp_path, monkeypatch):
    import modules.video.exact_duration as module
    video = tmp_path / "original.mp4"
    video.write_bytes(b"original")
    monkeypatch.setattr(module,"probe_duration",lambda *args: 60)
    with pytest.raises(RuntimeError):
        fit_duration(video,55,ffmpeg="ffmpeg",ffprobe="ffprobe",run=lambda *a,**k: None)
    assert video.read_bytes() == b"original"
    assert not list(tmp_path.glob("duration_*.mp4"))


def test_exact_upload_guard_requires_success():
    from modules.video.exact_duration import project_timing_error
    assert project_timing_error({"duration_mode":"exact"})
    assert project_timing_error({"duration_mode":"exact","duration_report":{"within_one_second":False}})
    assert not project_timing_error({"duration_mode":"exact","duration_report":{"within_one_second":True}})
    assert not project_timing_error({})
