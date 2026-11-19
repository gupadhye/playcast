"""Tests for the MCP layer: tools, resources and prompts, with the network stubbed out."""

import asyncio
import json
from datetime import datetime

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from conftest import make_forecast
from playcast import server
from playcast.data import Place


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def fake_network(monkeypatch):
    places = {
        "santa cruz": Place("Santa Cruz", 36.95, -122.03, "California", "United States", 200),
        "sunnyvale, ca": Place("Sunnyvale", 37.37, -122.04, "California", "United States"),
    }

    async def fake_resolve(q):
        return places.get(q.lower(), Place(q, 37.0, -122.0))

    async def fake_forecast(place, days=7):
        fc = make_forecast(place=place)
        fc.local_now = lambda: datetime(2026, 11, 20, 10, 0)
        return fc

    monkeypatch.setattr(server, "resolve_place", fake_resolve)
    monkeypatch.setattr(server, "get_forecast", fake_forecast)


def call(tool, args):
    """Call a tool through the MCP server the way a client would, and return the structured result."""
    out = run(server.mcp.call_tool(tool, args))
    assert not out.is_error, out.content[0].text
    if out.structured_content is not None:
        return out.structured_content.get("result", out.structured_content)
    return json.loads(out.content[0].text)


def test_server_exposes_all_three_primitives():
    tools = {t.name for t in run(server.mcp.list_tools())}
    assert {"score_sport", "best_time_window", "compare", "gear_tips", "get_conditions",
            "find_location", "save_profile", "log_session", "my_history"} <= tools
    resources = {str(r.uri) for r in run(server.mcp.list_resources())}
    assert {"sports://list", "profile://me", "history://recent"} <= resources
    templates = {t.uri_template for t in run(server.mcp.list_resource_templates())}
    assert "sports://rules/{sport}" in templates
    prompts = {p.name for p in run(server.mcp.list_prompts())}
    assert {"should_i_go", "weekend_plan", "compare_spots"} <= prompts


def test_score_sport_tool():
    r = call("score_sport", {"sport": "surfing", "location": "Santa Cruz"})
    assert r["place"].startswith("Santa Cruz")
    assert 0 <= r["score"] <= 10
    assert r["gear_tips"]
    assert r["conditions"]["time"] == "2026-11-20T10:00"


def test_score_sport_with_friendly_time():
    r = call("score_sport", {"sport": "running", "location": "Sunnyvale, CA", "when": "tomorrow 7am"})
    assert r["time"] == "2026-11-21T07:00"


def test_best_time_window_tool():
    r = call("best_time_window", {"sport": "tennis", "location": "Sunnyvale, CA", "days": 2})
    assert len(r["best_windows"]) == 3


def test_compare_tool_ranks_results():
    r = call("compare", {"sports": ["tennis", "surfing"], "locations": ["Santa Cruz", "Sunnyvale, CA"]})
    scores = [row["score"] for row in r["ranking"] if row["score"] is not None]
    assert scores == sorted(scores, reverse=True)
    assert len(r["ranking"]) == 4


def test_profile_default_location_and_history():
    call("save_profile", {"name": "Gaurav", "home_location": "Sunnyvale, CA", "favorite_sports": ["bike", "run"]})
    prof = json.loads(run(server.mcp.read_resource("profile://me"))[0].content)
    assert prof["favorite_sports"] == ["cycling", "running"]

    r = call("score_sport", {"sport": "cycling"})   # no location -> uses home
    assert r["place"].startswith("Sunnyvale")

    logged = call("log_session", {"sport": "cycling", "location": "Sunnyvale, CA", "rating": 8, "notes": "great ride"})
    assert logged["playcast_predicted"] is not None
    r = call("score_sport", {"sport": "cycling"})
    assert r["your_past_sessions"][0]["you_rated"] == 8
    assert call("my_history", {})[0]["notes"] == "great ride"


def test_missing_location_without_profile_errors_helpfully():
    with pytest.raises(ToolError, match="home location"):
        run(server.mcp.call_tool("score_sport", {"sport": "running"}))


def test_unknown_sport_error_message_is_kept():
    with pytest.raises(ToolError, match="Supported: running"):
        run(server.mcp.call_tool("score_sport", {"sport": "curling", "location": "Santa Cruz"}))


def test_rules_resource():
    rules = json.loads(run(server.mcp.read_resource("sports://rules/pickleball"))[0].content)
    assert rules["sport"] == "pickleball"
    assert any(f["factor"] == "Wind" for f in rules["factors"])


def test_prompt_renders():
    res = run(server.mcp.get_prompt("should_i_go", {"sport": "surfing", "location": "Santa Cruz"}))
    assert "Santa Cruz" in res.messages[0].content.text


def test_real_stdio_client_can_connect():
    """End-to-end over the real MCP stdio transport (no network needed to list tools)."""
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    from playcast.client import server_params

    async def go():
        async with stdio_client(server_params()) as (r, w):
            async with ClientSession(r, w) as s:
                init = await s.initialize()
                tools = await s.list_tools()
                bad = await s.call_tool("score_sport", {"sport": "curling", "location": "x"})
                return init.server_info.name, {t.name for t in tools.tools}, bad

    name, tools, bad = run(go())
    assert bad.is_error and "Supported" in bad.content[0].text   # error reaches the AI as text
    assert name == "PlayCast"
    assert "score_sport" in tools
