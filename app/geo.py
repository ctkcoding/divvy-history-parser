"""Offline coordinate resolution and route-map JSON for the local Divvy app."""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from app.db import connect, init_db
from app.routes import (
    canonical_endpoint_pair,
    endpoint_options,
    get_routes,
    get_station_routes,
    normalize_station_raw,
    parse_endpoint_key,
    station_endpoint_options,
)

DIVVY_STATIONS_PATH = Path(__file__).resolve().parent / "data" / "divvy_stations.csv"

# Chicago bbox is minLon,minLat,maxLon,maxLat, matching Photon's bbox parameter.
CHICAGO_BBOX = (-87.95, 41.60, -87.50, 42.15)
CHICAGO_BBOX_TEXT = ",".join(str(value) for value in CHICAGO_BBOX)
CHICAGO_CENTER = (41.88, -87.63)
CHICAGO_CITY = "Chicago"
CHICAGO_STATE = "IL"
CHICAGO_COUNTRY = "US"

HOUSE_NUMBER_RE = re.compile(r"^(\d+[A-Za-z]?)\s+(.+)$")
POSTCODE_RE = re.compile(r"\b(\d{5})\b")
INTERSECTION_RE = re.compile(r"\s&\s")


def normalize_station(station_raw: str) -> str:
    return normalize_station_raw(station_raw)


def load_divvy_snapshot(path: str | Path | None = None) -> dict[str, dict[str, float]]:
    """Load the bundled City of Chicago Divvy station snapshot by station name.

    The snapshot is the City of Chicago Socrata dataset ``bbyy-e7gq``. Station
    names are normalized so exact matches survive incidental whitespace.
    """
    target = Path(path) if path is not None else DIVVY_STATIONS_PATH
    snapshot: dict[str, dict[str, float]] = {}
    if not target.exists():
        return snapshot
    with target.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = normalize_station(row.get("station_name") or "")
            latitude = row.get("latitude")
            longitude = row.get("longitude")
            if not name or latitude in (None, "") or longitude in (None, ""):
                continue
            try:
                snapshot[name] = {
                    "latitude": float(latitude),
                    "longitude": float(longitude),
                }
            except ValueError:
                continue
    return snapshot


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def upsert_location(
    conn: sqlite3.Connection,
    station_raw: str,
    latitude: float | None,
    longitude: float | None,
    source: str,
    confidence: str | None = None,
    geocode_error: str | None = None,
) -> None:
    """Store one coordinate row, preserving manual overrides unless explicitly replaced."""
    station = normalize_station(station_raw)
    if not station:
        raise ValueError("Station name cannot be empty.")
    if source not in {"divvy_snapshot", "photon", "manual", "unlocated"}:
        raise ValueError(f"Unknown location source '{source}'.")
    conn.execute(
        """
        INSERT INTO station_locations (
            station_raw, latitude, longitude, source, confidence,
            geocode_error, geocoded_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(station_raw) DO UPDATE
        SET latitude = excluded.latitude,
            longitude = excluded.longitude,
            source = excluded.source,
            confidence = excluded.confidence,
            geocode_error = excluded.geocode_error,
            geocoded_at = excluded.geocoded_at,
            updated_at = CURRENT_TIMESTAMP
        """,
        (station, latitude, longitude, source, confidence, geocode_error, _now_text()),
    )


def station_location(conn: sqlite3.Connection, station_raw: str) -> dict[str, object] | None:
    """Return the stored coordinate row for a raw station string."""
    station = normalize_station(station_raw)
    row = conn.execute(
        "SELECT * FROM station_locations WHERE station_raw = ?", (station,)
    ).fetchone()
    if row is None:
        return None
    return dict(row)


