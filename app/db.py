"""SQLite schema and connection helpers for the local Divvy history app."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "divvy.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    html_hash TEXT NOT NULL UNIQUE,
    markup_signature TEXT,
    complete_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    collapsed_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rides (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    date_raw TEXT NOT NULL,
    start_station_raw TEXT,
    start_time_raw TEXT,
    end_station_raw TEXT,
    end_time_raw TEXT,
    duration_raw TEXT,
    duration_minutes REAL,
    price_summary_raw TEXT,
    price_total_raw TEXT,
    price_total REAL,
    bike_id TEXT,
    bike_type TEXT,
    details_status TEXT NOT NULL
        CHECK (details_status IN ('complete', 'error', 'collapsed')),
    cleaned INTEGER NOT NULL DEFAULT 0,
    dedup_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS station_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS alias_stations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_id INTEGER NOT NULL REFERENCES station_aliases(id) ON DELETE CASCADE,
    station_raw TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_a_id INTEGER NOT NULL REFERENCES station_aliases(id) ON DELETE CASCADE,
    alias_b_id INTEGER NOT NULL REFERENCES station_aliases(id) ON DELETE CASCADE,
    ride_count INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT,
    last_seen TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (alias_a_id, alias_b_id),
    CHECK (alias_a_id <= alias_b_id)
);

CREATE TABLE IF NOT EXISTS route_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id INTEGER NOT NULL UNIQUE REFERENCES routes(id) ON DELETE CASCADE,
    struck INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS import_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_id INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    raw_html TEXT NOT NULL,
    parsed_preview TEXT NOT NULL,
    error_reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'cleaned', 'discarded')),
    cleaned_ride_id INTEGER REFERENCES rides(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def connect(db_path=None) -> sqlite3.Connection:
    """Open SQLite with row access by column name and foreign keys enabled."""
    target = str(db_path) if db_path is not None else str(DEFAULT_DB_PATH)
    if target == ":memory:":
        conn = sqlite3.connect(":memory:")
    else:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables if they do not exist."""
    conn.executescript(SCHEMA)
    conn.commit()


def ensure_db(db_path=None) -> sqlite3.Connection:
    """Connect and initialize the schema."""
    conn = connect(db_path)
    init_db(conn)
    return conn


def recent_imports(conn: sqlite3.Connection, limit: int = 10) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM imports ORDER BY imported_at DESC, id DESC LIMIT ?", (limit,)
    ).fetchall()


def import_issues(conn: sqlite3.Connection, status: str | None = None) -> list[sqlite3.Row]:
    query = """
        SELECT i.id, i.import_id, i.raw_html, i.parsed_preview, i.error_reason,
               i.status, i.cleaned_ride_id, i.created_at, im.filename
        FROM import_issues i
        JOIN imports im ON im.id = i.import_id
    """
    params: tuple = ()
    if status is not None:
        query += " WHERE i.status = ?"
        params = (status,)
    query += " ORDER BY i.created_at DESC, i.id DESC"
    return conn.execute(query, params).fetchall()
