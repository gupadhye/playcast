"""Data layer: location lookup + live conditions from the free Open-Meteo APIs.

Three APIs, no keys needed:
  * Weather      https://open-meteo.com/en/docs
  * Marine       https://open-meteo.com/en/docs/marine-weather-api   (waves, water temp)
  * Air quality  https://open-meteo.com/en/docs/air-quality-api      (US AQI)

Everything is normalised into a list of hourly dicts in US units (°F, mph, ft).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

import httpx

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

TIMEOUT = httpx.Timeout(10.0)
CACHE_TTL_SECONDS = 15 * 60

logging.getLogger("httpx").setLevel(logging.WARNING)  # keep per-request logs out of the way


class DataError(RuntimeError):
    """Raised when we can't find a place or fetch conditions."""


# --------------------------------------------------------------------------- #
# Places
# --------------------------------------------------------------------------- #

@dataclass
class Place:
    name: str
    lat: float
    lon: float
    region: str = ""
    country: str = ""
    # Compass direction the beach faces (toward the ocean). Lets us tell
    # offshore wind (good for surf) from onshore wind (bad). None = unknown.
    beach_facing_deg: float | None = None
    source: str = "geocoder"

    @property
    def label(self) -> str:
        parts = [self.name, self.region, self.country]
        return ", ".join(p for p in parts if p)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["label"] = self.label
        return d


# Well-known surf spots and ambiguous names. The geocoder ranks by population,
# so plain "Santa Cruz" would otherwise resolve to Bolivia.
KNOWN_SPOTS: dict[str, Place] = {
    "santa cruz": Place("Santa Cruz", 36.9514, -122.0262, "California", "United States", 200, "known spot"),
    "steamer lane": Place("Steamer Lane", 36.9514, -122.0262, "California", "United States", 200, "known spot"),
    "pleasure point": Place("Pleasure Point", 36.9590, -121.9720, "California", "United States", 170, "known spot"),
    "ocean beach": Place("Ocean Beach SF", 37.7594, -122.5107, "California", "United States", 270, "known spot"),
    "ocean beach sf": Place("Ocean Beach SF", 37.7594, -122.5107, "California", "United States", 270, "known spot"),
    "pacifica": Place("Pacifica (Linda Mar)", 37.5946, -122.5020, "California", "United States", 280, "known spot"),
    "linda mar": Place("Pacifica (Linda Mar)", 37.5946, -122.5020, "California", "United States", 280, "known spot"),
    "half moon bay": Place("Half Moon Bay", 37.4636, -122.4430, "California", "United States", 250, "known spot"),
    "mavericks": Place("Mavericks", 37.4950, -122.4990, "California", "United States", 260, "known spot"),
    "huntington beach": Place("Huntington Beach", 33.6553, -118.0040, "California", "United States", 220, "known spot"),
    "malibu": Place("Malibu (Surfrider)", 34.0360, -118.6780, "California", "United States", 180, "known spot"),
    "waikiki": Place("Waikiki", 21.2766, -157.8270, "Hawaii", "United States", 190, "known spot"),
    "goa": Place("Goa (Baga Beach)", 15.5560, 73.7517, "Goa", "India", 260, "known spot"),
    "varkala": Place("Varkala", 8.7379, 76.7030, "Kerala", "India", 250, "known spot"),
}

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}


async def _get_json(client: httpx.AsyncClient, url: str, params: dict) -> dict:
    resp = await client.get(url, params=params)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and data.get("error"):
        raise DataError(data.get("reason", "API error"))
    return data


