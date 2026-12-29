"""Route aggregation, endpoint filters, strike decisions, and endpoint options."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime

from app.db import connect, get_setting, init_db, set_setting

TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(AM|PM)", re.IGNORECASE)

PIVOT_SETTING_KEY = "routes_pivot_date"
DEFAULT_PIVOT_DATE = datetime(2024, 1, 1)

# Signature of the inputs ``rebuild_routes`` depends on. Stored in app_settings
# after each rebuild so read paths can skip the O(rides) rescan when nothing
# changed (see ``rebuild_routes_if_needed``).
ROUTES_FINGERPRINT_KEY = "routes_fingerprint"

MAX_EXAMPLE_STATIONS = 3


def get_pivot_date(conn: sqlite3.Connection) -> datetime:
    """Configurable before/after trend pivot; neutral default when unset."""
    value = get_setting(conn, PIVOT_SETTING_KEY, None)
    if value:
        try:
            return datetime.strptime(value.strip(), "%Y-%m-%d")
        except ValueError:
            pass
    return DEFAULT_PIVOT_DATE


def get_pivot_label(conn: sqlite3.Connection) -> str:
    """Human-readable pivot label such as ``January 1, 2024``."""
    pivot = get_pivot_date(conn)
    return f"{pivot.strftime('%B')} {pivot.day}, {pivot.year}"


def set_pivot_date(conn: sqlite3.Connection, value: str) -> datetime:
    """Validate an ISO calendar date and persist it as the trend pivot."""
    pivot = datetime.strptime((value or "").strip(), "%Y-%m-%d")
    set_setting(conn, PIVOT_SETTING_KEY, pivot.strftime("%Y-%m-%d"))
    return pivot


def canonical_pair(alias_one: int, alias_two: int) -> tuple[int, int]:
    """Alias-only canonical pair retained for alias route comparisons."""
    return tuple(sorted((alias_one, alias_two)))


def normalize_station_raw(station_raw: str) -> str:
    return " ".join(station_raw.split())


def alias_endpoint_key(alias_id: int) -> str:
    return f"alias:{alias_id}"


def station_endpoint_key(station_raw: str) -> str:
    return f"station:{normalize_station_raw(station_raw)}"


def parse_endpoint_key(endpoint_key: str) -> tuple[str, int | str]:
    prefix, _, value = endpoint_key.partition(":")
    if prefix == "alias":
        try:
            alias_id = int(value)
        except ValueError as exc:
            raise ValueError(f"Invalid alias endpoint key '{endpoint_key}'.") from exc
        if alias_id < 1:
            raise ValueError(f"Invalid alias endpoint key '{endpoint_key}'.")
        return ("alias", alias_id)
    if prefix == "station":
        station = normalize_station_raw(value)
        if not station:
            raise ValueError("Station endpoint key cannot be empty.")
        return ("station", station)
    raise ValueError("Endpoint key must start with 'alias:' or 'station:'.")


def endpoint_sort_key(endpoint_key: str) -> tuple[int, int | str]:
    kind, value = parse_endpoint_key(endpoint_key)
    if kind == "alias":
        return (0, value)
    return (1, value.casefold())


def canonical_endpoint_pair(
    endpoint_a_key: str, endpoint_b_key: str
) -> tuple[str, str]:
    """Routes are unordered endpoint pairs; alias endpoints sort numerically first."""
    keys = [endpoint_a_key, endpoint_b_key]
    keys.sort(key=endpoint_sort_key)
    return (keys[0], keys[1])


def parse_ride_start_datetime(date_raw: str | None, start_time_raw: str | None) -> datetime | None:
    """Parse a ride date and start time into a naive local datetime.

    Divvy dates look like ``March 3, 2024`` and times like ``Started at
    5:15 PM``. No UTC conversion or daylight-saving shift is applied; values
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


def frequency_tier(rate: float, active_rates: list[float]) -> str:
    """Rank a normalized frequency among distinct active frequency levels.

    Routes sharing a frequency level share the same tier. Tertiles are taken
    over distinct levels rather than raw route positions so heavily tied sparse
    data still produces grey, light-green, and deep-green tiers.
    """
    levels = sorted(set(active_rates))
    if len(levels) < 3:
        return "light-green"
    position = levels.index(rate)
    if position < len(levels) / 3:
        return "grey"
    if position < 2 * len(levels) / 3:
        return "light-green"
    return "deep-green"