def sync_station_locations(
    conn: sqlite3.Connection, snapshot: dict[str, dict[str, float]] | None = None
) -> int:
    """Populate exact City snapshot matches for all raw stations in rides/aliases.

    Manual overrides are never overwritten. Unresolved strings remain absent until
    Photon geocoding or a manual override supplies coordinates.
    """
    data = snapshot if snapshot is not None else load_divvy_snapshot()
    rows = conn.execute(
        """
        SELECT station_raw FROM (
            SELECT start_station_raw AS station_raw FROM rides
            WHERE start_station_raw IS NOT NULL
            UNION
            SELECT end_station_raw AS station_raw FROM rides
            WHERE end_station_raw IS NOT NULL
            UNION
            SELECT station_raw FROM alias_stations
        )
        """
    ).fetchall()

    updated = 0
    for row in rows:
        station = normalize_station(row["station_raw"])
        coordinates = data.get(station)
        if coordinates is None:
            continue
        existing = conn.execute(
            "SELECT source FROM station_locations WHERE station_raw = ?", (station,)
        ).fetchone()
        if existing is not None and existing["source"] == "manual":
            continue
        conn.execute(
            """
            INSERT INTO station_locations (
                station_raw, latitude, longitude, source, confidence,
                geocode_error, geocoded_at, updated_at
            ) VALUES (?, ?, ?, 'divvy_snapshot', 'exact', NULL, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(station_raw) DO UPDATE
            SET latitude = excluded.latitude,
                longitude = excluded.longitude,
                source = 'divvy_snapshot',
                confidence = 'exact',
                geocode_error = NULL,
                geocoded_at = excluded.geocoded_at,
                updated_at = CURRENT_TIMESTAMP
            WHERE station_locations.source != 'manual'
            """,
            (station, coordinates["latitude"], coordinates["longitude"], _now_text()),
        )
        updated += 1
    return updated


def mark_unlocated(conn: sqlite3.Connection, station_raw: str, error: str) -> dict[str, object]:
    """Flag a raw string as unlocated; manual overrides stay untouched."""
    station = normalize_station(station_raw)
    existing = conn.execute(
        "SELECT source FROM station_locations WHERE station_raw = ?", (station,)
    ).fetchone()
    if existing is not None and existing["source"] == "manual":
        return station_location(conn, station) or {}
    upsert_location(conn, station, None, None, "unlocated", "none", error)
    return station_location(conn, station) or {}


def manual_override(
    conn: sqlite3.Connection, station_raw: str, latitude: float, longitude: float
) -> dict[str, object]:
    """Set a manual coordinate override and clear prior geocode failures."""
    if latitude < -90 or latitude > 90:
        raise ValueError("Latitude must be between -90 and 90.")
    if longitude < -180 or longitude > 180:
        raise ValueError("Longitude must be between -180 and 180.")
    station = normalize_station(station_raw)
    upsert_location(conn, station, latitude, longitude, "manual", "manual", None)
    return station_location(conn, station) or {}


def parse_address(raw: str) -> dict[str, object]:
    """Split an address-style raw string into Photon structured-search fields.

    Leading house numbers plus street text are structured; intersection-style
    strings (``A & B``) fall back to free-text search. Postcodes are optional.
    """
    text = normalize_station(raw)
    postcode_match = POSTCODE_RE.search(text)
    postcode = postcode_match.group(1) if postcode_match else None
    without_postcode = POSTCODE_RE.sub("", text).strip()
    house_match = HOUSE_NUMBER_RE.match(without_postcode)
    if house_match and not INTERSECTION_RE.search(without_postcode):
        return {
            "mode": "structured",
            "housenumber": house_match.group(1),
            "street": house_match.group(2).strip(),
            "city": CHICAGO_CITY,
            "state": CHICAGO_STATE,
            "postcode": postcode,
            "countrycode": CHICAGO_COUNTRY,
        }
    return {
        "mode": "free_text",
        "query": text,
        "postcode": postcode,
        "countrycode": CHICAGO_COUNTRY,
    }


def _structured_params(address: dict[str, object]) -> dict[str, str]:
    params = {
        "city": str(address["city"]),
        "street": str(address["street"]),
        "housenumber": str(address["housenumber"]),
        "state": str(address["state"]),
        "countrycode": str(address["countrycode"]),
        "bbox": CHICAGO_BBOX_TEXT,
        "lat": str(CHICAGO_CENTER[0]),
        "lon": str(CHICAGO_CENTER[1]),
        "zoom": "12",
        "location_bias_scale": "0.8",
        "limit": "1",
    }
    postcode = address.get("postcode")
    if postcode:
        params["postcode"] = str(postcode)
    return params


def _free_text_params(raw: str) -> dict[str, str]:
    return {
        "q": normalize_station(raw),
        "bbox": CHICAGO_BBOX_TEXT,
        "lat": str(CHICAGO_CENTER[0]),
        "lon": str(CHICAGO_CENTER[1]),
        "zoom": "12",
        "location_bias_scale": "0.8",
        "countrycode": CHICAGO_COUNTRY,
        "limit": "1",
    }


