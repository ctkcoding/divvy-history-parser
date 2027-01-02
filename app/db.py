"""SQLite schema and connection helpers for the local Bikeshare History app."""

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
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    -- Denormalized city labeling: with per-city databases every row in a given
    -- DB shares one city, but the column makes later merging/auditing and
    -- shared views trivial. Default keeps existing Chicago archives unchanged.
    city TEXT NOT NULL DEFAULT 'chicago'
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
    price_items TEXT,
    has_parking_fee INTEGER NOT NULL DEFAULT 0,
    free_ebike_program INTEGER NOT NULL DEFAULT 0,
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
    endpoint_a_key TEXT NOT NULL,
    endpoint_a_kind TEXT NOT NULL CHECK (endpoint_a_kind IN ('alias', 'station')),
    endpoint_a_alias_id INTEGER REFERENCES station_aliases(id) ON DELETE CASCADE,
    endpoint_a_station_raw TEXT,
    endpoint_b_key TEXT NOT NULL,
    endpoint_b_kind TEXT NOT NULL CHECK (endpoint_b_kind IN ('alias', 'station')),
    endpoint_b_alias_id INTEGER REFERENCES station_aliases(id) ON DELETE CASCADE,
    endpoint_b_station_raw TEXT,
    ride_count INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT,
    last_seen TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (endpoint_a_key, endpoint_b_key),
    CHECK (
        (endpoint_a_kind = 'alias' AND endpoint_a_alias_id IS NOT NULL AND endpoint_a_station_raw IS NULL)
        OR (endpoint_a_kind = 'station' AND endpoint_a_alias_id IS NULL AND endpoint_a_station_raw IS NOT NULL)
    ),
    CHECK (
        (endpoint_b_kind = 'alias' AND endpoint_b_alias_id IS NOT NULL AND endpoint_b_station_raw IS NULL)
        OR (endpoint_b_kind = 'station' AND endpoint_b_alias_id IS NULL AND endpoint_b_station_raw IS NOT NULL)
    ),
    CHECK (
        endpoint_a_key = CASE
            WHEN endpoint_a_kind = 'alias' THEN 'alias:' || endpoint_a_alias_id
            ELSE 'station:' || endpoint_a_station_raw
        END
    ),
    CHECK (
        endpoint_b_key = CASE
            WHEN endpoint_b_kind = 'alias' THEN 'alias:' || endpoint_b_alias_id
            ELSE 'station:' || endpoint_b_station_raw
        END
    )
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

