"""Route aggregation, endpoint filters, and strike decisions."""

from __future__ import annotations

import sqlite3

from app.db import connect, init_db


def canonical_pair(alias_one: int, alias_two: int) -> tuple[int, int]:
    """Routes are unordered alias pairs; smaller alias ID is canonical first."""
    return tuple(sorted((alias_one, alias_two)))


def rebuild_routes(conn: sqlite3.Connection) -> None:
    """Recompute all-time route frequency from mapped rides.

    Existing route IDs are preserved where possible so strike decisions survive
    alias edits; obsolete pairs are removed.
    """
    rows = conn.execute(
        """
        SELECT sa.alias_id AS start_alias_id,
               ea.alias_id AS end_alias_id,
               im.imported_at AS imported_at
        FROM rides r
        JOIN alias_stations sa ON sa.station_raw = r.start_station_raw
        JOIN alias_stations ea ON ea.station_raw = r.end_station_raw
        JOIN imports im ON im.id = r.import_id
        WHERE r.start_station_raw IS NOT NULL AND r.end_station_raw IS NOT NULL
        """
    ).fetchall()

    aggregated: dict[tuple[int, int], dict[str, object]] = {}
    for row in rows:
        pair = canonical_pair(row["start_alias_id"], row["end_alias_id"])
        entry = aggregated.setdefault(pair, {"ride_count": 0, "first_seen": None, "last_seen": None})
        entry["ride_count"] += 1
        imported_at = row["imported_at"]
        if entry["first_seen"] is None or imported_at < entry["first_seen"]:
            entry["first_seen"] = imported_at
        if entry["last_seen"] is None or imported_at > entry["last_seen"]:
            entry["last_seen"] = imported_at

    existing = {
        (row["alias_a_id"], row["alias_b_id"]): row["id"]
        for row in conn.execute("SELECT id, alias_a_id, alias_b_id FROM routes").fetchall()
    }

    for pair, data in aggregated.items():
        if pair in existing:
            conn.execute(
                """
                UPDATE routes
                SET ride_count = ?, first_seen = ?, last_seen = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (data["ride_count"], data["first_seen"], data["last_seen"], existing[pair]),
            )
        else:
            conn.execute(
                """
                INSERT INTO routes (alias_a_id, alias_b_id, ride_count, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?)
                """,
                (pair[0], pair[1], data["ride_count"], data["first_seen"], data["last_seen"]),
            )

    for pair in existing:
        if pair not in aggregated:
            conn.execute(
                "DELETE FROM routes WHERE alias_a_id = ? AND alias_b_id = ?", pair
            )


def endpoint_counts(conn: sqlite3.Connection, alias_id: int) -> dict[tuple[int, int], dict[str, int]]:
    """Per-route direction counts for a selected alias.

    ``start_count`` counts rides on the route that start at the alias and
    ``end_count`` counts rides that end there. Self routes count each ride at
    both endpoints, so their start and end counts equal the combined total.
    """
    rows = conn.execute(
        """
        SELECT MIN(sa.alias_id, ea.alias_id) AS alias_a_id,
               MAX(sa.alias_id, ea.alias_id) AS alias_b_id,
               SUM(CASE WHEN sa.alias_id = ? THEN 1 ELSE 0 END) AS start_count,
               SUM(CASE WHEN ea.alias_id = ? THEN 1 ELSE 0 END) AS end_count
        FROM rides r
        JOIN alias_stations sa ON sa.station_raw = r.start_station_raw
        JOIN alias_stations ea ON ea.station_raw = r.end_station_raw
        WHERE sa.alias_id = ? OR ea.alias_id = ?
        GROUP BY MIN(sa.alias_id, ea.alias_id), MAX(sa.alias_id, ea.alias_id)
        """,
        (alias_id, alias_id, alias_id, alias_id),
    ).fetchall()
    return {
        (row["alias_a_id"], row["alias_b_id"]): {
            "start_count": row["start_count"],
            "end_count": row["end_count"],
        }
        for row in rows
    }


def get_routes(
    conn: sqlite3.Connection,
    endpoint_alias_id: int | None = None,
    endpoint: str | None = None,
) -> list[sqlite3.Row | dict[str, object]]:
    """Routes sorted by all-time frequency, with optional endpoint filter.

    ``endpoint`` accepts ``start``, ``end``, or ``both``. ``both`` returns routes
    touching the alias at either start or end. Filtered rows include
    ``start_count`` and ``end_count`` alongside the combined ``ride_count``.
    """
    rows = conn.execute(
        """
        SELECT rt.id, rt.alias_a_id, rt.alias_b_id, rt.ride_count,
               rt.first_seen, rt.last_seen,
               aa.name AS alias_a_name, ab.name AS alias_b_name,
               COALESCE(d.struck, 0) AS struck, d.reason
        FROM routes rt
        JOIN station_aliases aa ON aa.id = rt.alias_a_id
        JOIN station_aliases ab ON ab.id = rt.alias_b_id
        LEFT JOIN route_decisions d ON d.route_id = rt.id
        ORDER BY rt.ride_count DESC, aa.name ASC, ab.name ASC
        """
    ).fetchall()

    if endpoint_alias_id is not None and endpoint is not None:
        if endpoint not in {"start", "end", "both"}:
            raise ValueError("endpoint must be 'start', 'end', or 'both'")
        counts = endpoint_counts(conn, endpoint_alias_id)
        if endpoint == "start":
            allowed = {pair for pair, data in counts.items() if data["start_count"] > 0}
        elif endpoint == "end":
            allowed = {pair for pair, data in counts.items() if data["end_count"] > 0}
        else:
            allowed = {
                pair
                for pair, data in counts.items()
                if data["start_count"] > 0 or data["end_count"] > 0
            }
        filtered = []
        for row in rows:
            pair = (row["alias_a_id"], row["alias_b_id"])
            if pair in allowed:
                enriched = dict(row)
                enriched["start_count"] = counts[pair]["start_count"]
                enriched["end_count"] = counts[pair]["end_count"]
                filtered.append(enriched)
        rows = filtered
    return rows


def get_active_routes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Future-needs/cost view: exclude struck routes."""
    return [row for row in get_routes(conn) if not row["struck"]]


def set_strike(conn: sqlite3.Connection, route_id: int, reason: str | None = None) -> None:
    route = conn.execute("SELECT id FROM routes WHERE id = ?", (route_id,)).fetchone()
    if route is None:
        raise ValueError(f"Route {route_id} does not exist.")
    conn.execute(
        """
        INSERT INTO route_decisions (route_id, struck, reason)
        VALUES (?, 1, ?)
        ON CONFLICT(route_id) DO UPDATE
        SET struck = 1, reason = excluded.reason, decided_at = CURRENT_TIMESTAMP
        """,
        (route_id, reason),
    )


def undo_strike(conn: sqlite3.Connection, route_id: int) -> None:
    conn.execute(
        """
        UPDATE route_decisions
        SET struck = 0, reason = NULL, decided_at = CURRENT_TIMESTAMP
        WHERE route_id = ?
        """,
        (route_id,),
    )


def ensure_routes(db_path=None) -> sqlite3.Connection:
    conn = connect(db_path)
    init_db(conn)
    rebuild_routes(conn)
    conn.commit()
    return conn
