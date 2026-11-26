from modules.automation.quality_gate import score


def test_quality_gate_accepts_clean_export():
    value, issues = score({"video_valid": True, "srt_valid": True, "mean_volume": -20, "max_volume": -3, "long_silences": []})
    assert value == 100
    assert issues == []


def test_quality_gate_flags_actionable_audio_problems():
    value, issues = score({"video_valid": True, "srt_valid": False, "srt_message": "absent", "mean_volume": -40, "max_volume": 0, "long_silences": [{"duration": 4}]})
    assert value < 70
    assert {issue["code"] for issue in issues} == {"SRT_INVALID", "VOICE_LOW", "CLIPPING_RISK", "LONG_SILENCE"}
