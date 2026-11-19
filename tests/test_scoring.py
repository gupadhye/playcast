from datetime import datetime

import pytest

from conftest import make_hour
from playcast.data import DataError, build_hours, parse_when
from playcast.gear import gear_for, wetsuit_for
from playcast.scoring import SPORTS, Factor, best_windows, normalize_sport, score_hour


def test_factor_penalty_ramps_linearly_and_caps():
    f = Factor("wind_mph", "Wind", "mph", (0, 10), (0, 20), 4)
    assert f.penalty(5) == 0
    assert f.penalty(15) == 2.0       # halfway to the limit -> half the weight
    assert f.penalty(20) == 4.0       # at the limit -> full weight
    assert f.penalty(100) == 6.0      # capped at 1.5x


def test_perfect_day_scores_high_for_every_sport():
    hour = make_hour()
    for sport in SPORTS:
        assert score_hour(sport, hour)["score"] >= 8, sport


def test_same_windy_day_scores_differently_per_sport():
    """The key idea of PlayCast: 18 mph wind means different things per sport."""
    hour = make_hour(wind_mph=18, gust_mph=24)
    s = {sport: score_hour(sport, hour)["score"] for sport in SPORTS}
    assert s["pickleball"] < s["tennis"] < s["running"]
    assert s["pickleball"] <= 3
    assert s["cycling"] < s["running"]


def test_running_cares_about_air_quality_most():
    smoky = make_hour(aqi=160)
    assert score_hour("running", smoky)["score"] < score_hour("tennis", smoky)["score"]
    assert score_hour("running", smoky)["issues"][0]["factor"].startswith("Air quality")


def test_rain_kills_tennis_and_pickleball():
    wet = make_hour(precip_prob_pct=80)
    assert score_hour("tennis", wet)["verdict"] == "Skip it"
    assert score_hour("pickleball", wet)["verdict"] == "Skip it"


def test_surfing_offshore_beats_onshore():
    # Beach faces west (270). Offshore wind blows FROM the east (90); onshore FROM the west.
    offshore = score_hour("surfing", make_hour(wind_mph=10, wind_dir_deg=90), beach_facing_deg=270)
    onshore = score_hour("surfing", make_hour(wind_mph=10, wind_dir_deg=270), beach_facing_deg=270)
    assert offshore["score"] > onshore["score"]
    assert any("Offshore" in p for p in offshore["positives"])
    assert any(i["factor"] == "Wind direction" for i in onshore["issues"])


def test_surfing_inland_is_not_available():
    r = score_hour("surfing", make_hour(wave_ft=None, swell_period_s=None, water_temp_f=None))
    assert r["score"] is None and r["verdict"] == "Not available"


def test_flat_ocean_is_bad_for_surfing():
    assert score_hour("surfing", make_hour(wave_ft=0.5, swell_period_s=6))["score"] < 4


def test_night_penalty():
    assert score_hour("cycling", make_hour(is_day=0))["score"] < score_hour("cycling", make_hour())["score"]


def test_missing_values_are_skipped_not_crashing():
    r = score_hour("running", make_hour(aqi=None))
    assert "Air quality (US AQI)" in r["skipped"]


def test_sport_aliases_and_unknown():
    assert normalize_sport("Bike") == "cycling"
    assert normalize_sport("surf") == "surfing"
    with pytest.raises(ValueError):
        normalize_sport("curling")


def test_best_windows_finds_the_calm_slot():
    hours = [make_hour(f"2026-11-20T{h:02d}:00", wind_mph=20, gust_mph=28) for h in range(8, 16)]
    hours[3]["wind_mph"], hours[3]["gust_mph"] = 2, 4   # 11:00 calm
    hours[4]["wind_mph"], hours[4]["gust_mph"] = 3, 5   # 12:00 calm
    best = best_windows("pickleball", hours, duration_hours=2, top_n=3)
    assert best[0]["start"] == "2026-11-20T11:00"
    assert best[0]["end"] == "2026-11-20T12:00"
    starts = [b["start"] for b in best]
    assert len(set(starts)) == len(starts)


def test_best_windows_skips_night_when_daylight_only():
    hours = [make_hour("2026-11-20T22:00", is_day=0), make_hour("2026-11-20T23:00", is_day=0)]
    assert best_windows("running", hours, duration_hours=1) == []
    assert len(best_windows("running", hours, duration_hours=1, daylight_only=False)) == 2


def test_parse_when():
    now = datetime(2026, 11, 18, 22, 15)  # a Wednesday
    assert parse_when(None, now) == now
    assert parse_when("now", now) == now
    assert parse_when("tomorrow 7am", now) == datetime(2026, 11, 19, 7, 0)
    assert parse_when("saturday 4pm", now) == datetime(2026, 11, 21, 16, 0)
    assert parse_when("today 12am", now) == datetime(2026, 11, 18, 0, 0)
    assert parse_when("2026-11-20T15:00", now) == datetime(2026, 11, 20, 15, 0)
    with pytest.raises(DataError):
        parse_when("whenever", now)


def test_build_hours_merges_and_converts_units():
    weather = {"hourly": {
        "time": ["2026-11-20T10:00"], "temperature_2m": [60], "apparent_temperature": [59],
        "relative_humidity_2m": [50], "precipitation_probability": [10], "precipitation": [0],
        "wind_speed_10m": [5], "wind_gusts_10m": [9], "wind_direction_10m": [90],
        "uv_index": [3], "is_day": [1]}}
    marine = {"hourly": {"time": ["2026-11-20T10:00"], "wave_height": [1.0], "swell_wave_height": [0.8],
                         "swell_wave_period": [12], "swell_wave_direction": [280],
                         "sea_surface_temperature": [15.0]}}
    hours = build_hours(weather, marine, None)
    assert hours[0]["wave_ft"] == 3.3
    assert hours[0]["water_temp_f"] == 59.0
    assert hours[0]["aqi"] is None


def test_gear():
    assert "4/3" in wetsuit_for(55)
    tips = gear_for("surfing", make_hour(water_temp_f=55, uv_index=7))
    assert any("4/3" in t for t in tips) and any("sunscreen" in t for t in tips)
    assert any("lights" in t for t in gear_for("cycling", make_hour(is_day=0)))


def test_soccer_is_supported_and_cares_about_heat_and_air():
    assert normalize_sport("Soccer") == "soccer"
    assert normalize_sport("futbol") == "soccer"
    assert score_hour("soccer", make_hour())["score"] >= 8
    # Light rain is playable for soccer but a dealbreaker for tennis.
    drizzle = make_hour(precip_prob_pct=40)
    assert score_hour("soccer", drizzle)["score"] > score_hour("tennis", drizzle)["score"]
    # Smoke hurts soccer (lots of running) more than tennis.
    smoky = make_hour(aqi=160)
    assert score_hour("soccer", smoky)["score"] < score_hour("tennis", smoky)["score"]
    assert any("cleats" in tip for tip in gear_for("soccer", make_hour(precip_prob_pct=70)))