def extract_coordinate(response: dict[str, object]) -> tuple[float, float] | None:
    """Pull the first feature coordinate from a Photon JSON response."""
    features = response.get("features") if isinstance(response, dict) else None
    if not isinstance(features, list) or not features:
        return None
    feature = features[0]
    geometry = feature.get("geometry") if isinstance(feature, dict) else None
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        return None
    try:
        longitude = float(coordinates[0])
        latitude = float(coordinates[1])
    except (TypeError, ValueError):
        return None
    return latitude, longitude


def resolve_station(
    conn: sqlite3.Connection,
    station_raw: str,
    photon_manager=None,
    snapshot: dict[str, dict[str, float]] | None = None,
) -> dict[str, object]:
    """Resolve a raw station string using snapshot, Photon, then unlocated state.

    Resolution order: exact City snapshot match, structured Photon search for
    address-style strings, free-text Photon search with Chicago bias, then
    ``unlocated``. Existing manual overrides are returned untouched.
    """
    station = normalize_station(station_raw)
    if not station:
        raise ValueError("Station name cannot be empty.")

    existing = station_location(conn, station)
    if existing is not None and existing["source"] == "manual":
        return existing
    if existing is not None and existing["source"] in {"divvy_snapshot", "photon"}:
        if existing["latitude"] is not None and existing["longitude"] is not None:
            return existing

    data = snapshot if snapshot is not None else load_divvy_snapshot()
    coordinates = data.get(station)
    if coordinates is not None:
        upsert_location(
            conn,
            station,
            coordinates["latitude"],
            coordinates["longitude"],
            "divvy_snapshot",
            "exact",
            None,
        )
        return station_location(conn, station) or {}

    if photon_manager is None:
        error = "Photon backend unavailable"
        return mark_unlocated(conn, station, error)

    address = parse_address(station)
    response = None
    error = None
    try:
        if address["mode"] == "structured":
            response = photon_manager.proxy("structured", _structured_params(address))
            coordinate = extract_coordinate(response)
            if coordinate is None:
                response = photon_manager.proxy("api", _free_text_params(station))
        else:
            response = photon_manager.proxy("api", _free_text_params(station))
    except Exception as exc:  # proxy failures become visible unlocated entries
        error = str(exc)

    coordinate = extract_coordinate(response) if response is not None else None
    if coordinate is None:
        if error is None:
            error = "No Chicago address match from Photon"
        return mark_unlocated(conn, station, error)

    latitude, longitude = coordinate
    upsert_location(conn, station, latitude, longitude, "photon", "photon", None)
    return station_location(conn, station) or {}


def _alias_rows(conn: sqlite3.Connection) -> list[dict[str, object]]:
    aliases = conn.execute(
        "SELECT id, name FROM station_aliases ORDER BY name ASC"
    ).fetchall()
    result: list[dict[str, object]] = []
    for alias in aliases:
        stations = conn.execute(
            "SELECT station_raw FROM alias_stations WHERE alias_id = ? ORDER BY station_raw ASC",
            (alias["id"],),
        ).fetchall()
        members: list[dict[str, object]] = []
        coordinates: list[tuple[float, float]] = []
        for station in stations:
            location = station_location(conn, station["station_raw"])
            member = {
                "station_raw": station["station_raw"],
                "latitude": None,
                "longitude": None,
                "source": None,
                "geocode_error": None,
            }
            if location is not None:
                member.update(
                    {
                        "latitude": location["latitude"],
                        "longitude": location["longitude"],
                        "source": location["source"],
                        "geocode_error": location["geocode_error"],
                    }
                )
                if location["latitude"] is not None and location["longitude"] is not None:
                    coordinates.append((location["latitude"], location["longitude"]))
            members.append(member)
        centroid_latitude = None
        centroid_longitude = None
        if coordinates:
            centroid_latitude = sum(lat for lat, _ in coordinates) / len(coordinates)
            centroid_longitude = sum(lon for _, lon in coordinates) / len(coordinates)
        result.append(
            {
                "id": alias["id"],
                "name": alias["name"],
                "stations": members,
                "latitude": centroid_latitude,
                "longitude": centroid_longitude,
                "located": bool(coordinates),
            }
        )
    return result