async def search_places(query: str, count: int = 5) -> list[Place]:
    """Return up to `count` candidate places for a free-text query like 'Sunnyvale, CA'."""
    query = query.strip()
    if not query:
        raise DataError("Please give a location name.")

    key = query.lower()
    if key in KNOWN_SPOTS:
        return [KNOWN_SPOTS[key]]

    # "Santa Cruz, CA" -> name="Santa Cruz", qualifier="California"
    name, _, qualifier = query.partition(",")
    name, qualifier = name.strip(), qualifier.strip()
    qualifier = US_STATES.get(qualifier.upper(), qualifier)

    if not qualifier and name.lower() in KNOWN_SPOTS:
        return [KNOWN_SPOTS[name.lower()]]

    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        try:
            data = await _get_json(client, GEO_URL, {"name": name, "count": 20, "language": "en", "format": "json"})
        except httpx.HTTPError as e:
            raise DataError(f"Location lookup failed: {e}") from e

    results = data.get("results") or []
    if qualifier:
        q = qualifier.lower()
        filtered = [
            r for r in results
            if q in (r.get("admin1") or "").lower()
            or q in (r.get("country") or "").lower()
            or q == (r.get("country_code") or "").lower()
        ]
        results = filtered or results

    places = [
        Place(
            name=r["name"],
            lat=r["latitude"],
            lon=r["longitude"],
            region=r.get("admin1") or "",
            country=r.get("country") or "",
        )
        for r in results[:count]
    ]
    if not places:
        raise DataError(f"Couldn't find a place called '{query}'. Try adding a state or country, e.g. 'Austin, TX'.")
    return places


async def resolve_place(query: str) -> Place:
    return (await search_places(query, count=1))[0]


# --------------------------------------------------------------------------- #
# Forecast
# --------------------------------------------------------------------------- #

@dataclass
class Forecast:
    place: Place
    timezone: str
    utc_offset_seconds: int
    hours: list[dict]
    has_marine: bool
    has_air_quality: bool
    warnings: list[str] = field(default_factory=list)

    def local_now(self) -> datetime:
        return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=self.utc_offset_seconds)

    def index_at(self, when: datetime) -> int:
        """Index of the forecast hour closest to `when` (a naive local datetime)."""
        target = when.replace(minute=0, second=0, microsecond=0)
        if when.minute >= 30:
            target += timedelta(hours=1)
        stamp = target.strftime("%Y-%m-%dT%H:%M")
        for i, h in enumerate(self.hours):
            if h["time"] == stamp:
                return i
        first, last = self.hours[0]["time"], self.hours[-1]["time"]
        raise DataError(f"{stamp} is outside the forecast range ({first} to {last}).")

    def at(self, when: datetime | None = None) -> dict:
        return self.hours[self.index_at(when or self.local_now())]

    def upcoming(self, days: int) -> list[dict]:
        start = self.index_at(self.local_now())
        return self.hours[start:start + days * 24]


def _c_to_f(c):
    return None if c is None else round(c * 9 / 5 + 32, 1)


def _m_to_ft(m):
    return None if m is None else round(m * 3.28084, 1)


def build_hours(weather: dict, marine: dict | None, air: dict | None) -> list[dict]:
    """Merge the three API responses into one list of hourly dicts (pure, easy to test)."""
    w = weather["hourly"]
    m = (marine or {}).get("hourly") or {}
    a = (air or {}).get("hourly") or {}
    m_idx = {t: i for i, t in enumerate(m.get("time", []))}
    a_idx = {t: i for i, t in enumerate(a.get("time", []))}

    def pick(src: dict, idx: dict, key: str, t: str):
        i = idx.get(t)
        vals = src.get(key)
        return None if i is None or not vals else vals[i]

    hours = []
    for i, t in enumerate(w["time"]):
        hours.append({
            "time": t,
            "temp_f": w["temperature_2m"][i],
            "feels_like_f": w["apparent_temperature"][i],
            "humidity_pct": w["relative_humidity_2m"][i],
            "precip_prob_pct": w["precipitation_probability"][i],
            "precip_in": w["precipitation"][i],
            "wind_mph": w["wind_speed_10m"][i],
            "gust_mph": w["wind_gusts_10m"][i],
            "wind_dir_deg": w["wind_direction_10m"][i],
            "uv_index": w["uv_index"][i],
            "is_day": w["is_day"][i],
            "aqi": pick(a, a_idx, "us_aqi", t),
            "wave_ft": _m_to_ft(pick(m, m_idx, "wave_height", t)),
            "swell_ft": _m_to_ft(pick(m, m_idx, "swell_wave_height", t)),
            "swell_period_s": pick(m, m_idx, "swell_wave_period", t),
            "swell_dir_deg": pick(m, m_idx, "swell_wave_direction", t),
            "water_temp_f": _c_to_f(pick(m, m_idx, "sea_surface_temperature", t)),
        })
    return hours


