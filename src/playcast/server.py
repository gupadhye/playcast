"""PlayCast MCP server.

Built on the official MCP Python SDK (v2, `MCPServer`). Exposes all three MCP primitives:
  * Tools      - actions the AI can call (score a sport, find the best time window, ...)
  * Resources  - read-only data the AI/client can load (scoring rules, your profile, history)
  * Prompts    - reusable templates that show up in the client's prompt menu

Run locally over stdio (what Claude Desktop uses):   playcast
Run as a remote HTTP server (e.g. on a cloud VM):    playcast --http --port 8000
"""

from __future__ import annotations

import argparse
import json

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError, ToolError

from playcast import store
from playcast.data import DataError, Forecast, Place, get_forecast, parse_when, resolve_place, search_places
from playcast.gear import gear_for
from playcast.scoring import RULES, SPORTS, best_windows, rules_as_dict, score_hour
from playcast.scoring import normalize_sport as _normalize

mcp = MCPServer(
    "PlayCast",
    instructions=(
        "PlayCast tells you whether it's a good time to play an outdoor sport (running, cycling, "
        "surfing, tennis, pickleball, soccer) at a place, using live weather, wave and air-quality data and "
        "per-sport scoring rules. Scores are 0-10. Always explain the main reasons behind a score. "
        "If the user doesn't name a location, the saved profile's home location is used. Times are "
        "the location's local time and accept 'now', 'tomorrow 7am', 'saturday 4pm' or ISO format."
    ),
)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

async def _place(location: str | None) -> Place:
    if not location:
        profile = store.get_profile() or {}
        location = profile.get("home_location")
        if not location:
            raise ToolError("No location given and no home location saved. Pass a location, "
                             "or call save_profile with home_location first.")
    try:
        return await resolve_place(location)
    except DataError as e:
        raise ToolError(str(e)) from e


async def _forecast_and_hour(location: str | None, when: str | None) -> tuple[Forecast, dict]:
    place = await _place(location)
    try:
        fc = await get_forecast(place)
        target = parse_when(when, fc.local_now())
        return fc, fc.at(target)
    except DataError as e:
        raise ToolError(str(e)) from e


def normalize_sport(sport: str) -> str:
    try:
        return _normalize(sport)
    except ValueError as e:
        raise ToolError(str(e)) from e


def _warnings(fc: Forecast, sport: str | None = None) -> list[str]:
    """Only mention missing wave data when the sport actually needs it."""
    return [w for w in fc.warnings if sport == "surfing" or "wave" not in w.lower()]


def _conditions_view(hour: dict) -> dict:
    return {k: v for k, v in hour.items() if v is not None}


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

@mcp.tool()
async def find_location(query: str) -> list[dict]:
    """Look up a place by name and return candidate matches with coordinates.

    Use this when a place name is ambiguous (e.g. 'Springfield') to confirm which one the user means.
    Accepts 'City', 'City, ST' (US state) or 'City, Country'.
    """
    try:
        return [p.to_dict() for p in await search_places(query, count=5)]
    except DataError as e:
        raise ToolError(str(e)) from e


@mcp.tool()
async def get_conditions(location: str = "", when: str = "") -> dict:
    """Get raw conditions for a place and time: temperature, wind, gusts, rain chance, UV,
    air quality (US AQI), and for coastal spots wave height, swell period and water temperature.

    Args:
        location: place name, e.g. 'Sunnyvale, CA' or 'Santa Cruz'. Defaults to the saved home location.
        when: local time at the location: 'now' (default), 'tomorrow 7am', 'saturday 4pm', or ISO.
    """
    fc, hour = await _forecast_and_hour(location, when)
    return {"place": fc.place.label, "timezone": fc.timezone,
            "conditions": _conditions_view(hour), "warnings": fc.warnings}


