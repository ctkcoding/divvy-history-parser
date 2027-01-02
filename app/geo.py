"""Offline coordinate resolution and route-map JSON for the local Bikeshare History app."""

from __future__ import annotations

import csv
import math
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from app import zips
from app.cities import DEFAULT_CITY, get_city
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
DATA_DIR = Path(__file__).resolve().parent / "data"

# Chicago bbox is minLon,minLat,maxLon,maxLat, matching Photon's bbox parameter.
# Kept for backward compatibility; per-city resolution reads CityConfig values.
CHICAGO_BBOX = (-87.95, 41.60, -87.50, 42.15)
CHICAGO_BBOX_TEXT = ",".join(str(value) for value in CHICAGO_BBOX)
CHICAGO_CENTER = (41.88, -87.63)
CHICAGO_CITY = "Chicago"
CHICAGO_STATE = "IL"
CHICAGO_COUNTRY = "US"

EARTH_RADIUS_MILES = 3958.8
STATION_CONTEXT_RADIUS_MILES = 1.0
ALIAS_CLUSTER_RADIUS_MILES = 0.5
ALIAS_OUTLIER_RADIUS_MILES = 0.25

HOUSE_NUMBER_RE = re.compile(r"^(\d+[A-Za-z]?)\s+(.+)$")
POSTCODE_RE = re.compile(r"\b(\d{5})\b")
INTERSECTION_RE = re.compile(r"\s&\s")


def strip_address_tail(text: str) -> str:
    """Drop a ", city, ST ZIP, country" tail from an address-style string.

    Mirrors the canonical matcher's comma-tail stripping: everything before
    the first comma is the street address. Bundled station snapshots never
    contain commas in station names, so a comma always starts an address
    tail (capture-side ", Chicago, IL 60640, United States" suffixes).
    """
    if "," not in text:
        return text
    return text.split(",", 1)[0].strip()


def normalize_station(station_raw: str) -> str:
    return normalize_station_raw(station_raw)


def haversine_miles(
    latitude_a: float, longitude_a: float, latitude_b: float, longitude_b: float
) -> float:
    """Great-circle distance in miles between two WGS84 coordinates."""
    lat_a = math.radians(latitude_a)
    lat_b = math.radians(latitude_b)
    delta_lat = lat_b - lat_a
    delta_lon = math.radians(longitude_b - longitude_a)
    sin_lat = math.sin(delta_lat / 2)
    sin_lon = math.sin(delta_lon / 2)
    a = sin_lat * sin_lat + math.cos(lat_a) * math.cos(lat_b) * sin_lon * sin_lon
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def destination_point(
    latitude: float, longitude: float, distance_miles: float, bearing_degrees: float
) -> tuple[float, float]:
    """Return a point ``distance_miles`` away along a compass bearing."""
    lat = math.radians(latitude)
    lon = math.radians(longitude)
    bearing = math.radians(bearing_degrees)
    angular_distance = distance_miles / EARTH_RADIUS_MILES

    dest_lat = math.asin(
        math.sin(lat) * math.cos(angular_distance)
        + math.cos(lat) * math.sin(angular_distance) * math.cos(bearing)
    )
    dest_lon = lon + math.atan2(
        math.sin(bearing) * math.sin(angular_distance) * math.cos(lat),
        math.cos(angular_distance) - math.sin(lat) * math.sin(dest_lat),
    )
    return math.degrees(dest_lat), math.degrees(dest_lon)


def radius_circle(
    latitude: float, longitude: float, radius_miles: float
) -> dict[str, object]:
    """Build a closed GeoJSON polygon approximating a radius circle."""
    points: list[list[float]] = []
    for bearing in range(0, 360, 10):
        point_latitude, point_longitude = destination_point(
            latitude, longitude, radius_miles, bearing
        )
        points.append([point_longitude, point_latitude])
    points.append(points[0])
    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [points]},
        "properties": {
            "radius_miles": radius_miles,
            "center_latitude": latitude,
            "center_longitude": longitude,
        },
    }


def circle_bounds(
    latitude: float, longitude: float, radius_miles: float
) -> list[list[float]]:
    """Return ``[[minLon, minLat], [maxLon, maxLat]]`` for a radius circle."""
    ring = radius_circle(latitude, longitude, radius_miles)["geometry"]["coordinates"][0]
    longitudes = [point[0] for point in ring]
    latitudes = [point[1] for point in ring]
    return [
        [min(longitudes), min(latitudes)],
        [max(longitudes), max(latitudes)],
    ]


