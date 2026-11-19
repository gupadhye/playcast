from datetime import datetime, timedelta

import pytest

from playcast.data import Forecast, Place


def make_hour(time="2026-11-20T10:00", **overrides):
    """A pleasant, calm, sunny hour by default. Override any field."""
    hour = {
        "time": time, "temp_f": 62, "feels_like_f": 62, "humidity_pct": 55,
        "precip_prob_pct": 0, "precip_in": 0, "wind_mph": 4, "gust_mph": 7,
        "wind_dir_deg": 300, "uv_index": 3, "is_day": 1, "aqi": 25,
        "wave_ft": 4.5, "swell_ft": 4.0, "swell_period_s": 13, "swell_dir_deg": 280,
        "water_temp_f": 56,
    }
    hour.update(overrides)
    return hour


def make_forecast(place=None, start=None, n_hours=72, **overrides):
    start = start or datetime(2026, 11, 20, 0, 0)
    hours = []
    for i in range(n_hours):
        t = start + timedelta(hours=i)
        is_day = 1 if 7 <= t.hour < 17 else 0
        hours.append(make_hour(t.strftime("%Y-%m-%dT%H:%M"), is_day=is_day, **overrides))
    return Forecast(
        place=place or Place("Testville", 37.0, -122.0, "California", "United States", 270),
        timezone="America/Los_Angeles", utc_offset_seconds=-8 * 3600,
        hours=hours, has_marine=True, has_air_quality=True,
    )


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYCAST_DB", str(tmp_path / "test.db"))
