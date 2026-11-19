"""SQLite persistence: the user's profile and a log of past sessions.

DB location: $PLAYCAST_DB, or ~/.playcast/playcast.db by default.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT,
    home_location TEXT,
    favorite_sports TEXT,   -- JSON list
    skill_level TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sport TEXT NOT NULL,
    location TEXT NOT NULL,
    session_time TEXT,
    rating INTEGER,         -- how the user rated it, 1-10
    playcast_score REAL,    -- what PlayCast predicted
    notes TEXT,
    conditions TEXT,        -- JSON snapshot
    created_at TEXT
);
"""


def db_path() -> Path:
    return Path(os.environ.get("PLAYCAST_DB", Path.home() / ".playcast" / "playcast.db"))


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_profile() -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM profile WHERE id = 1").fetchone()
    if not row:
        return None
    d = dict(row)
    d.pop("id")
    d["favorite_sports"] = json.loads(d["favorite_sports"] or "[]")
    return d


def save_profile(name: str | None, home_location: str | None,
                 favorite_sports: list[str] | None, skill_level: str | None) -> dict:
    current = get_profile() or {}
    merged = {
        "name": name if name is not None else current.get("name"),
        "home_location": home_location if home_location is not None else current.get("home_location"),
        "favorite_sports": favorite_sports if favorite_sports is not None else current.get("favorite_sports", []),
        "skill_level": skill_level if skill_level is not None else current.get("skill_level"),
    }
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO profile (id, name, home_location, favorite_sports, skill_level, updated_at) "
            "VALUES (1, ?, ?, ?, ?, ?)",
            (merged["name"], merged["home_location"], json.dumps(merged["favorite_sports"]),
             merged["skill_level"], datetime.now().isoformat(timespec="seconds")),
        )
    return get_profile()


def log_session(sport: str, location: str, session_time: str | None, rating: int | None,
                playcast_score: float | None, notes: str | None, conditions: dict | None) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO sessions (sport, location, session_time, rating, playcast_score, notes, conditions, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sport, location, session_time, rating, playcast_score, notes,
             json.dumps(conditions) if conditions else None, datetime.now().isoformat(timespec="seconds")),
        )
        return cur.lastrowid


def recent_sessions(limit: int = 20, sport: str | None = None) -> list[dict]:
    q = "SELECT * FROM sessions"
    args: list = []
    if sport:
        q += " WHERE sport = ?"
        args.append(sport)
    q += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with connect() as conn:
        rows = conn.execute(q, args).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["conditions"] = json.loads(d["conditions"]) if d["conditions"] else None
        out.append(d)
    return out