def frame_bounds(
    circles: list[tuple[float, float, float]],
    coordinates: list[tuple[float, float]],
) -> list[list[float]]:
    """Union radius-circle bounds and marker coordinates into a viewport bounds."""
    min_longitude = None
    min_latitude = None
    max_longitude = None
    max_latitude = None

    def include(longitude: float, latitude: float) -> None:
        nonlocal min_longitude, min_latitude, max_longitude, max_latitude
        if min_longitude is None:
            min_longitude = longitude
            min_latitude = latitude
            max_longitude = longitude
            max_latitude = latitude
            return
        min_longitude = min(min_longitude, longitude)
        min_latitude = min(min_latitude, latitude)
        max_longitude = max(max_longitude, longitude)
        max_latitude = max(max_latitude, latitude)

    for latitude, longitude, radius_miles in circles:
        bounds = circle_bounds(latitude, longitude, radius_miles)
        include(bounds[0][0], bounds[0][1])
        include(bounds[1][0], bounds[1][1])
    for latitude, longitude in coordinates:
        include(longitude, latitude)

    if min_longitude is None:
        return []
    return [
        [min_longitude, min_latitude],
        [max_longitude, max_latitude],
    ]


def stations_csv_path(city: str | None = None) -> Path:
    """Bundled station-snapshot CSV path for a city."""
    return DATA_DIR / get_city(city).stations_csv


def load_station_snapshot(city: str | None = None, path: str | Path | None = None) -> dict[str, dict[str, float]]:
    """Load a city's bundled station snapshot by normalized station name.

    Reads the CityConfig ``stations_csv`` (Divvy/Citi Bike/Capital Bikeshare GBFS
    snapshots). Station names are normalized so exact matches survive incidental
    whitespace. Extra CSV columns (id, short_name, capacity) are ignored.
    """
    target = Path(path) if path is not None else stations_csv_path(city)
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


def load_divvy_snapshot(path: str | Path | None = None) -> dict[str, dict[str, float]]:
    """Load the bundled Chicago Divvy station snapshot by station name.

    Retained as a Chicago-specific alias of :func:`load_station_snapshot`; the
    snapshot is the City of Chicago Socrata dataset ``bbyy-e7gq``.
    """
    return load_station_snapshot(DEFAULT_CITY, path)


# --- Canonical snapshot matching ------------------------------------------
#
# Captures often spell station names slightly differently from the City
# snapshot ("Morgan St & Lake St*" vs "Morgan St & Lake St", "Leavitt
# St/North Ave" vs "Leavitt St & North Ave", "... (Temp)" relocations,
# "Archer & Wentworth" without street types). Canonical keys let those
# variants resolve offline against the bundled snapshot before any online
# lookup. Only unique matches are accepted: station numbers are part of an
# identity ("Dearborn St & Adams St 1"/"2"), so an unnumbered or ambiguous
# capture string never guesses and falls through to Photon or a manual
# override.


_INTERSECTION_TYPE_WORDS = frozenset(
    {
        "street",
        "avenue",
        "boulevard",
        "drive",
        "road",
        "court",
        "place",
        "parkway",
        "terrace",
        "circle",
    }
)

_STREET_TYPE_ABBREV = {
    "st": "street",
    "ave": "avenue",
    "blvd": "boulevard",
    "dr": "drive",
    "rd": "road",
    "ct": "court",
    "pl": "place",
    "pkwy": "parkway",
    "ter": "terrace",
    "cir": "circle",
}

_DIRECTIONAL_ABBREV = {"n": "north", "s": "south", "e": "east", "w": "west"}


def canonicalize_station_name(
    name: str,
    *,
    strip_qualifier: bool = False,
    strip_comma_tail: bool = False,
) -> str:
    """Canonical comparison key for a station name.

    Lowercases, joins whitespace, turns ``/`` into ``&``, drops ``(Temp)``
    markers, ``Public Rack -`` prefixes, asterisks, and standalone ``and``.
    Street-type abbreviations expand (``Ave`` -> ``avenue``), except a
    side-initial ``St``/``St.`` name marker ("St. Louis", "St. Clair");
    directionals expand (``W`` -> ``west``). Station numbers are preserved.
    ``strip_qualifier``/``strip_comma_tail`` additionally drop a trailing
    " - qualifier" (e.g. vaccination-site names) or a ", city, state zip,
    country" tail; those options are for capture-side lookup keys only.
    """
    text = normalize_station(name).lower()
    text = text.replace("/", " & ")
    text = re.sub(r"\s*\(temp\)\s*", " ", text)
    text = re.sub(r"^public rack -\s*", "", text)
    text = text.replace("*", " ")
    text = re.sub(r"\band\b", "&", text)
    if strip_comma_tail:
        text = strip_address_tail(text)
    if strip_qualifier and " - " in text:
        text = text.rsplit(" - ", 1)[0]
    pieces = []
    for piece in text.split("&"):
        words = []
        for index, raw_word in enumerate(piece.split()):
            word = raw_word.strip(".,*()\"'")
            if not word:
                continue
            if raw_word == "st." or (index == 0 and word == "st"):
                # Name marker ("St. Louis", "St Clair"); suffix "St" expands
                # to "street" via the abbreviation map below.
                words.append("st")
            elif word in _STREET_TYPE_ABBREV:
                words.append(_STREET_TYPE_ABBREV[word])
            elif word in _DIRECTIONAL_ABBREV:
                words.append(_DIRECTIONAL_ABBREV[word])
            else:
                words.append(word)
        if words:
            pieces.append(" ".join(words))
    return " & ".join(pieces)