@mcp.tool()
async def score_sport(sport: str, location: str = "", when: str = "") -> dict:
    """Rate how good it is to play a sport at a place and time, from 0 (don't bother) to 10 (perfect),
    with the reasons, gear tips and how the user rated similar past sessions.

    Args:
        sport: one of running, cycling, surfing, tennis, pickleball, soccer.
        location: place name. Defaults to the saved home location.
        when: local time: 'now' (default), 'tomorrow 7am', 'saturday 4pm', or ISO.
    """
    sport = normalize_sport(sport)
    fc, hour = await _forecast_and_hour(location, when)
    result = score_hour(sport, hour, fc.place.beach_facing_deg)
    result["place"] = fc.place.label
    result["gear_tips"] = gear_for(sport, hour) if result["score"] is not None else []
    result["conditions"] = _conditions_view(hour)
    past = [s for s in store.recent_sessions(limit=50, sport=sport) if s["rating"] is not None][:3]
    if past:
        result["your_past_sessions"] = [
            {"when": s["session_time"], "location": s["location"], "you_rated": s["rating"],
             "playcast_predicted": s["playcast_score"], "notes": s["notes"]}
            for s in past
        ]
    if _warnings(fc, sport):
        result["warnings"] = _warnings(fc, sport)
    return result


@mcp.tool()
async def best_time_window(sport: str, location: str = "", days: int = 3,
                           duration_hours: int = 2, daylight_only: bool = True) -> dict:
    """Scan the forecast and return the top 3 time slots to play a sport.

    Args:
        sport: one of running, cycling, surfing, tennis, pickleball, soccer.
        location: place name. Defaults to the saved home location.
        days: how far ahead to look, 1-7 (default 3).
        duration_hours: how long the session is (default 2).
        daylight_only: only consider slots fully in daylight (default true).
    """
    sport = normalize_sport(sport)
    place = await _place(location)
    try:
        fc = await get_forecast(place)
    except DataError as e:
        raise ToolError(str(e)) from e
    hours = fc.upcoming(max(1, min(days, 7)))
    windows = best_windows(sport, hours, duration_hours, 3, daylight_only, place.beach_facing_deg)
    out = {"sport": sport, "place": place.label, "timezone": fc.timezone,
           "looked_ahead_days": days, "best_windows": windows}
    if not windows:
        out["note"] = ("No suitable window found (e.g. no wave data inland, or no daylight slots). "
                       "Try daylight_only=false or a different location.")
    if _warnings(fc, sport):
        out["warnings"] = _warnings(fc, sport)
    return out


@mcp.tool()
async def compare(sports: list[str], locations: list[str] | None = None, when: str = "") -> dict:
    """Rank several sports and/or locations against each other for the same time.

    Example: sports=['surfing', 'running'], locations=['Santa Cruz', 'Half Moon Bay'].

    Args:
        sports: one or more of running, cycling, surfing, tennis, pickleball, soccer.
        locations: one or more place names. Defaults to the saved home location.
        when: local time: 'now' (default), 'tomorrow 7am', 'saturday 4pm', or ISO.
    """
    norm = [normalize_sport(s) for s in sports]
    rows = []
    for loc in (locations or [None]):
        fc, hour = await _forecast_and_hour(loc, when)
        for sport in norm:
            r = score_hour(sport, hour, fc.place.beach_facing_deg)
            rows.append({
                "sport": sport, "place": fc.place.label, "time": hour["time"],
                "score": r["score"], "verdict": r["verdict"],
                "main_issue": r["issues"][0]["text"] if r["issues"] else "None: conditions look ideal",
            })
    rows.sort(key=lambda r: -1 if r["score"] is None else -r["score"])
    return {"ranking": rows, "winner": rows[0] if rows and rows[0]["score"] is not None else None}


@mcp.tool()
async def gear_tips(sport: str, location: str = "", when: str = "") -> dict:
    """Suggest what to wear/bring for a sport given the conditions (wetsuit thickness, layers,
    sunscreen, lights, ...).
    """
    sport = normalize_sport(sport)
    fc, hour = await _forecast_and_hour(location, when)
    return {"sport": sport, "place": fc.place.label, "time": hour["time"], "tips": gear_for(sport, hour)}


@mcp.tool()
def save_profile(name: str = "", home_location: str = "",
                 favorite_sports: list[str] | None = None, skill_level: str = "") -> dict:
    """Save or update the user's profile. Only the fields you pass are changed.

    Args:
        name: the user's first name.
        home_location: default place used when a location isn't given, e.g. 'Sunnyvale, CA'.
        favorite_sports: list of sports from running, cycling, surfing, tennis, pickleball, soccer.
        skill_level: beginner, intermediate or advanced.
    """
    if favorite_sports is not None:
        favorite_sports = [normalize_sport(s) for s in favorite_sports]
    return {"saved": store.save_profile(name or None, home_location or None,
                                        favorite_sports, skill_level or None)}


