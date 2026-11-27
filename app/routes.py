"""Route aggregation, endpoint filters, and strike decisions."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from app.db import connect, init_db

TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(AM|PM)", re.IGNORECASE)


def canonical_pair(alias_one: int, alias_two: int) -> tuple[int, int]:
    """Routes are unordered alias pairs; smaller alias ID is canonical first."""
    return tuple(sorted((alias_one, alias_two)))


def parse_ride_start_datetime(date_raw: str | None, start_time_raw: str | None) -> datetime | None:
    """Parse a ride date and start time into a naive local datetime.

    Divvy dates look like ``May 13, 2024`` and times like ``Started at
    10:09 AM``. No UTC conversion or daylight-saving shift is applied; values
    remain Chicago/Central local as shown in the source HTML.
    """
    if not date_raw or not start_time_raw:
        return None
    date_text = " ".join(date_raw.split())
    ride_date = None
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            ride_date = datetime.strptime(date_text, fmt)
            break
        except ValueError:
            continue
    if ride_date is None:
        return None

    match = TIME_RE.search(start_time_raw)
    if match is None:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    meridiem = match.group(3).upper()
    if hour < 1 or hour > 12 or minute > 59:
        return None
    if meridiem == "PM" and hour != 12:
        hour += 12
    elif meridiem == "AM" and hour == 12:
        hour = 0
    return ride_date.replace(hour=hour, minute=minute)


def rebuild_routes(conn: sqlite3.Connection) -> None:
    """Recompute all-time route frequency and ride-derived metadata.

    Existing route IDs are preserved where possible so strike decisions survive
    alias edits; obsolete pairs are removed. ``first_seen`` and ``last_seen``
    come from actual ride start times, not import timestamps.
    """
    rows = conn.execute(
        """
        SELECT sa.alias_id AS start_alias_id,
               ea.alias_id AS end_alias_id,
               r.date_raw AS date_raw,
               r.start_time_raw AS start_time_raw
        FROM rides r
        JOIN alias_stations sa ON sa.station_raw = r.start_station_raw
        JOIN alias_stations ea ON ea.station_raw = r.end_station_raw
        WHERE r.start_station_raw IS NOT NULL AND r.end_station_raw IS NOT NULL
        """
    ).fetchall()

    aggregated: dict[tuple[int, int], dict[str, object]] = {}
    for row in rows:
        pair = canonical_pair(row["start_alias_id"], row["end_alias_id"])
        entry = aggregated.setdefault(pair, {"ride_count": 0, "first_seen": None, "last_seen": None})
        entry["ride_count"] += 1
        seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
        if seen_at is None:
            continue
        seen_text = seen_at.strftime("%Y-%m-%d %H:%M")
        if entry["first_seen"] is None or seen_text < entry["first_seen"]:
            entry["first_seen"] = seen_text
        if entry["last_seen"] is None or seen_text > entry["last_seen"]:
            entry["last_seen"] = seen_text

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