def _intersection_canonical_key(canonical_name: str) -> str | None:
    """Order-independent, street-type-omitted key for "A & B" names.

    Returns None for names that are not a simple two-side intersection or
    whose sides consist only of street-type words.
    """
    sides = [side.strip() for side in canonical_name.split("&")]
    if len(sides) != 2 or not all(sides):
        return None
    reduced = []
    for side in sides:
        words = [word for word in side.split() if word not in _INTERSECTION_TYPE_WORDS]
        if not words:
            return None
        reduced.append(" ".join(words))
    return " & ".join(sorted(reduced))


def _canonical_indexes(
    snapshot: dict[str, dict[str, float]],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Map canonical keys (exact and intersection) to snapshot names."""
    exact: dict[str, list[str]] = {}
    intersections: dict[str, list[str]] = {}
    for name in snapshot:
        key = canonicalize_station_name(name)
        if not key:
            continue
        exact.setdefault(key, []).append(name)
        pair_key = _intersection_canonical_key(key)
        if pair_key:
            intersections.setdefault(pair_key, []).append(name)
    return exact, intersections


def _canonical_lookup_keys(station_raw: str) -> list[str]:
    """Capture-side canonical keys: full, qualifier-stripped, comma-stripped."""
    keys: list[str] = []
    for strip_qualifier, strip_comma_tail in ((False, False), (True, False), (False, True)):
        key = canonicalize_station_name(
            station_raw,
            strip_qualifier=strip_qualifier,
            strip_comma_tail=strip_comma_tail,
        )
        if key and key not in keys:
            keys.append(key)
    return keys


def _canonical_match_with_indexes(
    indexes: tuple[dict[str, list[str]], dict[str, list[str]]],
    station_raw: str,
) -> str | None:
    """Canonical match against prebuilt ``(exact, intersection)`` indexes.

    Bulk callers (the canonical sync pass) build the indexes once and reuse
    them across names; ``canonical_snapshot_match`` wraps this for one-off
    lookups.
    """
    exact_index, intersection_index = indexes
    for index, key_builder in (
        (exact_index, lambda key: key),
        (intersection_index, _intersection_canonical_key),
    ):
        for key in _canonical_lookup_keys(station_raw):
            lookup_key = key_builder(key)
            if not lookup_key:
                continue
            hits = index.get(lookup_key)
            if hits and len(hits) == 1:
                return hits[0]
    return None


def canonical_snapshot_match(
    snapshot: dict[str, dict[str, float]],
    station_raw: str,
) -> str | None:
    """Match a raw station string to a unique canonical snapshot name.

    Tries each capture-side canonical key (full, " - qualifier" stripped,
    ", city/state/zip" tail stripped) first against exact canonical names,
    then against order-independent street-type-omitted intersection keys.
    Ambiguous matches (several snapshot stations share a key) resolve to
    None so the caller falls through to online lookup or a manual override.
    """
    if not snapshot:
        return None
    return _canonical_match_with_indexes(_canonical_indexes(snapshot), station_raw)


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
    manual_queue: bool = False,
) -> None:
    """Store one coordinate row, preserving manual overrides unless explicitly replaced."""
    station = normalize_station(station_raw)
    if not station:
        raise ValueError("Station name cannot be empty.")
    if source not in {"system_snapshot", "photon", "manual", "unlocated"}:
        raise ValueError(f"Unknown location source '{source}'.")
    conn.execute(
        """
        INSERT INTO station_locations (
            station_raw, latitude, longitude, source, confidence,
            geocode_error, geocoded_at, manual_queue, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(station_raw) DO UPDATE
        SET latitude = excluded.latitude,
            longitude = excluded.longitude,
            source = excluded.source,
            confidence = excluded.confidence,
            geocode_error = excluded.geocode_error,
            geocoded_at = excluded.geocoded_at,
            manual_queue = excluded.manual_queue,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            station,
            latitude,
            longitude,
            source,
            confidence,
            geocode_error,
            _now_text(),
            1 if manual_queue else 0,
        ),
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


def _sync_canonical_locations(
    conn: sqlite3.Connection,
    snapshot: dict[str, dict[str, float]],
) -> int:
    """Resolve still-unlocated names through canonical snapshot variants.

    Runs after the exact pass of ``sync_station_locations`` and retries only
    the names that still lack coordinates (Photon-located and manual rows are
    left untouched). Unique canonical matches commit as
    ``system_snapshot``/``canonical`` and clear any prior geocode error;
    ambiguous or unknown names stay unlocated for online lookup or a manual
    override. Returns the number of names newly resolved.
    """
    rows = conn.execute(
        """
        SELECT raw.station_raw
        FROM (
            SELECT start_station_raw AS station_raw FROM rides
            WHERE start_station_raw IS NOT NULL
            UNION
            SELECT end_station_raw AS station_raw FROM rides
            WHERE end_station_raw IS NOT NULL
            UNION
            SELECT station_raw FROM alias_stations
        ) raw
        LEFT JOIN station_locations sl ON sl.station_raw = raw.station_raw
        WHERE (sl.latitude IS NULL OR sl.longitude IS NULL OR sl.station_raw IS NULL)
          AND (sl.source IS NULL OR sl.source != 'manual')
        """
    ).fetchall()

    indexes = _canonical_indexes(snapshot)
    updated = 0
    for row in rows:
        station = normalize_station(row["station_raw"])
        match = _canonical_match_with_indexes(indexes, station)
        if match is None:
            continue
        coordinates = snapshot[match]
        upsert_location(
            conn,
            station,
            coordinates["latitude"],
            coordinates["longitude"],
            "system_snapshot",
            "canonical",
            None,
        )
        updated += 1
    return updated


def sync_station_locations(
    conn: sqlite3.Connection,
    snapshot: dict[str, dict[str, float]] | None = None,
    city: str | None = None,
) -> int:
    """Populate system-snapshot matches (exact, then canonical) for raw stations.

    The exact pass matches raw names verbatim against the bundled snapshot;
    the canonical pass then retries the still-unlocated names through
    ``canonical_snapshot_match`` so bulk callers resolve offline variants
    ("Morgan St & Lake St*", street-type-less intersections, qualifier and
    comma tails) without any network access. Manual overrides are never
    overwritten. Names that still lack coordinates remain absent until Photon
    geocoding or a manual override supplies them. ``city`` selects which
    bundled snapshot to sync against (default Chicago).
    """
    data = snapshot if snapshot is not None else load_station_snapshot(city)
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
            ) VALUES (?, ?, ?, 'system_snapshot', 'exact', NULL, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(station_raw) DO UPDATE
            SET latitude = excluded.latitude,
                longitude = excluded.longitude,
                source = 'system_snapshot',
                confidence = 'exact',
                geocode_error = NULL,
                geocoded_at = excluded.geocoded_at,
                manual_queue = 0,
                updated_at = CURRENT_TIMESTAMP
            WHERE station_locations.source != 'manual'
            """,
            (station, coordinates["latitude"], coordinates["longitude"], _now_text()),
        )
        updated += 1

    updated += _sync_canonical_locations(conn, data)
    return updated


def mark_unlocated(
    conn: sqlite3.Connection,
    station_raw: str,
    error: str,
    manual_queue: bool = False,
) -> dict[str, object]:
    """Flag a raw string as unlocated; manual overrides stay untouched.

    ``manual_queue`` marks a location that failed the zip-code sanity gate so
    it lands in the manual pin-placement queue (plans/geocode_errors.md §6).
    """
    station = normalize_station(station_raw)
    existing = conn.execute(
        "SELECT source FROM station_locations WHERE station_raw = ?", (station,)
    ).fetchone()
    if existing is not None and existing["source"] == "manual":
        return station_location(conn, station) or {}
    upsert_location(
        conn, station, None, None, "unlocated", "none", error, manual_queue=manual_queue
    )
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


def parse_address(raw: str, city: str | None = None) -> dict[str, object]:
    """Split an address-style raw string into Photon structured-search fields.

    Leading house numbers plus street text are structured; intersection-style
    strings (``A & B``) fall back to free-text search. A ", city, ST ZIP,
    country" tail is stripped first so the street parameter stays clean
    (plans/geocode_errors.md §3.1 — the tail used to leak into ``street`` as
    "N Dover St, Chicago, IL , United States"). The postcode comes from the
    last 5-digit group so a 5-digit house number is not misread as a zip
    (§6); postcodes are optional. ``query`` is the tail-stripped text used
    for free-text search. ``city`` selects the per-city Photon bias values
    (default Chicago).
    """
    cfg = get_city(city)
    text = normalize_station(raw)
    # Hardened zip extraction (plans/geocode_errors.md §6): prefer the last
    # candidate in the city's bundled ZIP registry over a 5-digit house number.
    postcode = zips.extract_zip(text, cfg.key)
    street_text = strip_address_tail(text)
    without_postcode = POSTCODE_RE.sub("", street_text).strip()
    house_match = HOUSE_NUMBER_RE.match(without_postcode)
    if house_match and not INTERSECTION_RE.search(without_postcode):
        return {
            "mode": "structured",
            "query": street_text,
            "housenumber": house_match.group(1),
            "street": house_match.group(2).strip(),
            "city": cfg.city,
            "state": cfg.state,
            "postcode": postcode,
            "countrycode": cfg.country,
        }
    return {
        "mode": "free_text",
        "query": street_text,
        "postcode": postcode,
        "countrycode": cfg.country,
    }


def _structured_params(address: dict[str, object], cfg) -> dict[str, str]:
    params = {
        "city": str(address["city"]),
        "street": str(address["street"]),
        "housenumber": str(address["housenumber"]),
        "state": str(address["state"]),
        "countrycode": str(address["countrycode"]),
        "bbox": cfg.bbox_text,
        "lat": str(cfg.center[0]),
        "lon": str(cfg.center[1]),
        "zoom": "12",
        "location_bias_scale": "0.8",
        "limit": "1",
    }
    postcode = address.get("postcode")
    if postcode:
        params["postcode"] = str(postcode)
    return params


def _free_text_params(raw: str, cfg) -> dict[str, str]:
    return {
        "q": normalize_station(raw),
        "bbox": cfg.bbox_text,
        "lat": str(cfg.center[0]),
        "lon": str(cfg.center[1]),
        "zoom": "12",
        "location_bias_scale": "0.8",
        "countrycode": cfg.country,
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


def extract_postcode(response: dict[str, object]) -> str | None:
    """Pull the first feature's postcode property from a Photon JSON response.

    Returns None when the feature carries no postcode property; the Layer-1
    zip sanity check (plans/geocode_errors.md §5) only rejects when both the
    query and the result know a postcode and they differ.
    """
    features = response.get("features") if isinstance(response, dict) else None
    if not isinstance(features, list) or not features:
        return None
    feature = features[0]
    properties = feature.get("properties") if isinstance(feature, dict) else None
    if not isinstance(properties, dict):
        return None
    postcode = properties.get("postcode")
    if postcode is None:
        return None
    return str(postcode).strip() or None


def resolve_station(
    conn: sqlite3.Connection,
    station_raw: str,
    photon_manager=None,
    snapshot: dict[str, dict[str, float]] | None = None,
    city: str | None = None,
) -> dict[str, object]:
    """Resolve a raw station string using snapshot, Photon, then unlocated state.

    Resolution order: exact system-snapshot match, canonical snapshot variants,
    free-text Photon search biased to the city, structured Photon search for
    address-style strings as a fallback, then ``unlocated``. Photon results
    whose postcode conflicts with the address's own zip are rejected instead
    of committed (plans/geocode_errors.md §5 Layer 1). Existing manual
    overrides are returned untouched. ``city`` selects the snapshot + Photon
    bias (default Chicago).
    """
    cfg = get_city(city)
    station = normalize_station(station_raw)
    if not station:
        raise ValueError("Station name cannot be empty.")

    existing = station_location(conn, station)
    if existing is not None and existing["source"] == "manual":
        return existing
    if existing is not None and existing["source"] in {"system_snapshot", "photon"}:
        if existing["latitude"] is not None and existing["longitude"] is not None:
            return existing

    data = snapshot if snapshot is not None else load_station_snapshot(city)
    coordinates = data.get(station)
    if coordinates is not None:
        upsert_location(
            conn,
            station,
            coordinates["latitude"],
            coordinates["longitude"],
            "system_snapshot",
            "exact",
            None,
        )
        return station_location(conn, station) or {}

    # Offline fallback before any network call: canonical variants of
    # snapshot names ("Morgan St & Lake St*", "... (Temp)", intersections
    # written without street types) resolve against the bundled snapshot.
    canonical_name = canonical_snapshot_match(data, station)
    if canonical_name is not None:
        coordinates = data[canonical_name]
        upsert_location(
            conn,
            station,
            coordinates["latitude"],
            coordinates["longitude"],
            "system_snapshot",
            "canonical",
            None,
        )
        return station_location(conn, station) or {}

    if photon_manager is None:
        error = "Photon backend unavailable"
        return mark_unlocated(conn, station, error)

    address = parse_address(station, city)
    query_postcode = address.get("postcode")

    def attempt(
        endpoint: str, params: dict[str, str]
    ) -> tuple[tuple[float, float] | None, str | None, bool]:
        """Run one Photon query; return ``(coordinate, error, zip_gate)``.

        ``error`` is None on success or an empty result set, the exception
        text on a proxy failure, or a postcode/zip rejection message.
        ``zip_gate`` is True when the result was rejected by the Layer-1
        postcode check or the Layer-2 ZCTA polygon check, so the caller can
        queue the location for manual pin placement.
        """
        try:
            response = photon_manager.proxy(endpoint, params)
        except Exception as exc:  # proxy failures become visible unlocated entries
            return None, str(exc), False
        coordinate = extract_coordinate(response)
        if coordinate is None:
            return None, None, False
        result_postcode = extract_postcode(response)
        if query_postcode and result_postcode and result_postcode != query_postcode:
            # Layer-1 zip sanity check (plans/geocode_errors.md §5): Photon's
            # postcode parameter does not confine results, so a hit postcoded
            # outside the address's own zip is rejected, never committed.
            return (
                None,
                (
                    f"Photon result postcode {result_postcode} does not match "
                    f"address postcode {query_postcode}"
                ),
                True,
            )
        if query_postcode and zips.has_zip(query_postcode, cfg.key):
            # Layer-2 zip sanity check (§5): bundled ZCTA polygons catch hits
            # whose coordinates fall in a different ZIP (including hits that
            # carry no postcode property at all). Points outside every bundled
            # polygon (Lake Michigan harbor piers, simplified 1:500k edges)
            # cannot be disproven and skip the polygon rejection.
            latitude, longitude = coordinate
            result_zip = zips.zip_at(latitude, longitude, cfg.key)
            if result_zip is not None and result_zip != query_postcode:
                return (
                    None,
                    (
                        f"Photon result falls in ZIP {result_zip}, not address "
                        f"ZIP {query_postcode}"
                    ),
                    True,
                )
        return coordinate, None, False

    # Free-text first (plans/geocode_errors.md §2.4-2.5): Photon structured
    # search matches house numbers on arbitrary streets and effectively
    # ignores the street name, while free-text resolves address-style names
    # correctly. Structured search remains a postcode-gated fallback for
    # names free-text cannot place.
    coordinate, error, zip_gate_failed = attempt(
        "api", _free_text_params(address["query"], cfg)
    )
    if coordinate is None and address["mode"] == "structured":
        structured_coordinate, structured_error, structured_gate = attempt(
            "structured", _structured_params(address, cfg)
        )
        zip_gate_failed = zip_gate_failed or structured_gate
        if structured_coordinate is not None:
            coordinate, error = structured_coordinate, None
        elif structured_error is not None:
            error = structured_error

    if coordinate is None:
        if error is None:
            error = f"No {cfg.city} address match from Photon"
        return mark_unlocated(
            conn, station, error, manual_queue=zip_gate_failed
        )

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


def _member_payload(station_raw: str, location: dict[str, object] | None) -> dict[str, object]:
    member: dict[str, object] = {
        "station_raw": station_raw,
        "latitude": None,
        "longitude": None,
        "source": None,
        "geocode_error": None,
        "located": False,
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
        member["located"] = (
            location["latitude"] is not None and location["longitude"] is not None
        )
    return member


def alias_map_focus(
    conn: sqlite3.Connection,
    alias_id: int | None = None,
    station_raw: str | None = None,
    city: str | None = None,
) -> dict[str, object]:
    """Build focused map framing for one unmapped station or one alias.

    Unmapped stations frame at least a 1-mile radius around the station. Aliases
    frame at least a 1/2-mile radius around the centroid; when a member is
    farther than 1/2 mile from the centroid, an extra 1/4-mile radius around
    that outlier station is included while all located members remain visible.
    No radius circle is drawn; the radii only define the viewport bounds.
    """
    cfg = get_city(city)
    sync_station_locations(conn, city=city)

    if alias_id is not None and station_raw:
        raise ValueError("Provide either alias_id or station_raw, not both.")
    if alias_id is None and not station_raw:
        raise ValueError("Provide alias_id or station_raw.")

    if station_raw is not None:
        station = normalize_station(station_raw)
        if not station:
            raise ValueError("Station name cannot be empty.")
        location = station_location(conn, station)
        member = _member_payload(station, location)
        located = member["located"]
        focus: dict[str, object] = {
            "kind": "station",
            "title": station,
            "name": station,
            "station_raw": station,
            "alias_id": None,
            "radius_miles": STATION_CONTEXT_RADIUS_MILES,
            "center": (
                {
                    "latitude": member["latitude"],
                    "longitude": member["longitude"],
                }
                if located
                else None
            ),
            "centroid": None,
            "farthest_station": None,
            "spread_miles": None,
            "stations": [member],
            "unlocated": [] if located else [member],
            "located": located,
            "frame_bounds": (
                frame_bounds(
                    [(member["latitude"], member["longitude"], STATION_CONTEXT_RADIUS_MILES)],
                    [(member["latitude"], member["longitude"])],
                )
                if located
                else None
            ),
            "caption": (
                "View includes at least a 1-mile radius around this station"
                if located
                else "No coordinates yet for this station"
            ),
        }
        return {
            "focus": focus,
            "bbox": list(cfg.bbox),
            "attribution": "Protomaps © OpenStreetMap contributors",
        }

    aliases = _alias_rows(conn)
    alias = next((item for item in aliases if item["id"] == alias_id), None)
    if alias is None:
        raise ValueError(f"Alias {alias_id} does not exist.")

    members = list(alias["stations"])
    located_members = [
        member
        for member in members
        if member["latitude"] is not None and member["longitude"] is not None
    ]
    unlocated = [
        member
        for member in members
        if member["latitude"] is None or member["longitude"] is None
    ]
    centroid = (
        {"latitude": alias["latitude"], "longitude": alias["longitude"]}
        if located_members
        else None
    )

    focus = {
        "kind": "alias",
        "title": alias["name"],
        "name": alias["name"],
        "station_raw": None,
        "alias_id": alias["id"],
        "radius_miles": None,
        "center": None,
        "centroid": centroid,
        "farthest_station": None,
        "spread_miles": None,
        "stations": members,
        "unlocated": unlocated,
        "located": bool(located_members),
        "frame_bounds": None,
        "caption": "No coordinates yet for this alias",
    }

    if located_members and centroid is not None:
        farthest = max(
            located_members,
            key=lambda member: haversine_miles(
                centroid["latitude"],
                centroid["longitude"],
                member["latitude"],
                member["longitude"],
            ),
        )
        spread_miles = haversine_miles(
            centroid["latitude"],
            centroid["longitude"],
            farthest["latitude"],
            farthest["longitude"],
        )
        framing_circles = [
            (
                centroid["latitude"],
                centroid["longitude"],
                ALIAS_CLUSTER_RADIUS_MILES,
            )
        ]
        framing_coordinates = [
            (member["latitude"], member["longitude"]) for member in located_members
        ] + [(centroid["latitude"], centroid["longitude"])]

        if spread_miles > ALIAS_CLUSTER_RADIUS_MILES:
            radius_miles = ALIAS_OUTLIER_RADIUS_MILES
            center = {
                "latitude": farthest["latitude"],
                "longitude": farthest["longitude"],
            }
            framing_circles.append(
                (
                    farthest["latitude"],
                    farthest["longitude"],
                    ALIAS_OUTLIER_RADIUS_MILES,
                )
            )
            caption = (
                "View includes at least a 1/2-mile radius around the alias centroid "
                f"plus a 1/4-mile radius past outlier station '{farthest['station_raw']}' "
                f"({spread_miles:.2f} mi from the centroid)"
            )
        else:
            radius_miles = ALIAS_CLUSTER_RADIUS_MILES
            center = centroid
            caption = "View includes at least a 1/2-mile radius around the alias centroid"

        focus.update(
            {
                "radius_miles": radius_miles,
                "center": center,
                "farthest_station": farthest,
                "spread_miles": spread_miles,
                "frame_bounds": frame_bounds(framing_circles, framing_coordinates),
                "caption": caption,
            }
        )

    return {
        "focus": focus,
        "bbox": list(cfg.bbox),
        "attribution": "Protomaps © OpenStreetMap contributors",
    }


def unlocated_stations(
    conn: sqlite3.Connection, city: str | None = None
) -> list[dict[str, object]]:
    """Raw station strings lacking coordinates, including absent location rows.

    ``manual_queue`` flags zip-gate failures queued for the manual mapper;
    ``zip`` carries the address's extracted zip for pin-dialog framing.
    """
    rows = conn.execute(
        """
        SELECT raw.station_raw, raw.ride_count, sl.latitude, sl.longitude,
               sl.source, sl.geocode_error, COALESCE(sl.manual_queue, 0) AS manual_queue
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
            "manual_queue": bool(row["manual_queue"]),
            "zip": zips.extract_zip(row["station_raw"], city),
        }
        for row in rows
    ]