-- 'system_snapshot' is the bundled station snapshot for every city
-- (Divvy / Citi Bike / Capital Bikeshare).
CREATE TABLE IF NOT EXISTS station_locations (
    station_raw TEXT PRIMARY KEY,
    latitude REAL,
    longitude REAL,
    source TEXT NOT NULL
        CHECK (source IN ('system_snapshot', 'photon', 'manual', 'unlocated')),
    confidence TEXT,
    geocode_error TEXT,
    geocoded_at TEXT,
    -- 1 when a lookup failed the zip-code sanity gate (Layer 1 postcode
    -- mismatch or Layer 2 ZCTA polygon check): the location is queued for the
    -- manual pin-placement mapper (plans/geocode_errors.md §5-§6).
    manual_queue INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

NEW_ROUTES_SCHEMA = """
CREATE TABLE routes_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint_a_key TEXT NOT NULL,
    endpoint_a_kind TEXT NOT NULL CHECK (endpoint_a_kind IN ('alias', 'station')),
    endpoint_a_alias_id INTEGER REFERENCES station_aliases(id) ON DELETE CASCADE,
    endpoint_a_station_raw TEXT,
    endpoint_b_key TEXT NOT NULL,
    endpoint_b_kind TEXT NOT NULL CHECK (endpoint_b_kind IN ('alias', 'station')),
    endpoint_b_alias_id INTEGER REFERENCES station_aliases(id) ON DELETE CASCADE,
    endpoint_b_station_raw TEXT,
    ride_count INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT,
    last_seen TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (endpoint_a_key, endpoint_b_key),
    CHECK (
        (endpoint_a_kind = 'alias' AND endpoint_a_alias_id IS NOT NULL AND endpoint_a_station_raw IS NULL)
        OR (endpoint_a_kind = 'station' AND endpoint_a_alias_id IS NULL AND endpoint_a_station_raw IS NOT NULL)
    ),
    CHECK (
        (endpoint_b_kind = 'alias' AND endpoint_b_alias_id IS NOT NULL AND endpoint_b_station_raw IS NULL)
        OR (endpoint_b_kind = 'station' AND endpoint_b_alias_id IS NULL AND endpoint_b_station_raw IS NOT NULL)
    ),
    CHECK (
        endpoint_a_key = CASE
            WHEN endpoint_a_kind = 'alias' THEN 'alias:' || endpoint_a_alias_id
            ELSE 'station:' || endpoint_a_station_raw
        END
    ),
    CHECK (
        endpoint_b_key = CASE
            WHEN endpoint_b_kind = 'alias' THEN 'alias:' || endpoint_b_alias_id
            ELSE 'station:' || endpoint_b_station_raw
        END
    )
);
"""

NEW_STATION_LOCATIONS_SCHEMA = """
CREATE TABLE station_locations_new (
    station_raw TEXT PRIMARY KEY,
    latitude REAL,
    longitude REAL,
    source TEXT NOT NULL
        CHECK (source IN ('system_snapshot', 'photon', 'manual', 'unlocated')),
    confidence TEXT,
    geocode_error TEXT,
    geocoded_at TEXT,
    manual_queue INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

ROUTES_INDEXES = """
CREATE INDEX IF NOT EXISTS routes_endpoint_a_key_idx ON routes(endpoint_a_key);
CREATE INDEX IF NOT EXISTS routes_endpoint_b_key_idx ON routes(endpoint_b_key);
CREATE INDEX IF NOT EXISTS routes_endpoint_a_alias_idx ON routes(endpoint_a_alias_id);
CREATE INDEX IF NOT EXISTS routes_endpoint_b_alias_idx ON routes(endpoint_b_alias_id);
CREATE INDEX IF NOT EXISTS routes_endpoint_a_station_idx ON routes(endpoint_a_station_raw);
CREATE INDEX IF NOT EXISTS routes_endpoint_b_station_idx ON routes(endpoint_b_station_raw);
"""


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def migrate_routes_table(conn: sqlite3.Connection) -> bool:
    """Migrate legacy alias-pair routes to generalized endpoint routes.

    Existing route IDs are copied verbatim so route_decisions survive. Foreign
    keys are disabled around the table swap so dropping the legacy routes table
    does not cascade-delete decisions.
    """
    columns = _table_columns(conn, "routes")
    if not columns or "endpoint_a_key" in columns:
        return False
    if "alias_a_id" not in columns or "alias_b_id" not in columns:
        return False

    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.executescript(NEW_ROUTES_SCHEMA)
        conn.execute(
            """
            INSERT INTO routes_new (
                id, endpoint_a_key, endpoint_a_kind, endpoint_a_alias_id,
                endpoint_a_station_raw, endpoint_b_key, endpoint_b_kind,
                endpoint_b_alias_id, endpoint_b_station_raw, ride_count,
                first_seen, last_seen, updated_at
            )
            SELECT id, 'alias:' || alias_a_id, 'alias', alias_a_id, NULL,
                   'alias:' || alias_b_id, 'alias', alias_b_id, NULL,
                   ride_count, first_seen, last_seen, updated_at
            FROM routes
            """
        )
        conn.execute("DROP TABLE routes")
        conn.execute("ALTER TABLE routes_new RENAME TO routes")
        conn.executescript(ROUTES_INDEXES)
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    return True


def migrate_rides_columns(conn: sqlite3.Connection) -> bool:
    """Add pricing-breakdown columns to an existing rides table in place."""
    columns = _table_columns(conn, "rides")
    if not columns:
        return False
    changed = False
    if "price_items" not in columns:
        conn.execute("ALTER TABLE rides ADD COLUMN price_items TEXT")
        changed = True
    if "has_parking_fee" not in columns:
        conn.execute(
            "ALTER TABLE rides ADD COLUMN has_parking_fee INTEGER NOT NULL DEFAULT 0"
        )
        changed = True
    if "free_ebike_program" not in columns:
        conn.execute(
            "ALTER TABLE rides ADD COLUMN free_ebike_program INTEGER NOT NULL DEFAULT 0"
        )
        changed = True
    return changed


def migrate_imports_city(conn: sqlite3.Connection) -> bool:
    """Add the denormalized ``imports.city`` label to an existing imports table."""
    columns = _table_columns(conn, "imports")
    if not columns or "city" in columns:
        return False
    conn.execute("ALTER TABLE imports ADD COLUMN city TEXT NOT NULL DEFAULT 'chicago'")
    return True


def migrate_station_locations_queue(conn: sqlite3.Connection) -> bool:
    """Add the ``manual_queue`` flag to an existing station_locations table."""
    columns = _table_columns(conn, "station_locations")
    if not columns or "manual_queue" in columns:
        return False
    conn.execute(
        "ALTER TABLE station_locations ADD COLUMN manual_queue INTEGER NOT NULL DEFAULT 0"
    )
    return True


def migrate_station_locations_source(conn: sqlite3.Connection) -> bool:
    """Rename the legacy ``divvy_snapshot`` source value to ``system_snapshot``.

    SQLite cannot alter a CHECK constraint in place, so rebuild the table and
    copy every row, converting only the old source value. Idempotent once the
    new CHECK is in place.
    """
    columns = _table_columns(conn, "station_locations")
    if not columns:
        return False
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'station_locations'"
    ).fetchone()
    table_sql = row["sql"] if row and row["sql"] else ""
    if "'divvy_snapshot'" not in table_sql:
        return False

    conn.commit()
    conn.executescript(NEW_STATION_LOCATIONS_SCHEMA)
    conn.execute(
        """
        INSERT INTO station_locations_new (
            station_raw, latitude, longitude, source, confidence,
            geocode_error, geocoded_at, manual_queue, updated_at
        )
        SELECT station_raw, latitude, longitude,
               CASE source WHEN 'divvy_snapshot' THEN 'system_snapshot' ELSE source END,
               confidence, geocode_error, geocoded_at, manual_queue, updated_at
        FROM station_locations
        """
    )
    conn.execute("DROP TABLE station_locations")
    conn.execute("ALTER TABLE station_locations_new RENAME TO station_locations")
    conn.commit()
    return True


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
    """Create all tables if they do not exist and migrate legacy routes/columns."""
    conn.executescript(SCHEMA)
    conn.commit()
    migrate_routes_table(conn)
    migrate_rides_columns(conn)
    migrate_imports_city(conn)
    migrate_station_locations_queue(conn)
    migrate_station_locations_source(conn)
    conn.executescript(ROUTES_INDEXES)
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


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    """Read a persisted app setting; return the default when absent."""
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row is not None else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Persist an app setting, creating or updating its row."""
    conn.execute(
        """
        INSERT INTO app_settings (key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE
        SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        """,
        (key, value),
    )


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


def import_options(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """All uploads newest-first for the raw rides import filter."""
    return conn.execute(
        """
        SELECT id, filename, imported_at, complete_count, error_count,
               collapsed_count, duplicate_count, city
        FROM imports
        ORDER BY imported_at DESC, id DESC
        """
    ).fetchall()


def rides_table(conn: sqlite3.Connection, import_id: int | None = None) -> list[sqlite3.Row]:
    """Raw normalized ride rows with alias labels and source upload filename."""
    query = """
        SELECT r.id, r.date_raw, r.start_station_raw,
               sa.name AS start_alias_name,
               r.start_time_raw, r.end_station_raw,
               ea.name AS end_alias_name,
               r.end_time_raw, r.duration_raw, r.duration_minutes,
               r.price_summary_raw, r.price_total_raw, r.price_total,
               r.price_items, r.has_parking_fee,
               r.bike_id, r.bike_type, r.details_status, r.cleaned,
               im.filename
        FROM rides r
        JOIN imports im ON im.id = r.import_id
        LEFT JOIN alias_stations ast ON ast.station_raw = r.start_station_raw
        LEFT JOIN station_aliases sa ON sa.id = ast.alias_id
        LEFT JOIN alias_stations aet ON aet.station_raw = r.end_station_raw
        LEFT JOIN station_aliases ea ON ea.id = aet.alias_id
    """
    params: tuple = ()
    if import_id is not None:
        query += " WHERE r.import_id = ?"
        params = (import_id,)
    query += " ORDER BY r.id DESC"
    return conn.execute(query, params).fetchall()


def ride_issues(conn: sqlite3.Connection, import_id: int | None = None) -> list[sqlite3.Row]:
    """Non-normalized quarantine records (pending or discarded) for raw rides."""
    query = """
        SELECT i.id, i.import_id, i.parsed_preview, i.error_reason,
               i.status, i.cleaned_ride_id, i.created_at, im.filename
        FROM import_issues i
        JOIN imports im ON im.id = i.import_id
        WHERE i.status IN ('pending', 'discarded')
    """
    params: tuple = ()
    if import_id is not None:
        query += " AND i.import_id = ?"
        params = (import_id,)
    query += " ORDER BY i.created_at DESC, i.id DESC"
    return conn.execute(query, params).fetchall()
