from datetime import date

import pytest

from modules.youtube_analyzer.channel_audit import (
    _analytics_window,
    _formats_summary,
    _report_rows,
    _summarize_retention_curve,
    _classify_video_format,
    _equal_age_video_metrics,
    predire_croissance,
)
from modules.youtube_analyzer.audit_experiments import (
    create_experiment,
    list_experiments,
    update_experiment,
)
from modules.youtube_analyzer.analytics_history import save_snapshot
from modules.youtube_analyzer.audit_script_analysis import analyze_text
from modules.youtube_analyzer.comment_analyzer import analyser_commentaires


def test_daily_report_dimension_maps_to_date_without_changing_values():
    rows = _report_rows({"columnHeaders": [{"name": "day"}, {"name": "views"}],
                         "rows": [["2026-11-20", 12]]})
    assert rows == [{"day": "2026-11-20", "date": "2026-11-20", "views": 12}]


@pytest.mark.parametrize(("period", "days"), [("24h", 1), ("48h", 2), ("7j", 7), ("28j", 28)])
def test_calendar_windows_have_expected_inclusive_day_count(period, days):
    start, end, key = _analytics_window(period, today=date(2026, 11, 23))
    assert end == date(2026, 11, 23)
    assert (end - start).days + 1 == days
    assert key == f"{days}_jours_calendaires"


def test_custom_window_validates_and_caps_future_end():
    start, end, key = _analytics_window("personnalisee", "2026-11-01", "2026-11-30", today=date(2026, 11, 23))
    assert (start, end, key) == (date(2026, 11, 1), date(2026, 11, 23), "personnalisee")
    with pytest.raises(ValueError):
        _analytics_window("personnalisee", "2026-12-01", "2026-12-02", today=date(2026, 11, 23))
    with pytest.raises(ValueError):
        _analytics_window("personnalisee", "2025-01-01", "2026-11-23", today=date(2026, 11, 23))


def test_format_summary_keeps_missing_private_hours_unknown():
    summary = _formats_summary([{"id": "a", "format": "shorts", "vues": 5, "heures_regardees": None}])
    assert summary["shorts"]["vues"] == 5
    assert summary["shorts"]["heures_regardees"] is None


def test_formats_are_separated_and_public_short_classification_is_caveated():
    assert _classify_video_format(120) == ("shorts", "probable (durée ≤ 3 min; orientation non exposée par l’API publique)")
    assert _classify_video_format(120, shorts_marker=True) == ("shorts", "élevée")
    assert _classify_video_format(3600, is_live=True) == ("live", "élevée")
    assert _classify_video_format(240) == ("longue", "élevée")


def test_equal_age_comparison_requires_fully_matured_window_and_sums_only_window_days():
    rows=[{"date":"2026-11-01","views":"10","estimatedMinutesWatched":"60"},
          {"date":"2026-11-02","views":"5","estimatedMinutesWatched":"30"},
          {"date":"2026-11-05","views":"99","estimatedMinutesWatched":"600"}]
    one_day=_equal_age_video_metrics(date(2026,11,1),rows,date(2026,11,2),windows=(1,2,7))
    assert one_day[1]["vues"] == 10
    assert one_day[2]["vues"] == 15
    assert 7 not in one_day


def test_forecast_is_suppressed_without_real_daily_trend_and_uses_no_fixed_conversion():
    result=predire_croissance({"abonnes":100,"vues_total":5000,"videos_total":10},
        {"vues_moyennes":300,"cadence_jours":2},[],horizons=(30,),channel_progress=[])
    assert result["projections"] == []
    assert result["scenarios"] == []
    assert result["croissance"]["abonnes_par_jour"] is None


def test_forecast_uses_observed_daily_subscribers_and_views_only():
    rows=[{"date":f"2026-11-{day:02d}","views":"100","subscribersGained":"2"} for day in range(1,11)]
    result=predire_croissance({"abonnes":100,"vues_total":5000,"videos_total":10},
        {"cadence_jours":2},[],horizons=(30,),channel_progress=rows)
    assert result["projections"][0]["abonnes_gagnes"] == 60
    assert result["projections"][0]["vues_gagnees"] == 3000
    assert result["croissance"]["taux_conversion_estime_pct"] == 2