def located_stations(
    conn: sqlite3.Connection, city: str | None = None
) -> list[dict[str, object]]:
    """Raw station strings that already have coordinates, for map adjustment."""
    rows = conn.execute(
        """
        SELECT raw.station_raw, raw.ride_count, sl.latitude, sl.longitude, sl.source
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
        JOIN station_locations sl ON sl.station_raw = raw.station_raw
        WHERE sl.latitude IS NOT NULL AND sl.longitude IS NOT NULL
        ORDER BY raw.station_raw ASC
        """
    ).fetchall()
    return [
        {
            "station_raw": row["station_raw"],
            "ride_count": row["ride_count"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
            "source": row["source"],
            "zip": zips.extract_zip(row["station_raw"], city),
        }
        for row in rows
    ]


def location_progress(conn: sqlite3.Connection) -> dict[str, int]:
    """Counts of distinct raw station names by location state.

    ``total`` is every raw string appearing as a ride start/end or alias
    member; ``located`` have coordinates; ``unlocated`` do not — the same
    population ``unlocated_stations`` lists. Powers the Stations-to-map
    progress header and the Explore wizard nudge.
    """
    row = conn.execute(
        """
        SELECT COUNT(*) AS total,
               SUM(
                   CASE
                       WHEN sl.latitude IS NOT NULL AND sl.longitude IS NOT NULL
                       THEN 1 ELSE 0
                   END
               ) AS located
        FROM (
            SELECT start_station_raw AS station_raw FROM rides
            WHERE start_station_raw IS NOT NULL
            UNION
            SELECT end_station_raw AS station_raw FROM rides
            WHERE end_station_raw IS NOT NULL
            UNION
            SELECT station_raw FROM alias_stations
        ) raw
        LEFT JOIN station_locations sl ON sl.station_raw = raw.station_raw
        """
    ).fetchone()
    total = row["total"] or 0
    located = row["located"] or 0
    return {"total": total, "located": located, "unlocated": total - located}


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
    city: str | None = None,
) -> dict[str, object]:
    """Build JSON-ready map data for aliases, stations, routes, rides, and failures.

    ``route_mode`` selects alias-endpoint aggregation (centroid route lines) or
    raw-station aggregation (actual station-coordinate route lines). Ride markers
    always use the actual raw station start/end coordinates. ``city`` selects the
    snapshot + bbox framing (default Chicago).
    """
    if route_mode not in {"alias", "station"}:
        raise ValueError("route_mode must be 'alias' or 'station'")

    cfg = get_city(city)
    sync_station_locations(conn, city=city)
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
        "unlocated": unlocated_stations(conn, city=cfg.key),
        "endpoint_options": options,
        "bbox": list(cfg.bbox),
        "attribution": "Protomaps © OpenStreetMap contributors",
    }