def _unmapped_station_rows(conn: sqlite3.Connection) -> list[dict[str, object]]:
    rows = conn.execute(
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
    result: list[dict[str, object]] = []
    for row in rows:
        location = station_location(conn, row["station_raw"])
        item = {
            "station_raw": row["station_raw"],
            "ride_count": row["ride_count"],
            "latitude": None,
            "longitude": None,
            "source": None,
            "geocode_error": None,
        }
        if location is not None:
            item.update(
                {
                    "latitude": location["latitude"],
                    "longitude": location["longitude"],
                    "source": location["source"],
                    "geocode_error": location["geocode_error"],
                }
            )
        result.append(item)
    return result


def unlocated_stations(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """Raw station strings lacking coordinates, including absent location rows."""
    rows = conn.execute(
        """
        SELECT raw.station_raw, raw.ride_count, sl.latitude, sl.longitude,
               sl.source, sl.geocode_error
        FROM (
            SELECT station_raw, COUNT(*) AS ride_count
            FROM (
                SELECT start_station_raw AS station_raw FROM rides
                WHERE start_station_raw IS NOT NULL
                UNION ALL
                SELECT end_station_raw AS station_raw FROM rides
                WHERE end_station_raw IS NOT NULL
                UNION ALL
                SELECT station_raw FROM alias_stations
            )
            GROUP BY station_raw
        ) raw
        LEFT JOIN station_locations sl ON sl.station_raw = raw.station_raw
        WHERE sl.latitude IS NULL OR sl.longitude IS NULL OR sl.station_raw IS NULL
        ORDER BY raw.ride_count DESC, raw.station_raw ASC
        """
    ).fetchall()
    return [
        {
            "station_raw": row["station_raw"],
            "ride_count": row["ride_count"],
            "source": row["source"] or "unlocated",
            "geocode_error": row["geocode_error"] or "No coordinates yet",
        }
        for row in rows
    ]


def _endpoint_location(
    conn: sqlite3.Connection,
    endpoint_key: str,
    aliases: list[dict[str, object]],
    stations: list[dict[str, object]],
) -> dict[str, object]:
    kind, value = parse_endpoint_key(endpoint_key)
    if kind == "alias":
        alias = next((item for item in aliases if item["id"] == value), None)
        return {
            "key": endpoint_key,
            "kind": "alias",
            "alias_id": value,
            "name": alias["name"] if alias is not None else f"Alias {value}",
            "latitude": alias["latitude"] if alias is not None else None,
            "longitude": alias["longitude"] if alias is not None else None,
            "stations": alias["stations"] if alias is not None else [],
            "located": alias["located"] if alias is not None else False,
        }
    station = next((item for item in stations if item["station_raw"] == value), None)
    return {
        "key": endpoint_key,
        "kind": "station",
        "station_raw": value,
        "name": value,
        "latitude": station["latitude"] if station is not None else None,
        "longitude": station["longitude"] if station is not None else None,
        "source": station["source"] if station is not None else None,
        "located": bool(station and station["latitude"] is not None and station["longitude"] is not None),
    }


def _raw_endpoint_location(
    conn: sqlite3.Connection, endpoint_key: str
) -> dict[str, object]:
    """Resolve a raw-station endpoint location for station-mode routes."""
    kind, value = parse_endpoint_key(endpoint_key)
    if kind != "station":
        raise ValueError(
            "Station route endpoint locations require a station endpoint key."
        )
    station_raw = normalize_station(value)
    location = station_location(conn, station_raw)
    return {
        "key": endpoint_key,
        "kind": "station",
        "station_raw": station_raw,
        "name": station_raw,
        "latitude": location["latitude"] if location is not None else None,
        "longitude": location["longitude"] if location is not None else None,
        "source": location["source"] if location is not None else None,
        "geocode_error": location["geocode_error"] if location is not None else None,
        "located": bool(
            location is not None
            and location["latitude"] is not None
            and location["longitude"] is not None
        ),
    }


def _ride_rows(conn: sqlite3.Connection, route_ids: dict[tuple[str, str], dict[str, object]]) -> list[dict[str, object]]:
    rows = conn.execute(
        """
        SELECT id, date_raw, start_time_raw, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        ORDER BY date_raw DESC, id DESC
        """
    ).fetchall()
    alias_map = {
        row["station_raw"]: row["alias_id"]
        for row in conn.execute("SELECT station_raw, alias_id FROM alias_stations").fetchall()
    }
    rides: list[dict[str, object]] = []
    for row in rows:
        start_raw = normalize_station(row["start_station_raw"])
        end_raw = normalize_station(row["end_station_raw"])
        start_key = (
            f"alias:{alias_map[start_raw]}" if start_raw in alias_map else f"station:{start_raw}"
        )
        end_key = (
            f"alias:{alias_map[end_raw]}" if end_raw in alias_map else f"station:{end_raw}"
        )
        pair = canonical_endpoint_pair(start_key, end_key)
        start_location = station_location(conn, start_raw)
        end_location = station_location(conn, end_raw)
        route = route_ids.get(pair)
        rides.append(
            {
                "id": row["id"],
                "date_raw": row["date_raw"],
                "start_time_raw": row["start_time_raw"],
                "start_station_raw": start_raw,
                "end_station_raw": end_raw,
                "start_latitude": start_location["latitude"] if start_location else None,
                "start_longitude": start_location["longitude"] if start_location else None,
                "end_latitude": end_location["latitude"] if end_location else None,
                "end_longitude": end_location["longitude"] if end_location else None,
                "start_located": bool(
                    start_location and start_location["latitude"] is not None and start_location["longitude"] is not None
                ),
                "end_located": bool(
                    end_location and end_location["latitude"] is not None and end_location["longitude"] is not None
                ),
                "route_key": pair,
                "route_id": route["id"] if route else None,
                "struck": route["struck"] if route else False,
            }
        )
    return rides


def route_map_data(
    conn: sqlite3.Connection,
    endpoint_key: str | None = None,
    endpoint: str | None = None,
    period: str | None = None,
    route_mode: str = "alias",
) -> dict[str, object]:
    """Build JSON-ready map data for aliases, stations, routes, rides, and failures.

    ``route_mode`` selects alias-endpoint aggregation (centroid route lines) or
    raw-station aggregation (actual station-coordinate route lines). Ride markers
    always use the actual raw station start/end coordinates.
    """
    if route_mode not in {"alias", "station"}:
        raise ValueError("route_mode must be 'alias' or 'station'")

    sync_station_locations(conn)
    aliases = _alias_rows(conn)
    stations = _unmapped_station_rows(conn)

    route_ids: dict[tuple[str, str], dict[str, object]] = {}
    route_items: list[dict[str, object]] = []
    if route_mode == "alias":
        routes = get_routes(
            conn,
            endpoint_key=endpoint_key,
            endpoint=endpoint,
            period=period,
        )
        for route in routes:
            item = dict(route)
            pair = (item["endpoint_a_key"], item["endpoint_b_key"])
            route_ids[pair] = item
            item["endpoint_a_location"] = _endpoint_location(
                conn, item["endpoint_a_key"], aliases, stations
            )
            item["endpoint_b_location"] = _endpoint_location(
                conn, item["endpoint_b_key"], aliases, stations
            )
            item["located"] = bool(
                item["endpoint_a_location"]["located"]
                and item["endpoint_b_location"]["located"]
            )
            route_items.append(item)
        options = endpoint_options(conn)
    else:
        routes = get_station_routes(
            conn,
            endpoint_key=endpoint_key,
            endpoint=endpoint,
            period=period,
        )
        # Ride markers retain alias-route strike decisions even while route lines
        # are drawn at raw-station level.
        for route in get_routes(conn):
            route_ids[(route["endpoint_a_key"], route["endpoint_b_key"])] = dict(route)
        for route in routes:
            item = dict(route)
            item["endpoint_a_location"] = _raw_endpoint_location(
                conn, item["endpoint_a_key"]
            )
            item["endpoint_b_location"] = _raw_endpoint_location(
                conn, item["endpoint_b_key"]
            )
            item["located"] = bool(
                item["endpoint_a_location"]["located"]
                and item["endpoint_b_location"]["located"]
            )
            route_items.append(item)
        options = station_endpoint_options(conn)

    return {
        "route_mode": route_mode,
        "aliases": aliases,
        "stations": stations,
        "routes": route_items,
        "rides": _ride_rows(conn, route_ids),
        "unlocated": unlocated_stations(conn),
        "endpoint_options": options,
        "bbox": list(CHICAGO_BBOX),
        "attribution": "Protomaps © OpenStreetMap contributors",
    }


def ensure_geo(db_path=None) -> sqlite3.Connection:
    conn = connect(db_path)
    init_db(conn)
    sync_station_locations(conn)
    conn.commit()
    return conn