def trend_color_class(trend: str, tier: str) -> str:
    """Map a trend and frequency tier to a CSS color class."""
    if trend == "more before":
        return {
            "grey": "before-low",
            "light-green": "before-mid",
            "deep-green": "before-high",
        }[tier]
    if trend == "more after":
        return {
            "grey": "after-low",
            "light-green": "after-mid",
            "deep-green": "after-high",
        }[tier]
    return "even-low" if tier == "grey" else "even-high"


def route_period_stats(conn: sqlite3.Connection) -> dict[str, object]:
    """Before/after pivot counts, normalized rates, trends, and tiers.

    Period lengths come from the archive span: earliest endpoint ride to the
    pivot, and pivot to the latest endpoint ride. Counts include only rides
    whose start timestamp parses, matching first/last-seen metadata.
    """
    pivot = get_pivot_date(conn)
    alias_map = _alias_station_map(conn)
    rows = conn.execute(
        """
        SELECT date_raw, start_time_raw, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    counts: dict[tuple[str, str], list[int]] = {}
    timestamps: list[datetime] = []
    period_seen: dict[tuple[str, str], dict[str, str | None]] = {}
    for row in rows:
        seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
        if seen_at is None:
            continue
        pair = canonical_endpoint_pair(
            _endpoint_key_for_station(row["start_station_raw"], alias_map),
            _endpoint_key_for_station(row["end_station_raw"], alias_map),
        )
        entry = counts.setdefault(pair, [0, 0])
        before_period = seen_at < pivot
        entry[0 if before_period else 1] += 1
        timestamps.append(seen_at)

        seen_text = seen_at.strftime("%Y-%m-%d %H:%M")
        seen_entry = period_seen.setdefault(
            pair,
            {
                "before_first_seen": None,
                "before_last_seen": None,
                "after_first_seen": None,
                "after_last_seen": None,
            },
        )
        prefix = "before" if before_period else "after"
        first_key = f"{prefix}_first_seen"
        last_key = f"{prefix}_last_seen"
        if seen_entry[first_key] is None or seen_text < seen_entry[first_key]:
            seen_entry[first_key] = seen_text
        if seen_entry[last_key] is None or seen_text > seen_entry[last_key]:
            seen_entry[last_key] = seen_text

    if not timestamps:
        return {
            "pivot_date": pivot,
            "before_days": 0,
            "after_days": 0,
            "routes": {},
        }

    earliest = min(timestamps)
    latest = max(timestamps)
    before_days = max((pivot - earliest).days, 0)
    after_days = max((latest - pivot).days, 0)

    before_active: dict[tuple[str, str], float] = {}
    after_active: dict[tuple[str, str], float] = {}
    for pair, (before_count, after_count) in counts.items():
        if before_days:
            before_active[pair] = before_count / before_days * 365
        if after_days:
            after_active[pair] = after_count / after_days * 365

    route_stats: dict[tuple[str, str], dict[str, object]] = {}
    even_active: dict[tuple[str, str], float] = {}
    for pair, (before_count, after_count) in counts.items():
        before_rate = before_count / before_days * 365 if before_days else 0.0
        after_rate = after_count / after_days * 365 if after_days else 0.0
        if before_rate > after_rate:
            trend = "more before"
            tier = frequency_tier(before_rate, list(before_active.values()))
        elif after_rate > before_rate:
            trend = "more after"
            tier = frequency_tier(after_rate, list(after_active.values()))
        else:
            trend = "about even"
            tier = "grey"
            even_active[pair] = before_rate
        route_stats[pair] = {
            "rides_before_pivot": before_count,
            "rides_after_pivot": after_count,
            "before_first_seen": period_seen[pair]["before_first_seen"],
            "before_last_seen": period_seen[pair]["before_last_seen"],
            "after_first_seen": period_seen[pair]["after_first_seen"],
            "after_last_seen": period_seen[pair]["after_last_seen"],
            "before_rate_per_year": round(before_rate, 2),
            "after_rate_per_year": round(after_rate, 2),
            "trend": trend,
            "trend_tier": tier,
            "trend_class": trend_color_class(trend, tier),
        }

    even_levels = sorted(set(even_active.values()))
    for pair in even_active:
        if len(even_active) <= 1:
            tier = "grey"
        elif len(even_levels) >= 3:
            tier = frequency_tier(even_active[pair], list(even_active.values()))
        else:
            position = even_levels.index(even_active[pair])
            tier = "grey" if position < len(even_levels) / 2 else "light-green"
        route_stats[pair]["trend_tier"] = tier
        route_stats[pair]["trend_class"] = trend_color_class("about even", tier)

    return {
        "pivot_date": pivot,
        "before_days": before_days,
        "after_days": after_days,
        "routes": route_stats,
    }


def enrich_route_period_stats(
    rows: list[sqlite3.Row | dict[str, object]],
    period_stats: dict[str, object],
) -> list[dict[str, object]]:
    """Attach period stats to route rows before pagination."""
    route_stats = period_stats["routes"]
    enriched: list[dict[str, object]] = []
    for row in rows:
        item = dict(row)
        pair = (item["endpoint_a_key"], item["endpoint_b_key"])
        data = route_stats.get(pair)
        if data is None:
            item.update(
                {
                    "rides_before_pivot": 0,
                    "rides_after_pivot": 0,
                    "before_first_seen": None,
                    "before_last_seen": None,
                    "after_first_seen": None,
                    "after_last_seen": None,
                    "before_rate_per_year": 0.0,
                    "after_rate_per_year": 0.0,
                    "trend": "about even",
                    "trend_tier": "grey",
                    "trend_class": "even-low",
                }
            )
        else:
            item.update(data)
        enriched.append(item)
    return enriched


def trim_routes_for_period(
    rows: list[dict[str, object]], period: str
) -> list[dict[str, object]]:
    """Trim route rows to only the selected before/after period.

    The ``ride_count``, ``first_seen``, and ``last_seen`` fields are replaced
    with period-specific values; routes with no rides in the period are dropped.
    The trend comparison fields remain full before/after counts.
    """
    if period in (None, "all"):
        return rows
    if period not in {"before", "after"}:
        raise ValueError("period must be 'all', 'before', or 'after'")

    trimmed: list[dict[str, object]] = []
    for row in rows:
        count = row[f"rides_{period}_pivot"]
        if count <= 0:
            continue
        item = dict(row)
        item["ride_count"] = count
        item["first_seen"] = row[f"{period}_first_seen"]
        item["last_seen"] = row[f"{period}_last_seen"]
        trimmed.append(item)

    trimmed.sort(
        key=lambda route: (
            -route["ride_count"],
            route["endpoint_a_name"].casefold(),
            route["endpoint_b_name"].casefold(),
        )
    )
    return trimmed


def _alias_station_map(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT station_raw, alias_id FROM alias_stations").fetchall()
    return {row["station_raw"]: row["alias_id"] for row in rows}


def _endpoint_key_for_station(station_raw: str, alias_map: dict[str, int]) -> str:
    station = normalize_station_raw(station_raw)
    alias_id = alias_map.get(station)
    if alias_id is None:
        return station_endpoint_key(station)
    return alias_endpoint_key(alias_id)


def _endpoint_columns(endpoint_key: str) -> dict[str, object]:
    kind, value = parse_endpoint_key(endpoint_key)
    if kind == "alias":
        return {"kind": "alias", "alias_id": value, "station_raw": None}
    return {"kind": "station", "alias_id": None, "station_raw": value}


def _route_example_stations(
    conn: sqlite3.Connection, alias_map: dict[str, int]
) -> dict[tuple[str, str], dict[str, list[str]]]:
    """Representative raw station names observed at each route endpoint.

    Raw station counts are collected for each endpoint key across both directions
    of the canonical unordered route. Lists are ordered by frequency descending
    then raw station name ascending, and capped for display.
    """
    rows = conn.execute(
        """
        SELECT start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    counts: dict[tuple[str, str], dict[str, dict[str, int]]] = {}
    for row in rows:
        start_raw = normalize_station_raw(row["start_station_raw"])
        end_raw = normalize_station_raw(row["end_station_raw"])
        start_key = _endpoint_key_for_station(start_raw, alias_map)
        end_key = _endpoint_key_for_station(end_raw, alias_map)
        pair = canonical_endpoint_pair(start_key, end_key)
        by_endpoint = counts.setdefault(pair, {})
        for key, raw in ((start_key, start_raw), (end_key, end_raw)):
            station_counts = by_endpoint.setdefault(key, {})
            station_counts[raw] = station_counts.get(raw, 0) + 1

    examples: dict[tuple[str, str], dict[str, list[str]]] = {}
    for pair, by_endpoint in counts.items():
        endpoint_lists: dict[str, list[str]] = {}
        for key, station_counts in by_endpoint.items():
            ordered = sorted(
                station_counts.items(),
                key=lambda item: (-item[1], item[0].casefold(), item[0]),
            )
            endpoint_lists[key] = [
                station for station, _count in ordered[:MAX_EXAMPLE_STATIONS]
            ]
        examples[pair] = endpoint_lists
    return examples


def rebuild_routes(conn: sqlite3.Connection) -> None:
    """Recompute all-time route frequency from alias or unmapped endpoints.

    Existing route IDs are preserved where the endpoint pair is unchanged so
    strike decisions survive alias edits. ``first_seen`` and ``last_seen`` come
    from actual ride start times, not import timestamps.
    """
    alias_map = _alias_station_map(conn)
    rows = conn.execute(
        """
        SELECT date_raw, start_time_raw, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    aggregated: dict[tuple[str, str], dict[str, object]] = {}
    for row in rows:
        start_key = _endpoint_key_for_station(row["start_station_raw"], alias_map)
        end_key = _endpoint_key_for_station(row["end_station_raw"], alias_map)
        pair = canonical_endpoint_pair(start_key, end_key)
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
        (row["endpoint_a_key"], row["endpoint_b_key"]): row["id"]
        for row in conn.execute(
            "SELECT id, endpoint_a_key, endpoint_b_key FROM routes"
        ).fetchall()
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
            endpoint_a = _endpoint_columns(pair[0])
            endpoint_b = _endpoint_columns(pair[1])
            conn.execute(
                """
                INSERT INTO routes (
                    endpoint_a_key, endpoint_a_kind, endpoint_a_alias_id,
                    endpoint_a_station_raw, endpoint_b_key, endpoint_b_kind,
                    endpoint_b_alias_id, endpoint_b_station_raw,
                    ride_count, first_seen, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pair[0],
                    endpoint_a["kind"],
                    endpoint_a["alias_id"],
                    endpoint_a["station_raw"],
                    pair[1],
                    endpoint_b["kind"],
                    endpoint_b["alias_id"],
                    endpoint_b["station_raw"],
                    data["ride_count"],
                    data["first_seen"],
                    data["last_seen"],
                ),
            )

    for pair in existing:
        if pair not in aggregated:
            conn.execute(
                "DELETE FROM routes WHERE endpoint_a_key = ? AND endpoint_b_key = ?",
                pair,
            )

    # Record the input signature so read paths can skip this rebuild when the
    # rides/aliases that feed it have not changed. Written in the same
    # transaction as the route rows so the signature can never drift from the
    # routes table.
    set_setting(conn, ROUTES_FINGERPRINT_KEY, _routes_fingerprint(conn))


def _routes_fingerprint(conn: sqlite3.Connection) -> str:
    """Cheap signature of everything ``rebuild_routes`` depends on.

    The routes table is a pure function of (1) the route-relevant ride columns
    and (2) the station->alias mapping, so a matching signature proves the
    stored routes are already current and the full rebuild can be skipped.

    The ride portion aggregates ``COUNT``/``MAX(id)``/``SUM(id)`` plus a total
    length checksum over rows with both endpoints set. Rides are insert-only on
    these columns in this app (the sole ride UPDATE, price backfill, touches
    other columns), so inserts and deletes always move the aggregate and the
    checksum guards against hypothetical in-place edits. The alias portion
    hashes the full station->alias mapping, catching assigns, reassigns, and
    unassigns alike.
    """
    agg = conn.execute(
        """
        SELECT COUNT(*) AS n,
               COALESCE(MAX(id), 0) AS max_id,
               COALESCE(SUM(id), 0) AS sum_id,
               COALESCE(
                   SUM(
                       LENGTH(start_station_raw) + LENGTH(end_station_raw)
                       + LENGTH(date_raw) + LENGTH(COALESCE(start_time_raw, ''))
                   ),
                   0
               ) AS len_sum
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchone()
    alias_rows = conn.execute(
        "SELECT station_raw, alias_id FROM alias_stations ORDER BY station_raw"
    ).fetchall()
    alias_payload = ";".join(
        f"{row['station_raw']}={row['alias_id']}" for row in alias_rows
    )
    alias_hash = hashlib.sha256(alias_payload.encode("utf-8")).hexdigest()
    return f"{agg['n']}|{agg['max_id']}|{agg['sum_id']}|{agg['len_sum']}|{alias_hash}"


def routes_are_current(conn: sqlite3.Connection) -> bool:
    """True when the stored routes table matches the current ride/alias state."""
    stored = get_setting(conn, ROUTES_FINGERPRINT_KEY, None)
    if stored is None:
        return False
    return stored == _routes_fingerprint(conn)


def rebuild_routes_if_needed(conn: sqlite3.Connection) -> bool:
    """Rebuild routes only when the input signature changed.

    Returns ``True`` if a rebuild ran and ``False`` if the stored routes were
    already current. Read paths use this to avoid an O(rides) rescan on every
    request; mutation paths keep calling ``rebuild_routes`` directly, which
    refreshes the stored signature.
    """
    if routes_are_current(conn):
        return False
    rebuild_routes(conn)
    return True


def endpoint_counts(
    conn: sqlite3.Connection,
    endpoint_key: str,
    period: str | None = None,
) -> dict[tuple[str, str], dict[str, int]]:
    """Per-route direction counts for a selected alias or unmapped station.

    ``start_count`` counts rides starting at the endpoint and ``end_count``
    counts rides ending there. Self routes count each ride at both endpoints.
    ``period`` limits counts to rides before or on/after the pivot.
    """
    kind, value = parse_endpoint_key(endpoint_key)
    selected_key = alias_endpoint_key(value) if kind == "alias" else station_endpoint_key(value)
    alias_map = _alias_station_map(conn)
    rows = conn.execute(
        """
        SELECT date_raw, start_time_raw, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    counts: dict[tuple[str, str], dict[str, int]] = {}
    pivot = get_pivot_date(conn) if period in {"before", "after"} else None
    for row in rows:
        if period in {"before", "after"}:
            seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
            if seen_at is None:
                continue
            if period == "before" and seen_at >= pivot:
                continue
            if period == "after" and seen_at < pivot:
                continue
        start_key = _endpoint_key_for_station(row["start_station_raw"], alias_map)
        end_key = _endpoint_key_for_station(row["end_station_raw"], alias_map)
        pair = canonical_endpoint_pair(start_key, end_key)
        entry = counts.setdefault(pair, {"start_count": 0, "end_count": 0})
        if start_key == selected_key:
            entry["start_count"] += 1
        if end_key == selected_key:
            entry["end_count"] += 1
    return counts


def get_station_routes(
    conn: sqlite3.Connection,
    endpoint_key: str | None = None,
    endpoint: str | None = None,
    period: str | None = None,
) -> list[dict[str, object]]:
    """Raw-station route aggregation independent of alias assignments.

    Routes are unordered raw-station pairs; frequency combines both directions.
    Strike decisions remain alias-based: each raw pair maps back to the alias pair
    rebuilt by ``rebuild_routes`` and inherits struck/reason from that route.
    """
    if period not in {None, "all", "before", "after"}:
        raise ValueError("period must be 'all', 'before', or 'after'")

    pivot = get_pivot_date(conn)
    alias_map = _alias_station_map(conn)
    rows = conn.execute(
        """
        SELECT id, date_raw, start_time_raw, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    aggregated: dict[tuple[str, str], dict[str, object]] = {}
    for row in rows:
        start_raw = normalize_station_raw(row["start_station_raw"])
        end_raw = normalize_station_raw(row["end_station_raw"])
        pair = canonical_endpoint_pair(
            station_endpoint_key(start_raw), station_endpoint_key(end_raw)
        )
        entry = aggregated.setdefault(
            pair,
            {
                "ride_count": 0,
                "first_seen": None,
                "last_seen": None,
                "rides_before_pivot": 0,
                "rides_after_pivot": 0,
                "before_first_seen": None,
                "before_last_seen": None,
                "after_first_seen": None,
                "after_last_seen": None,
            },
        )
        entry["ride_count"] += 1
        seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
        if seen_at is None:
            continue
        seen_text = seen_at.strftime("%Y-%m-%d %H:%M")
        if entry["first_seen"] is None or seen_text < entry["first_seen"]:
            entry["first_seen"] = seen_text
        if entry["last_seen"] is None or seen_text > entry["last_seen"]:
            entry["last_seen"] = seen_text
        prefix = "before" if seen_at < pivot else "after"
        entry[f"rides_{prefix}_pivot"] += 1
        first_key = f"{prefix}_first_seen"
        last_key = f"{prefix}_last_seen"
        if entry[first_key] is None or seen_text < entry[first_key]:
            entry[first_key] = seen_text
        if entry[last_key] is None or seen_text > entry[last_key]:
            entry[last_key] = seen_text

    if period in {"before", "after"}:
        aggregated = {
            pair: entry
            for pair, entry in aggregated.items()
            if entry[f"rides_{period}_pivot"] > 0
        }

    counts: dict[tuple[str, str], dict[str, int]] | None = None
    allowed: set[tuple[str, str]] | None = None
    if endpoint_key is not None and endpoint is not None:
        if endpoint not in {"start", "end", "both"}:
            raise ValueError("endpoint must be 'start', 'end', or 'both'")
        kind, value = parse_endpoint_key(endpoint_key)
        if kind != "station":
            raise ValueError(
                "Station route endpoint filters require a station endpoint key."
            )
        selected_raw = normalize_station_raw(value)
        counts = {}
        for row in rows:
            if period in {"before", "after"}:
                seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
                if seen_at is None:
                    continue
                if period == "before" and seen_at >= pivot:
                    continue
                if period == "after" and seen_at < pivot:
                    continue
            start_raw = normalize_station_raw(row["start_station_raw"])
            end_raw = normalize_station_raw(row["end_station_raw"])
            pair = canonical_endpoint_pair(
                station_endpoint_key(start_raw), station_endpoint_key(end_raw)
            )
            entry = counts.setdefault(pair, {"start_count": 0, "end_count": 0})
            if start_raw == selected_raw:
                entry["start_count"] += 1
            if end_raw == selected_raw:
                entry["end_count"] += 1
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

    alias_routes = {
        (row["endpoint_a_key"], row["endpoint_b_key"]): {
            "id": row["id"],
            "struck": row["struck"],
            "reason": row["reason"],
        }
        for row in conn.execute(
            """
            SELECT rt.id, rt.endpoint_a_key, rt.endpoint_b_key,
                   COALESCE(d.struck, 0) AS struck, d.reason
            FROM routes rt
            LEFT JOIN route_decisions d ON d.route_id = rt.id
            """
        ).fetchall()
    }

    routes: list[dict[str, object]] = []
    for pair, entry in aggregated.items():
        if allowed is not None and pair not in allowed:
            continue
        start_raw = parse_endpoint_key(pair[0])[1]
        end_raw = parse_endpoint_key(pair[1])[1]
        alias_start = (
            alias_endpoint_key(alias_map[start_raw])
            if start_raw in alias_map
            else station_endpoint_key(start_raw)
        )
        alias_end = (
            alias_endpoint_key(alias_map[end_raw])
            if end_raw in alias_map
            else station_endpoint_key(end_raw)
        )
        alias_pair = canonical_endpoint_pair(alias_start, alias_end)
        alias_route = alias_routes.get(alias_pair)
        item = {
            "id": alias_route["id"] if alias_route else None,
            "endpoint_a_key": pair[0],
            "endpoint_a_kind": "station",
            "endpoint_a_name": start_raw,
            "endpoint_b_key": pair[1],
            "endpoint_b_kind": "station",
            "endpoint_b_name": end_raw,
            "ride_count": entry["ride_count"],
            "first_seen": entry["first_seen"],
            "last_seen": entry["last_seen"],
            "rides_before_pivot": entry["rides_before_pivot"],
            "rides_after_pivot": entry["rides_after_pivot"],
            "before_first_seen": entry["before_first_seen"],
            "before_last_seen": entry["before_last_seen"],
            "after_first_seen": entry["after_first_seen"],
            "after_last_seen": entry["after_last_seen"],
            "struck": alias_route["struck"] if alias_route else 0,
            "reason": alias_route["reason"] if alias_route else None,
        }
        if period in {"before", "after"}:
            item["ride_count"] = entry[f"rides_{period}_pivot"]
            item["first_seen"] = entry[f"{period}_first_seen"]
            item["last_seen"] = entry[f"{period}_last_seen"]
        if counts is not None:
            item["start_count"] = counts[pair]["start_count"]
            item["end_count"] = counts[pair]["end_count"]
        routes.append(item)

    routes.sort(
        key=lambda route: (
            -route["ride_count"],
            route["endpoint_a_name"].casefold(),
            route["endpoint_b_name"].casefold(),
        )
    )
    return routes


def station_endpoint_options(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """All raw stations appearing in rides, ranked by trip count then route count."""
    alias_map = _alias_station_map(conn)
    alias_names = {
        row["id"]: row["name"]
        for row in conn.execute("SELECT id, name FROM station_aliases").fetchall()
    }
    rows = conn.execute(
        """
        SELECT id, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    trip_ids: dict[str, set[int]] = {}
    pairs: dict[str, set[tuple[str, str]]] = {}
    for row in rows:
        start_raw = normalize_station_raw(row["start_station_raw"])
        end_raw = normalize_station_raw(row["end_station_raw"])
        pair = canonical_endpoint_pair(
            station_endpoint_key(start_raw), station_endpoint_key(end_raw)
        )
        for station_raw in {start_raw, end_raw}:
            trip_ids.setdefault(station_raw, set()).add(row["id"])
            pairs.setdefault(station_raw, set()).add(pair)

    options: list[dict[str, object]] = []
    for station_raw, trip_count in trip_ids.items():
        alias_id = alias_map.get(station_raw)
        options.append(
            {
                "key": station_endpoint_key(station_raw),
                "label": station_raw,
                "kind": "station",
                "mapped": alias_id is not None,
                "alias": alias_names.get(alias_id) if alias_id is not None else None,
                "trip_count": len(trip_count),
                "route_count": len(pairs[station_raw]),
            }
        )
    options.sort(
        key=lambda option: (
            -option["trip_count"],
            -option["route_count"],
            option["label"].casefold(),
        )
    )
    return options


def endpoint_label(conn: sqlite3.Connection, endpoint_key: str) -> str:
    kind, value = parse_endpoint_key(endpoint_key)
    if kind == "alias":
        row = conn.execute(
            "SELECT name FROM station_aliases WHERE id = ?", (value,)
        ).fetchone()
        return row["name"] if row is not None else f"Alias {value}"
    return value


def route_pair_label(conn: sqlite3.Connection, endpoint_a_key: str, endpoint_b_key: str) -> str:
    return f"{endpoint_label(conn, endpoint_a_key)} ↔ {endpoint_label(conn, endpoint_b_key)}"


def endpoint_options(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """Aliases and unmapped stations ranked by trip count, then route count."""
    alias_names = conn.execute(
        "SELECT id, name FROM station_aliases ORDER BY name ASC"
    ).fetchall()

    alias_trip_rows = conn.execute(
        """
        SELECT sa.alias_id AS alias_id, COUNT(DISTINCT r.id) AS trip_count
        FROM rides r
        JOIN alias_stations sa
          ON sa.station_raw = r.start_station_raw OR sa.station_raw = r.end_station_raw
        WHERE r.start_station_raw IS NOT NULL OR r.end_station_raw IS NOT NULL
        GROUP BY sa.alias_id
        """
    ).fetchall()
    alias_trip_counts = {row["alias_id"]: row["trip_count"] for row in alias_trip_rows}

    alias_route_rows = conn.execute(
        """
        SELECT alias_id, COUNT(DISTINCT route_id) AS route_count
        FROM (
            SELECT rt.id AS route_id, rt.endpoint_a_alias_id AS alias_id
            FROM routes rt
            WHERE rt.endpoint_a_alias_id IS NOT NULL
            UNION ALL
            SELECT rt.id, rt.endpoint_b_alias_id
            FROM routes rt
            WHERE rt.endpoint_b_alias_id IS NOT NULL
        )
        GROUP BY alias_id
        """
    ).fetchall()
    alias_route_counts = {row["alias_id"]: row["route_count"] for row in alias_route_rows}

    unmapped_rows = conn.execute(
        """
        SELECT station_raw, COUNT(DISTINCT ride_id) AS trip_count
        FROM (
            SELECT r.id AS ride_id, r.start_station_raw AS station_raw
            FROM rides r
            WHERE r.start_station_raw IS NOT NULL
            UNION ALL
            SELECT r.id, r.end_station_raw
            FROM rides r
            WHERE r.end_station_raw IS NOT NULL
        )
        WHERE station_raw NOT IN (SELECT station_raw FROM alias_stations)
        GROUP BY station_raw
        """
    ).fetchall()

    station_route_rows = conn.execute(
        """
        SELECT station_raw, COUNT(DISTINCT route_id) AS route_count
        FROM (
            SELECT rt.id AS route_id, rt.endpoint_a_station_raw AS station_raw
            FROM routes rt
            WHERE rt.endpoint_a_station_raw IS NOT NULL
            UNION ALL
            SELECT rt.id, rt.endpoint_b_station_raw
            FROM routes rt
            WHERE rt.endpoint_b_station_raw IS NOT NULL
        )
        GROUP BY station_raw
        """
    ).fetchall()
    station_route_counts = {row["station_raw"]: row["route_count"] for row in station_route_rows}

    options: list[dict[str, object]] = []
    for alias in alias_names:
        options.append(
            {
                "key": alias_endpoint_key(alias["id"]),
                "label": alias["name"],
                "kind": "alias",
                "trip_count": alias_trip_counts.get(alias["id"], 0),
                "route_count": alias_route_counts.get(alias["id"], 0),
            }
        )
    for station in unmapped_rows:
        options.append(
            {
                "key": station_endpoint_key(station["station_raw"]),
                "label": station["station_raw"],
                "kind": "station",
                "trip_count": station["trip_count"],
                "route_count": station_route_counts.get(station["station_raw"], 0),
            }
        )

    options.sort(
        key=lambda option: (
            -option["trip_count"],
            -option["route_count"],
            option["label"].casefold(),
        )
    )
    return options


def get_routes(
    conn: sqlite3.Connection,
    endpoint_key: str | None = None,
    endpoint: str | None = None,
    period: str | None = None,
) -> list[sqlite3.Row | dict[str, object]]:
    """Routes sorted by all-time frequency, with optional endpoint filter.

    ``endpoint`` accepts ``start``, ``end``, or ``both``. ``both`` returns routes
    touching the endpoint at either start or end. Filtered rows include
    ``start_count`` and ``end_count`` alongside the combined ``ride_count``.
    ``period`` trims endpoint counts to the selected before/after period.
    Alias endpoints carry capped representative raw station lists in
    ``endpoint_a_example_stations`` and ``endpoint_b_example_stations``;
    unmapped endpoints carry their raw station name in the matching list.
    """
    rows = conn.execute(
        """
        SELECT rt.id,
               rt.endpoint_a_key, rt.endpoint_a_kind, rt.endpoint_a_alias_id,
               rt.endpoint_a_station_raw,
               rt.endpoint_b_key, rt.endpoint_b_kind, rt.endpoint_b_alias_id,
               rt.endpoint_b_station_raw,
               rt.ride_count, rt.first_seen, rt.last_seen,
               COALESCE(aa.name, rt.endpoint_a_station_raw) AS endpoint_a_name,
               COALESCE(ab.name, rt.endpoint_b_station_raw) AS endpoint_b_name,
               COALESCE(d.struck, 0) AS struck, d.reason
        FROM routes rt
        LEFT JOIN station_aliases aa ON aa.id = rt.endpoint_a_alias_id
        LEFT JOIN station_aliases ab ON ab.id = rt.endpoint_b_alias_id
        LEFT JOIN route_decisions d ON d.route_id = rt.id
        ORDER BY rt.ride_count DESC, endpoint_a_name ASC, endpoint_b_name ASC
        """
    ).fetchall()

    if period not in {None, "all", "before", "after"}:
        raise ValueError("period must be 'all', 'before', or 'after'")

    examples = _route_example_stations(conn, _alias_station_map(conn))
    enriched_rows: list[dict[str, object]] = []
    for row in rows:
        item = dict(row)
        pair = (item["endpoint_a_key"], item["endpoint_b_key"])
        pair_examples = examples.get(pair, {})
        item["endpoint_a_example_stations"] = pair_examples.get(
            item["endpoint_a_key"], []
        )
        item["endpoint_b_example_stations"] = pair_examples.get(
            item["endpoint_b_key"], []
        )
        enriched_rows.append(item)
    rows = enriched_rows

    if endpoint_key is not None and endpoint is not None:
        if endpoint not in {"start", "end", "both"}:
            raise ValueError("endpoint must be 'start', 'end', or 'both'")
        counts = endpoint_counts(
            conn,
            endpoint_key,
            period=None if period in (None, "all") else period,
        )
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
            pair = (row["endpoint_a_key"], row["endpoint_b_key"])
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