def route_map_focus(conn: sqlite3.Connection, route_id: int, city: str | None = None) -> dict[str, object]:
    """Build focused map context for one Review route.

    Alias endpoints use centroid coordinates plus member stations; unmapped
    station endpoints use actual station coordinates. The route line connects
    located endpoints, and frame bounds cover endpoints and alias members.
    """
    cfg = get_city(city)
    sync_station_locations(conn, city=city)
    route = next(
        (item for item in get_routes(conn) if item["id"] == route_id), None
    )
    if route is None:
        raise ValueError(f"Route {route_id} does not exist.")

    item = dict(route)
    aliases = _alias_rows(conn)
    stations = _unmapped_station_rows(conn)
    endpoints = []
    for key, kind in (
        (item["endpoint_a_key"], item["endpoint_a_kind"]),
        (item["endpoint_b_key"], item["endpoint_b_kind"]),
    ):
        endpoint = (
            _endpoint_location(conn, key, aliases, stations)
            if kind == "alias"
            else _raw_endpoint_location(conn, key)
        )
        endpoints.append(endpoint)

    endpoint_a, endpoint_b = endpoints
    route_line = None
    if endpoint_a["located"] and endpoint_b["located"]:
        route_line = {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [endpoint_a["longitude"], endpoint_a["latitude"]],
                    [endpoint_b["longitude"], endpoint_b["latitude"]],
                ],
            },
            "properties": {
                "route_id": route_id,
                "endpoint_a_name": endpoint_a["name"],
                "endpoint_b_name": endpoint_b["name"],
                "ride_count": item["ride_count"],
                "struck": 1 if item["struck"] else 0,
                "reason": item["reason"] or "",
            },
        }

    coordinates: list[tuple[float, float]] = []
    for endpoint in endpoints:
        if endpoint["located"]:
            coordinates.append((endpoint["latitude"], endpoint["longitude"]))
        if endpoint["kind"] == "alias":
            for member in endpoint["stations"]:
                if member["latitude"] is not None and member["longitude"] is not None:
                    coordinates.append((member["latitude"], member["longitude"]))

    bounds = frame_bounds([], coordinates) if coordinates else None

    unlocated = []
    for endpoint in endpoints:
        if not endpoint["located"]:
            unlocated.append(
                {
                    "name": endpoint["name"],
                    "kind": endpoint["kind"],
                    "station_raw": endpoint.get("station_raw"),
                    "geocode_error": endpoint.get("geocode_error"),
                }
            )
        elif endpoint["kind"] == "alias":
            for member in endpoint["stations"]:
                if member["latitude"] is None or member["longitude"] is None:
                    unlocated.append(
                        {
                            "name": member["station_raw"],
                            "kind": "alias_member",
                            "alias": endpoint["name"],
                            "geocode_error": member["geocode_error"],
                        }
                    )

    status = "Struck" if item["struck"] else "Active"
    caption = f"All-time rides: {item['ride_count']} · {status}"
    if item["reason"]:
        caption += f" · Reason: {item['reason']}"

    focus = {
        "kind": "route",
        "title": f"{endpoint_a['name']} ↔ {endpoint_b['name']}",
        "route_id": route_id,
        "ride_count": item["ride_count"],
        "struck": bool(item["struck"]),
        "reason": item["reason"],
        "endpoints": endpoints,
        "route_line": route_line,
        "frame_bounds": bounds,
        "located": bool(endpoint_a["located"] and endpoint_b["located"]),
        "unlocated": unlocated,
        "caption": caption,
    }
    return {
        "focus": focus,
        "bbox": list(cfg.bbox),
        "attribution": "Protomaps © OpenStreetMap contributors",
    }


def ensure_geo(db_path=None) -> sqlite3.Connection:
    conn = connect(db_path)
    init_db(conn)
    sync_station_locations(conn)
    conn.commit()
    return conn
