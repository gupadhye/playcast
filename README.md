# PlayCast 🏄‍♂️🚴🎾

**An MCP server that lets any AI assistant answer "Is it a good time to play ___?"**, using live weather, wave and air-quality data plus scoring rules written for each sport.

> Weather apps give you raw numbers. *Wind 18 mph* is fine for a run, annoying on a bike, and ruins a pickleball game. PlayCast turns conditions into a per-sport score from 0 to 10 and explains why.

Ask your AI client things like:

- "Is it good for surfing at Santa Cruz right now?"
- "When's the best time this week for a 2-hour ride in Sunnyvale?"
- "Tennis or pickleball tomorrow at 5pm?"
- "Compare Ocean Beach and Pacifica for surfing."

---

## What is MCP?

The **Model Context Protocol** is an open standard for connecting AI models to tools and data. You write a server once and any MCP client (Claude Desktop, Cursor, VS Code, your own app) can use it.

```
 You ──► AI client (Claude Desktop / playcast-client)
              │  MCP (JSON-RPC over stdio or HTTP)
              ▼
        PlayCast MCP server ──► Open-Meteo Weather API
         ├─ Tools               ├► Open-Meteo Marine API (waves, water temp)
         ├─ Resources           └► Open-Meteo Air Quality API (US AQI)
         ├─ Prompts
         ├─ Scoring engine (per-sport rules)
         └─ SQLite (profile + session history)
```

The LLM reads each tool's description, decides which tools to call, and turns the results into an answer. PlayCast fetches the data and does the scoring.

## MCP features used

PlayCast uses all three MCP server primitives:

| Primitive | What PlayCast exposes |
|---|---|
| **Tools** (actions the AI calls) | `score_sport`, `best_time_window`, `compare`, `gear_tips`, `get_conditions`, `find_location`, `save_profile`, `log_session`, `my_history` |
| **Resources** (data the AI reads) | `sports://list`, `sports://rules/{sport}` (template), `profile://me`, `history://recent` |
| **Prompts** (reusable templates) | *Should I go today?*, *Plan my weekend*, *Compare two spots* |

It also has:
- **State:** a SQLite database stores your profile (home location, favorite sports) and logged sessions, so answers can say "last time conditions were like this you rated it 8/10".
- **Two transports:** stdio for local clients, and Streamable HTTP (`playcast --http`) for hosting it remotely.
- **Two clients:** Claude Desktop, plus `playcast-client`, a small command-line MCP client in this repo.

## The scoring engine

Each sport is defined as data ([`scoring.py`](src/playcast/scoring.py)). Each factor has an **ideal range** (no penalty) and a **limit** (full penalty). Penalties ramp up linearly between the two and are capped at 1.5× past the limit. `score = 10 − total penalty`.

| Sport | What matters most |
|---|---|
| Running | Temperature, humidity, **air quality** (you breathe hard for a long time), UV, rain |
| Cycling | **Wind and gusts**, rain on the road, temperature |
| Surfing | **Wave height, swell period**, **wind direction vs. the beach** (offshore +1, onshore penalty), water temp |
| Tennis | **Rain** (wet courts), wind, heat |
| Pickleball | Like tennis, but the light plastic ball with holes makes it **much more wind-sensitive** |
| Soccer | **Heat, humidity and air quality** (90 minutes of running); rain is playable but slippery; wind affects long balls |

So the same windy but otherwise pleasant day (62°F, wind 18 mph, gusts 24) gets very different scores:

| Sport | Score | Why |
|---|---|---|
| Running | 9.5 | Wind barely matters on foot |
| Cycling | 7.3 | Headwinds and gusts cost points |
| Tennis | 6.8 | Wind starts pushing the ball around |
| Pickleball | **1.7** | The light holey ball goes everywhere |

Read the exact thresholds through the `sports://rules/{sport}` resource.

Verdicts: **8+ Great · 6+ Good · 4+ Meh · below 4 Skip it**

---

## Setup

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 automatically). No API keys: all data sources are free.

```bash
git clone https://github.com/gupadhye/playcast.git
cd playcast
uv sync
uv run pytest           # run the test suite
```

### Try it from the command line (no AI needed)

```bash
uv run playcast-client tools
uv run playcast-client score surfing "Santa Cruz"
uv run playcast-client score running "Sunnyvale, CA" --when "tomorrow 7am"
uv run playcast-client best cycling "Sunnyvale, CA" --days 5
uv run playcast-client read sports://rules/pickleball
uv run playcast-client call compare '{"sports": ["tennis", "pickleball"], "locations": ["Sunnyvale, CA"]}'
```

### Use it in Claude Desktop

1. Open Claude Desktop → **Settings → Developer → Edit Config**. This opens `claude_desktop_config.json`.
2. Add PlayCast (use the full paths on your machine; find uv's with `which uv`):

```json
{
  "mcpServers": {
    "playcast": {
      "command": "/Users/YOU/.local/bin/uv",
      "args": ["--directory", "/Users/YOU/playcast", "run", "playcast"]
    }
  }
}
```

3. Fully quit and reopen Claude Desktop. PlayCast's tools appear under the tools (🔨) icon, and its prompts under the **+** menu.

### Run as a remote server

```bash
uv run playcast --http --host 0.0.0.0 --port 8000   # MCP endpoint at http://HOST:8000/mcp
```

You can host this on a cloud VM or container and point any MCP client that supports Streamable HTTP at it.

### Debug with the MCP Inspector

```bash
uv run mcp dev src/playcast/server.py
```

---

## Project layout

```
src/playcast/
  server.py    MCP server: tools, resources, prompts, stdio/HTTP entry point
  data.py      Location lookup + Open-Meteo weather/marine/air-quality, 15-min cache, time parsing
  scoring.py   Per-sport rules, scoring engine, best-time-window search
  gear.py      Gear suggestions (wetsuit thickness, layers, sunscreen, lights)
  store.py     SQLite profile + session history (~/.playcast/playcast.db)
  client.py    Command-line MCP client (the other side of the protocol)
tests/         Scoring, MCP tools/resources/prompts, and an end-to-end stdio test
```

## Design choices

- **Rules as data, not if-statements.** Adding a sport (hiking, golf, kitesurfing) means adding one entry to `RULES`.
- **Explainable scores.** Every point lost is tied to a factor, so the AI can always say *why*.
- **Graceful degradation.** If the marine or air-quality API is down, or a location is inland, scoring continues with what's available and returns a warning.
- **Caching.** Forecasts are cached for 15 minutes per location, which avoids repeat API calls when the AI chains several tools.
- **Known spots.** The geocoder ranks by population, so plain "Santa Cruz" would resolve to Bolivia. Popular surf spots are built in, along with the direction each beach faces for offshore/onshore wind.

## Data sources

[Open-Meteo](https://open-meteo.com/) Weather, Marine and Air Quality APIs (free, no key, CC BY 4.0).
