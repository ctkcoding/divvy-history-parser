"""Station alias management with one-alias-per-station enforcement."""

from __future__ import annotations

import sqlite3

from app.db import connect, init_db
from app.routes import rebuild_routes


def _clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValueError("Alias name cannot be empty.")
    return cleaned


def create_alias(conn: sqlite3.Connection, name: str) -> int:
    cleaned = _clean_name(name)
    try:
        cursor = conn.execute("INSERT INTO station_aliases (name) VALUES (?)", (cleaned,))
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Alias '{cleaned}' already exists.") from exc
    return cursor.lastrowid


def rename_alias(conn: sqlite3.Connection, alias_id: int, name: str) -> None:
    cleaned = _clean_name(name)
    try:
        conn.execute(
            "UPDATE station_aliases SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (cleaned, alias_id),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Alias '{cleaned}' already exists.") from exc


def delete_alias(conn: sqlite3.Connection, alias_id: int) -> None:
    conn.execute("DELETE FROM station_aliases WHERE id = ?", (alias_id,))
    rebuild_routes(conn)


def assign_station(conn: sqlite3.Connection, alias_id: int, station_raw: str) -> None:
    station = " ".join(station_raw.split())
    if not station:
        raise ValueError("Station name cannot be empty.")
    alias = conn.execute("SELECT id FROM station_aliases WHERE id = ?", (alias_id,)).fetchone()
    if alias is None:
        raise ValueError(f"Alias {alias_id} does not exist.")
    conn.execute(
        """
        INSERT INTO alias_stations (alias_id, station_raw)
        VALUES (?, ?)
        ON CONFLICT(station_raw) DO UPDATE
        SET alias_id = excluded.alias_id, updated_at = CURRENT_TIMESTAMP
        """,
        (alias_id, station),
    )
    rebuild_routes(conn)


def unassign_station(conn: sqlite3.Connection, station_raw: str) -> None:
    station = " ".join(station_raw.split())
    if not station:
        raise ValueError("Station name cannot be empty.")
    cursor = conn.execute(
        "DELETE FROM alias_stations WHERE station_raw = ?",
        (station,),
    )
    if cursor.rowcount == 0:
        raise ValueError(f"Station '{station}' is not mapped.")
    rebuild_routes(conn)


def list_aliases(conn: sqlite3.Connection) -> list[dict[str, object]]:
    aliases = conn.execute(
        "SELECT id, name FROM station_aliases ORDER BY name ASC"
    ).fetchall()
    result = []
    for alias in aliases:
        stations = conn.execute(
            "SELECT station_raw FROM alias_stations WHERE alias_id = ? ORDER BY station_raw ASC",
            (alias["id"],),
        ).fetchall()
        result.append(
            {
                "id": alias["id"],
                "name": alias["name"],
                "stations": [row["station_raw"] for row in stations],
            }
        )
    return result


def unmapped_stations(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT station_raw, COUNT(*) AS ride_count
        FROM (
            SELECT start_station_raw AS station_raw FROM rides WHERE start_station_raw IS NOT NULL
            UNION ALL
            SELECT end_station_raw AS station_raw FROM rides WHERE end_station_raw IS NOT NULL
        )
        WHERE station_raw NOT IN (SELECT station_raw FROM alias_stations)
        GROUP BY station_raw
        ORDER BY ride_count DESC, station_raw ASC
        """
    ).fetchall()


def ensure_aliases(db_path=None) -> sqlite3.Connection:
    conn = connect(db_path)
    init_db(conn)
    return conn
