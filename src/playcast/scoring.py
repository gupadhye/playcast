"""Scoring engine: turns raw conditions into a 0-10 score per sport, with reasons.

Each sport is pure data: for every factor it has an IDEAL range (no penalty) and a
LIMIT range (full penalty). Outside the ideal range the penalty ramps up linearly,
and keeps growing (up to 1.5x) past the limit. Score = 10 - total penalty.

That makes the same weather score very differently per sport, e.g. 18 mph wind:
pickleball (light, holey ball) is hit hard, tennis less so, surfing barely cares
unless the wind is onshore.
"""

from __future__ import annotations

from dataclasses import dataclass

SPORTS = ("running", "cycling", "surfing", "tennis", "pickleball", "soccer")


@dataclass(frozen=True)
class Factor:
    key: str            # field in the hourly conditions dict
    label: str
    unit: str
    ideal: tuple[float, float]
    limit: tuple[float, float]
    weight: float       # max penalty (points) at the limit

    def penalty(self, value: float) -> float:
        lo, hi = self.ideal
        if lo <= value <= hi:
            return 0.0
        if value < lo:
            span = max(lo - self.limit[0], 1e-9)
            frac = (lo - value) / span
        else:
            span = max(self.limit[1] - hi, 1e-9)
            frac = (value - hi) / span
        return round(self.weight * min(frac, 1.5), 2)


def _f(key, label, unit, ideal, limit, weight):
    return Factor(key, label, unit, ideal, limit, weight)


# Factor templates shared by several sports
TEMP = lambda ideal, limit, w: _f("temp_f", "Temperature", "°F", ideal, limit, w)
WIND = lambda ideal, limit, w: _f("wind_mph", "Wind", "mph", ideal, limit, w)
GUST = lambda ideal, limit, w: _f("gust_mph", "Gusts", "mph", ideal, limit, w)
RAIN = lambda ideal, limit, w: _f("precip_prob_pct", "Rain chance", "%", ideal, limit, w)
AQI = lambda ideal, limit, w: _f("aqi", "Air quality (US AQI)", "", ideal, limit, w)
UV = lambda ideal, limit, w: _f("uv_index", "UV index", "", ideal, limit, w)

RULES: dict[str, dict] = {
    "running": {
        "summary": "Heat, humidity and air quality matter most: you're breathing hard for a long time.",
        "night_penalty": 1.5,
        "factors": [
            TEMP((45, 65), (25, 90), 4),
            _f("humidity_pct", "Humidity", "%", (0, 70), (0, 95), 1.5),
            AQI((0, 50), (0, 150), 5),
            UV((0, 5), (0, 10), 1),
            RAIN((0, 20), (0, 80), 2.5),
            WIND((0, 12), (0, 30), 1.5),
        ],
    },
    "cycling": {
        "summary": "Wind is the big one (headwinds and gusts), then rain on the road and temperature.",
        "night_penalty": 3,
        "factors": [
            TEMP((55, 78), (35, 95), 3),
            WIND((0, 10), (0, 25), 4),
            GUST((0, 18), (0, 40), 2),
            RAIN((0, 15), (0, 60), 4),
            AQI((0, 75), (0, 175), 2.5),
            UV((0, 6), (0, 11), 0.5),
        ],
    },
    "surfing": {
        "summary": "Waves first (size and swell period), then wind direction: offshore grooms waves, onshore makes them choppy.",
        "night_penalty": 5,
        "needs_marine": True,
        "factors": [
            _f("wave_ft", "Wave height", "ft", (3, 8), (1, 15), 4),
            _f("swell_period_s", "Swell period", "s", (10, 18), (5, 25), 3),
            WIND((0, 8), (0, 25), 2.5),
            _f("water_temp_f", "Water temperature", "°F", (58, 80), (45, 90), 1),
            RAIN((0, 50), (0, 100), 0.5),
        ],
    },
    "tennis": {
        "summary": "Rain is a dealbreaker (wet courts), then wind and heat.",
        "night_penalty": 2,
        "factors": [
            RAIN((0, 10), (0, 50), 5),
            WIND((0, 10), (0, 22), 3.5),
            GUST((0, 15), (0, 30), 1.5),
            TEMP((55, 85), (40, 100), 2.5),
            AQI((0, 100), (0, 200), 1.5),
            UV((0, 7), (0, 11), 0.5),
        ],
    },
    "pickleball": {
        "summary": "Like tennis, but the light plastic ball with holes is much more wind-sensitive.",
        "night_penalty": 2,
        "factors": [
            RAIN((0, 10), (0, 50), 5),
            WIND((0, 6), (0, 15), 4.5),
            GUST((0, 10), (0, 22), 2),
            TEMP((55, 85), (40, 100), 2.5),
            AQI((0, 100), (0, 200), 1.5),
            UV((0, 7), (0, 11), 0.5),
        ],
    },
    "soccer": {
        "summary": "You run for 90 minutes, so heat, humidity and air quality matter most. Rain is playable "
                   "but makes the field slippery; wind pushes long balls around.",
        "night_penalty": 2,
        "factors": [
            TEMP((50, 75), (30, 95), 3.5),
            _f("humidity_pct", "Humidity", "%", (0, 70), (0, 95), 1.5),
            AQI((0, 75), (0, 175), 4),
            RAIN((0, 30), (0, 85), 3),
            WIND((0, 12), (0, 28), 2),
            GUST((0, 20), (0, 40), 1),
            UV((0, 6), (0, 11), 0.5),
        ],
    },
}