_cache: dict[tuple, tuple[float, Forecast]] = {}


async def get_forecast(place: Place, days: int = 7) -> Forecast:
    """Fetch weather + marine + air quality for a place, cached for 15 minutes."""
    key = (round(place.lat, 3), round(place.lon, 3), days)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]

    common = {"latitude": place.lat, "longitude": place.lon, "timezone": "auto"}
    weather_params = {
        **common,
        "forecast_days": days,
        "hourly": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation_probability,"
                  "precipitation,wind_speed_10m,wind_gusts_10m,wind_direction_10m,uv_index,is_day",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
    }
    marine_params = {
        **common,
        "forecast_days": days,
        "cell_selection": "sea",
        "hourly": "wave_height,swell_wave_height,swell_wave_period,swell_wave_direction,sea_surface_temperature",
    }
    air_params = {**common, "forecast_days": min(days, 5), "hourly": "us_aqi"}

    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        weather, marine, air = await asyncio.gather(
            _get_json(client, WEATHER_URL, weather_params),
            _get_json(client, MARINE_URL, marine_params),
            _get_json(client, AIR_URL, air_params),
            return_exceptions=True,
        )

    if isinstance(weather, BaseException):
        raise DataError(f"Weather service unavailable right now ({weather}). Try again in a minute.")

    warnings = []
    if isinstance(marine, BaseException):
        warnings.append("Wave data unavailable (inland location or marine API down).")
        marine = None
    if isinstance(air, BaseException):
        warnings.append("Air-quality data unavailable right now.")
        air = None

    hours = build_hours(weather, marine, air)
    has_marine = any(h["wave_ft"] is not None for h in hours)
    if marine is not None and not has_marine:
        warnings.append("No wave data for this location (it's probably inland).")

    fc = Forecast(
        place=place,
        timezone=weather.get("timezone", "UTC"),
        utc_offset_seconds=weather.get("utc_offset_seconds", 0),
        hours=hours,
        has_marine=has_marine,
        has_air_quality=any(h["aqi"] is not None for h in hours),
        warnings=warnings,
    )
    _cache[key] = (time.monotonic(), fc)
    return fc


# --------------------------------------------------------------------------- #
# Friendly time parsing: "now", "tomorrow 7am", "saturday 4pm", ISO strings
# --------------------------------------------------------------------------- #

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$")


def parse_when(text: str | None, now: datetime) -> datetime:
    """Turn a human time into a naive local datetime, relative to `now` (location's local time)."""
    if text is None or not text.strip() or text.strip().lower() == "now":
        return now
    s = text.strip().lower()

    try:
        return datetime.fromisoformat(s.upper().replace("Z", "")).replace(tzinfo=None)
    except ValueError:
        pass

    day_word, _, time_part = s.partition(" ")
    if day_word in ("today", "tonight"):
        day = now.date()
    elif day_word == "tomorrow":
        day = (now + timedelta(days=1)).date()
    elif day_word in WEEKDAYS:
        delta = (WEEKDAYS.index(day_word) - now.weekday()) % 7
        day = (now + timedelta(days=delta)).date()
    else:
        day, time_part = now.date(), s  # just a time, e.g. "5pm"

    hour, minute = (19 if day_word == "tonight" else 9), 0
    if time_part.strip():
        m = _TIME_RE.match(time_part.strip())
        if not m:
            raise DataError(f"Couldn't understand the time '{text}'. Try 'now', 'tomorrow 7am' or '2026-11-20T15:00'.")
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == "pm" and hour < 12:
            hour += 12
        if m.group(3) == "am" and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            raise DataError(f"'{text}' isn't a valid time.")
    return datetime(day.year, day.month, day.day, hour, minute)