@mcp.tool()
async def log_session(sport: str, location: str, rating: int, notes: str = "",
                      when: str = "") -> dict:
    """Record a session the user actually did and how they rated it (1-10). PlayCast stores the
    conditions and its own predicted score, so future answers can mention how similar days went.
    """
    sport = normalize_sport(sport)
    if not 1 <= rating <= 10:
        raise ToolError("rating must be between 1 and 10.")
    notes, when = notes or None, when or None
    predicted, conditions, session_time = None, None, when
    try:
        fc, hour = await _forecast_and_hour(location, when)
        r = score_hour(sport, hour, fc.place.beach_facing_deg)
        predicted, conditions, session_time = r["score"], _conditions_view(hour), hour["time"]
    except ToolError:
        pass  # still log it even if conditions can't be fetched
    sid = store.log_session(sport, location, session_time, rating, predicted, notes, conditions)
    return {"logged_session_id": sid, "sport": sport, "location": location,
            "you_rated": rating, "playcast_predicted": predicted}


@mcp.tool()
def my_history(sport: str = "", limit: int = 10) -> list[dict]:
    """List the user's recently logged sessions, newest first, optionally for one sport."""
    sport = normalize_sport(sport) if sport else None
    rows = store.recent_sessions(limit=limit, sport=sport)
    for r in rows:
        r.pop("conditions", None)
    return rows


# --------------------------------------------------------------------------- #
# Resources
# --------------------------------------------------------------------------- #

@mcp.resource("sports://list", mime_type="application/json")
def sports_list() -> str:
    """The sports PlayCast supports, with a one-line summary of what matters for each."""
    return json.dumps({s: RULES[s]["summary"] for s in SPORTS}, indent=2)


@mcp.resource("sports://rules/{sport}", mime_type="application/json")
def sport_rules(sport: str) -> str:
    """The exact scoring thresholds PlayCast uses for a sport."""
    try:
        return json.dumps(rules_as_dict(sport), indent=2)
    except ValueError as e:
        raise ResourceNotFoundError(str(e)) from e


@mcp.resource("profile://me", mime_type="application/json")
def profile_resource() -> str:
    """The user's saved profile (name, home location, favorite sports, skill level)."""
    return json.dumps(store.get_profile() or {"note": "No profile saved yet."}, indent=2)


@mcp.resource("history://recent", mime_type="application/json")
def history_resource() -> str:
    """The user's 20 most recent logged sessions."""
    return json.dumps(store.recent_sessions(limit=20), indent=2)


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #

@mcp.prompt(title="Should I go today?")
def should_i_go(sport: str, location: str) -> str:
    """Quick go / no-go decision for one sport and place."""
    return (f"Should I go {sport} at {location} today? Use score_sport for now, and best_time_window "
            f"for today if now isn't great. Give me a clear yes/no, the score, the top 2 reasons, the "
            f"best time today, and what to bring.")


@mcp.prompt(title="Plan my weekend")
def weekend_plan(location: str) -> str:
    """Plan the best weekend slots across the user's favorite sports."""
    return (f"Plan my weekend around {location}. Read profile://me for my favorite sports (if none, use "
            f"running, cycling and tennis). For each sport call best_time_window with days=7, keep only "
            f"Saturday and Sunday slots, and lay out a weekend schedule with the best sport for each "
            f"morning and afternoon, with scores and a one-line reason each.")


@mcp.prompt(title="Compare two spots")
def compare_spots(sport: str, spot_a: str, spot_b: str) -> str:
    """Head-to-head comparison of two places for one sport."""
    return (f"Compare {spot_a} vs {spot_b} for {sport}. Use compare for right now and best_time_window "
            f"for each spot over the next 3 days. Tell me which spot wins today and which wins this "
            f"week, and why.")


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(description="PlayCast MCP server")
    parser.add_argument("--http", action="store_true", help="serve over Streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        if args.http:
            mcp.run(transport="streamable-http", host=args.host, port=args.port)
        else:
            mcp.run()
    except KeyboardInterrupt:
        pass  # Ctrl+C: the server has already shut down cleanly


if __name__ == "__main__":
    main()