def normalize_sport(sport: str) -> str:
    s = sport.strip().lower()
    aliases = {"run": "running", "jog": "running", "jogging": "running", "bike": "cycling",
               "biking": "cycling", "ride": "cycling", "surf": "surfing", "pickle": "pickleball",
               "futbol": "soccer", "fútbol": "soccer"}
    s = aliases.get(s, s)
    if s not in RULES:
        raise ValueError(f"Unknown sport '{sport}'. Supported: {', '.join(SPORTS)}.")
    return s


def angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return 360 - d if d > 180 else d


def verdict(score: float) -> str:
    if score >= 8:
        return "Great"
    if score >= 6:
        return "Good"
    if score >= 4:
        return "Meh"
    return "Skip it"


def _fmt(v: float, unit: str) -> str:
    v = round(v) if abs(v) >= 10 else round(v, 1)
    return f"{v}{unit}" if unit in ("°F", "%") else f"{v} {unit}".strip()


def score_hour(sport: str, hour: dict, beach_facing_deg: float | None = None) -> dict:
    """Score one hour of conditions for one sport. Pure function: no I/O."""
    sport = normalize_sport(sport)
    rules = RULES[sport]

    if rules.get("needs_marine") and hour.get("wave_ft") is None:
        return {
            "sport": sport, "time": hour.get("time"), "score": None, "verdict": "Not available",
            "issues": [{"factor": "Waves", "penalty": 0,
                        "text": "No wave data here: this location looks inland. Try a beach, e.g. 'Santa Cruz' or 'Ocean Beach'."}],
            "positives": [], "skipped": [],
        }

    total = 0.0
    issues, positives, skipped = [], [], []
    for f in rules["factors"]:
        value = hour.get(f.key)
        if value is None:
            skipped.append(f.label)
            continue
        p = f.penalty(value)
        rng = f"{_fmt(f.ideal[0], '')}–{_fmt(f.ideal[1], f.unit)}"
        if p > 0:
            side = "below" if value < f.ideal[0] else "above"
            issues.append({"factor": f.label, "penalty": p,
                           "text": f"{f.label} {_fmt(value, f.unit)} is {side} the ideal {rng}"})
            total += p
        else:
            positives.append(f"{f.label} {_fmt(value, f.unit)} is in the ideal range ({rng})")

    # Surf-specific: wind direction relative to the beach.
    if sport == "surfing" and beach_facing_deg is not None and hour.get("wind_dir_deg") is not None:
        wind = hour.get("wind_mph") or 0
        wind_from = hour["wind_dir_deg"]
        if wind >= 3:
            if angle_diff(wind_from, (beach_facing_deg + 180) % 360) <= 45:
                total -= 1.0
                positives.append(f"Offshore wind ({_fmt(wind, 'mph')}) grooms the waves (+1)")
            elif angle_diff(wind_from, beach_facing_deg) <= 60:
                p = round(1.5 * min(wind / 10, 1.5), 2)
                total += p
                issues.append({"factor": "Wind direction", "penalty": p,
                               "text": f"Onshore wind ({_fmt(wind, 'mph')}) makes the waves choppy"})

    if hour.get("is_day") == 0:
        p = rules["night_penalty"]
        total += p
        issues.append({"factor": "Daylight", "penalty": p, "text": "It's dark at this hour"})

    score = round(min(10.0, max(0.0, 10.0 - total)), 1)
    issues.sort(key=lambda i: -i["penalty"])
    return {
        "sport": sport,
        "time": hour.get("time"),
        "score": score,
        "verdict": verdict(score),
        "issues": issues,
        "positives": positives,
        "skipped": skipped,
    }


def best_windows(sport: str, hours: list[dict], duration_hours: int = 2, top_n: int = 3,
                 daylight_only: bool = True, beach_facing_deg: float | None = None) -> list[dict]:
    """Slide a window of `duration_hours` across the forecast and return the best non-overlapping slots."""
    duration_hours = max(1, duration_hours)
    scored = [score_hour(sport, h, beach_facing_deg) for h in hours]
    candidates = []
    for start in range(0, len(hours) - duration_hours + 1):
        chunk = scored[start:start + duration_hours]
        if any(s["score"] is None for s in chunk):
            continue
        if daylight_only and any(hours[i]["is_day"] == 0 for i in range(start, start + duration_hours)):
            continue
        avg = sum(s["score"] for s in chunk) / duration_hours
        candidates.append((avg, start))

    candidates.sort(key=lambda c: (-c[0], c[1]))
    taken: set[int] = set()
    results = []
    for avg, start in candidates:
        span = set(range(start, start + duration_hours))
        if span & taken:
            continue
        taken |= span
        chunk = scored[start:start + duration_hours]
        worst = max((i for s in chunk for i in s["issues"]), key=lambda i: i["penalty"], default=None)
        results.append({
            "start": hours[start]["time"],
            "end": hours[start + duration_hours - 1]["time"],
            "avg_score": round(avg, 1),
            "verdict": verdict(avg),
            "main_issue": worst["text"] if worst else "None: conditions look ideal",
        })
        if len(results) == top_n:
            break
    return results


def rules_as_dict(sport: str) -> dict:
    """Human/AI-readable version of a sport's rules (served as an MCP resource)."""
    sport = normalize_sport(sport)
    r = RULES[sport]
    return {
        "sport": sport,
        "summary": r["summary"],
        "night_penalty": r["night_penalty"],
        "factors": [
            {"factor": f.label, "field": f.key, "unit": f.unit, "ideal": list(f.ideal),
             "full_penalty_at": list(f.limit), "max_penalty": f.weight}
            for f in r["factors"]
        ],
        "notes": ("Surfing also uses wind direction vs. the beach: offshore +1, onshore up to -2.25."
                  if sport == "surfing" else ""),
    }
