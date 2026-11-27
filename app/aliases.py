"""Station alias management with one-alias-per-station enforcement."""

from __future__ import annotations

import sqlite3

from app.db import connect, init_db
from app.routes import (
    alias_endpoint_key,
    canonical_endpoint_pair,
    normalize_station_raw,
    rebuild_routes,
    route_pair_label,
    station_endpoint_key,
)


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


def station_is_mapped(conn: sqlite3.Connection, station_raw: str) -> bool:
    station = normalize_station_raw(station_raw)
    row = conn.execute(
        "SELECT 1 FROM alias_stations WHERE station_raw = ?", (station,)
    ).fetchone()
    return row is not None


def station_mapping_mode(conn: sqlite3.Connection, station_raw: str) -> str:
    return "reassign" if station_is_mapped(conn, station_raw) else "assign"


def _alias_map(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT station_raw, alias_id FROM alias_stations").fetchall()
    return {row["station_raw"]: row["alias_id"] for row in rows}


def _hypothetical_route_keys(
    conn: sqlite3.Connection, alias_map: dict[str, int]
) -> set[tuple[str, str]]:
    rows = conn.execute(
        """
        SELECT start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()
    keys: set[tuple[str, str]] = set()
    for row in rows:
        start_raw = normalize_station_raw(row["start_station_raw"])
        end_raw = normalize_station_raw(row["end_station_raw"])
        start_key = (
            alias_endpoint_key(alias_map[start_raw])
            if start_raw in alias_map
            else station_endpoint_key(start_raw)
        )
        end_key = (
            alias_endpoint_key(alias_map[end_raw])
            if end_raw in alias_map
            else station_endpoint_key(end_raw)
        )
        keys.add(canonical_endpoint_pair(start_key, end_key))
    return keys


def _struck_routes_at_endpoint(
    conn: sqlite3.Connection, endpoint_key: str
) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT rt.id, rt.endpoint_a_key, rt.endpoint_b_key, d.reason
        FROM routes rt
        JOIN route_decisions d ON d.route_id = rt.id
        WHERE d.struck = 1
          AND (rt.endpoint_a_key = ? OR rt.endpoint_b_key = ?)
        ORDER BY rt.ride_count DESC, rt.id ASC
        """,
        (endpoint_key, endpoint_key),
    ).fetchall()


def strike_migration_plan(
    conn: sqlite3.Connection,
    station_raw: str,
    alias_id: int | None = None,
    mode: str = "assign",
) -> list[dict[str, object]]:
    """List affected struck routes grouped by their resulting route.

    Only old routes that disappear after the mapping change are affected. If an
    old route still exists after the change, its strike stays untouched.
    """
    station = normalize_station_raw(station_raw)
    if not station:
        raise ValueError("Station name cannot be empty.")
    current_map = _alias_map(conn)
    old_alias_id = current_map.get(station)

    if mode == "assign":
        if old_alias_id is not None:
            raise ValueError("Station is already mapped; use reassign mode.")
        if alias_id is None:
            raise ValueError("Choose an alias before submitting.")
        old_key = station_endpoint_key(station)
        new_key = alias_endpoint_key(alias_id)
        hypothetical = dict(current_map)
        hypothetical[station] = alias_id
    elif mode == "reassign":
        if old_alias_id is None:
            raise ValueError("Station is not mapped; use assign mode.")
        if alias_id is None:
            raise ValueError("Choose an alias before submitting.")
        old_key = alias_endpoint_key(old_alias_id)
        new_key = alias_endpoint_key(alias_id)
        hypothetical = dict(current_map)
        hypothetical[station] = alias_id
    elif mode == "unassign":
        if old_alias_id is None:
            raise ValueError("Station is not mapped.")
        old_key = alias_endpoint_key(old_alias_id)
        new_key = station_endpoint_key(station)
        hypothetical = dict(current_map)
        hypothetical.pop(station, None)
    else:
        raise ValueError(f"Unknown mapping mode '{mode}'.")

    if old_key == new_key:
        return []

    hypothetical_keys = _hypothetical_route_keys(conn, hypothetical)
    groups: dict[tuple[str, str], dict[str, object]] = {}
    for route in _struck_routes_at_endpoint(conn, old_key):
        old_pair = (route["endpoint_a_key"], route["endpoint_b_key"])
        if old_pair in hypothetical_keys:
            continue
        counterpart = (
            route["endpoint_b_key"]
            if route["endpoint_a_key"] == old_key
            else route["endpoint_a_key"]
        )
        new_pair = canonical_endpoint_pair(new_key, counterpart)
        if new_pair not in hypothetical_keys:
            continue
        group = groups.setdefault(
            new_pair,
            {
                "new_pair": new_pair,
                "new_label": route_pair_label(conn, *new_pair),
                "old_routes": [],
            },
        )
        group["old_routes"].append(
            {
                "old_pair": old_pair,
                "old_label": route_pair_label(conn, *old_pair),
                "reason": route["reason"],
            }
        )

    return sorted(groups.values(), key=lambda group: group["new_label"].casefold())


def migrate_strike_decisions(
    conn: sqlite3.Connection, plan: list[dict[str, object]]
) -> None:
    """Transfer struck decisions to resulting routes, combining unique reasons."""
    for group in plan:
        new_pair = tuple(group["new_pair"])
        route = conn.execute(
            "SELECT id FROM routes WHERE endpoint_a_key = ? AND endpoint_b_key = ?",
            new_pair,
        ).fetchone()
        if route is None:
            continue

        reasons: list[str] = []
        for old in group["old_routes"]:
            reason = old["reason"]
            if reason:
                reasons.append(reason.strip())
        existing = conn.execute(
            "SELECT struck, reason FROM route_decisions WHERE route_id = ?",
            (route["id"],),
        ).fetchone()
        if existing is not None and existing["struck"] and existing["reason"]:
            reasons.append(existing["reason"].strip())

        unique_reasons: list[str] = []
        for reason in reasons:
            if reason and reason not in unique_reasons:
                unique_reasons.append(reason)
        combined_reason = "; ".join(unique_reasons) if unique_reasons else None
        conn.execute(
            """
            INSERT INTO route_decisions (route_id, struck, reason)
            VALUES (?, 1, ?)
            ON CONFLICT(route_id) DO UPDATE
            SET struck = 1, reason = excluded.reason, decided_at = CURRENT_TIMESTAMP
            """,
            (route["id"], combined_reason),
        )


def ensure_aliases(db_path=None) -> sqlite3.Connection:
    conn = connect(db_path)
    init_db(conn)
    return conn