def test_retention_reports_segment_ratio_and_coarse_sample_mapping():
    result = _summarize_retention_curve([
        {"elapsedVideoTimeRatio": 0.1, "audienceWatchRatio": 1.081, "relativeRetentionPerformance": 0.2},
        {"elapsedVideoTimeRatio": 0.2, "audienceWatchRatio": 0.6},
    ], 600, {"start": "2026-11-01", "end": "2026-11-23"}, retrieved_at="now")
    assert result["points"]["30"] == 108.1  # Replays can legitimately exceed 100%.
    assert result["point_meta"]["30"]["sampled_seconds"] == 60
    assert "rewatch_possible" in result["anomalies"]
    assert result["status"] == "resolution_limited"


def test_retention_discards_invalid_positions_but_keeps_missing_points_null():
    result = _summarize_retention_curve([
        {"elapsedVideoTimeRatio": -0.1, "audienceWatchRatio": 0.5},
        {"elapsedVideoTimeRatio": 0.2, "audienceWatchRatio": 0.7},
    ], 120, {"start": "a", "end": "b"})
    assert len(result["curve"]) == 1
    assert result["points"]["180"] is None
    assert "out_of_range_point" in result["anomalies"]


def test_experiment_log_is_channel_scoped_and_tracks_status(tmp_path):
    item = create_experiment(tmp_path, "UC-channel-1", {
        "hypothesis": "Une ouverture directe augmente le visionnage moyen.",
        "format": "shorts", "changed": ["ouverture"], "kept_constant": ["durée"],
        "success_metrics": ["averageViewPercentage"], "evaluation_window_days": 7,
    })
    assert item["status"] == "planned"
    assert len(list_experiments(tmp_path, "UC-channel-1")) == 1
    assert list_experiments(tmp_path, "UC-channel-2") == []
    updated = update_experiment(tmp_path, "UC-channel-1", item["id"], {
        "status": "inconclusive", "results": {"sample_size": 1},
    })
    assert updated["status"] == "inconclusive"
    assert updated["results"]["sample_size"] == 1
    with pytest.raises(ValueError):
        create_experiment(tmp_path, "UC-channel-1", {"hypothesis": "bad", "format": "all"})


def test_analytics_snapshot_keeps_metric_metadata_and_caps_history(tmp_path):
    analytics={"status":{"available":True},"period":{"start":"2026-11-01","end":"2026-11-23"},
        "formats":{"shorts":{"count":1,"vues":10,"heures_regardees":None,"videos":[{
            "id":"v1","titre":"T","format":"shorts","heures_regardees":None,
            "metric_meta":{"heures_regardees":{"status":"not_returned","unit":"unknown"}}}]}}}
    assert save_snapshot(tmp_path,"UC-abc",analytics,max_snapshots=1)
    assert save_snapshot(tmp_path,"UC-abc",analytics,max_snapshots=1)
    import json
    data=json.loads((tmp_path/"analytics_history_UC-abc.json").read_text(encoding="utf-8"))
    assert len(data["snapshots"])==1
    assert data["snapshots"][0]["videos"][0]["metric_meta"]["heures_regardees"]["status"]=="not_returned"
    assert not save_snapshot(tmp_path,"UC-abc",{"status":{"available":False}})


def test_script_analysis_reports_structure_without_claiming_timestamps():
    result = analyze_text("Une nuit difficile. Seigneur, nous te prions. Lis Psaume 34:18.")
    assert result["word_count"] > 0
    assert result["intro_words_to_first_prayer"] == 3
    assert result["bible_references"] == ["Psaume 34:18"]
    assert result["timestamp_mapping"] == "unavailable_without_timestamped_transcript"


def test_comment_intents_deduplicate_comment_ids_and_count_unique_people():
    rows=[
        {"comment_id":"c1","author_channel_id":"person-a","auteur":"A","texte":"Priez pour moi, je suis malade.","date":"2026-11-20"},
        {"comment_id":"c1","author_channel_id":"person-a","auteur":"A","texte":"Priez pour moi, je suis malade.","date":"2026-11-20"},
        {"comment_id":"c2","author_channel_id":"person-a","auteur":"A","texte":"Merci pour cette prière.","date":"2026-11-21"},
        {"comment_id":"c3","author_channel_id":"person-b","auteur":"B","texte":"Pourquoi cette vidéo ?","date":"2026-11-21"},
    ]
    result=analyser_commentaires(rows)
    assert result["nb_commentaires"]==3
    intents={item["type"]:item["nb_commentaires"] for item in result["intentions"]}
    assert intents["demande_priere"]==1
    assert intents["remerciement"]==1
    assert intents["question"]==1
    assert {x["theme"]:x["nb_personnes"] for x in result["personnes_uniques_par_besoin"]}["guerison"]==1
