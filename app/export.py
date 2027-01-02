"""KML + GeoJSON exports of located stations and route lines.

Pure stdlib generation used by the ``GET /export.kml`` and
``GET /export.geojson`` endpoints, primarily for the simple app: placemarks
per located station (name, alias membership, ride count) and LineStrings per
route (active/struck, ride counts).
"""

from __future__ import annotations

import sqlite3
from xml.sax.saxutils import escape

STATION_SQL = """
    WITH ride_stations(station) AS (
        SELECT start_station_raw FROM rides WHERE start_station_raw IS NOT NULL
        UNION ALL
        SELECT end_station_raw FROM rides WHERE end_station_raw IS NOT NULL
    ),
    station_counts AS (
        SELECT station, COUNT(*) AS ride_count FROM ride_stations GROUP BY station
    )
    SELECT sl.station_raw, sl.latitude, sl.longitude, sl.source,
           sa.name AS alias_name, COALESCE(sc.ride_count, 0) AS ride_count
    FROM station_locations sl
    LEFT JOIN station_counts sc ON sc.station = sl.station_raw
    LEFT JOIN alias_stations ast ON ast.station_raw = sl.station_raw
    LEFT JOIN station_aliases sa ON sa.id = ast.alias_id
    WHERE sl.latitude IS NOT NULL AND sl.longitude IS NOT NULL
    ORDER BY sl.station_raw ASC
"""

ROUTE_SQL = """
    SELECT r.id, r.endpoint_a_key, r.endpoint_a_kind, r.endpoint_a_alias_id,
           r.endpoint_a_station_raw, r.endpoint_b_key, r.endpoint_b_kind,
           r.endpoint_b_alias_id, r.endpoint_b_station_raw,
           r.ride_count, r.first_seen, r.last_seen,
           COALESCE(rd.struck, 0) AS struck, rd.reason AS reason
    FROM routes r
    LEFT JOIN route_decisions rd ON rd.route_id = r.id
    WHERE r.ride_count > 0
    ORDER BY r.ride_count DESC, r.endpoint_a_key ASC
"""


def station_rows(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """Located stations with alias membership and total ride counts."""
    return [dict(row) for row in conn.execute(STATION_SQL).fetchall()]


def _alias_centroid(conn: sqlite3.Connection, alias_id: int) -> tuple[float, float] | None:
    """Mean latitude/longitude of the located members of one alias."""
    row = conn.execute(
        """
        SELECT AVG(sl.latitude) AS lat, AVG(sl.longitude) AS lon
        FROM station_locations sl
        JOIN alias_stations ast ON ast.station_raw = sl.station_raw
        WHERE ast.alias_id = ? AND sl.latitude IS NOT NULL AND sl.longitude IS NOT NULL
        """,
        (alias_id,),
    ).fetchone()
    if row["lat"] is None or row["lon"] is None:
        return None
    return float(row["lat"]), float(row["lon"])


def _endpoint_point(
    conn: sqlite3.Connection,
    kind: str,
    alias_id: int | None,
    station_raw: str | None,
    alias_name: str | None = None,
) -> tuple[str, float, float] | None:
    """Resolve one route endpoint to (label, latitude, longitude) or None."""
    if kind == "alias":
        point = _alias_centroid(conn, alias_id or 0)
        if point is None:
            return None
        return alias_name or f"alias {alias_id}", point[0], point[1]
    row = conn.execute(
        "SELECT latitude, longitude FROM station_locations WHERE station_raw = ?",
        (station_raw,),
    ).fetchone()
    if row is None or row["latitude"] is None or row["longitude"] is None:
        return None
    return station_raw or "", float(row["latitude"]), float(row["longitude"])


def route_rows(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """Routes with endpoint labels/coordinates, ride counts, and strike state.

    Routes missing a coordinate at either endpoint are skipped (an export the
    user cannot place on a map is not useful).
    """
    rows = []
    for row in conn.execute(ROUTE_SQL).fetchall():
        data = dict(row)
        point_a = _endpoint_point(
            conn, data["endpoint_a_kind"], data["endpoint_a_alias_id"],
            data["endpoint_a_station_raw"], data.get("endpoint_a_alias_name"),
        )
        point_b = _endpoint_point(
            conn, data["endpoint_b_kind"], data["endpoint_b_alias_id"],
            data["endpoint_b_station_raw"], data.get("endpoint_b_alias_name"),
        )
        if point_a is None or point_b is None:
            continue
        data["point_a"] = point_a
        data["point_b"] = point_b
        rows.append(data)
    return rows


def build_geojson(conn: sqlite3.Connection) -> dict[str, object]:
    """FeatureCollection of station Points and route LineStrings."""
    features: list[dict[str, object]] = []
    for station in station_rows(conn):
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [
                        round(float(station["longitude"]), 6),
                        round(float(station["latitude"]), 6),
                    ],
                },
                "properties": {
                    "kind": "station",
                    "name": station["station_raw"],
                    "alias": station["alias_name"],
                    "ride_count": int(station["ride_count"]),
                    "source": station["source"],
                },
            }
        )
    alias_names = {row["id"]: row["name"] for row in conn.execute(
        "SELECT id, name FROM station_aliases"
    ).fetchall()}
    for route in route_rows_with_alias_names(conn, alias_names):
        label_a, lat_a, lon_a = route["point_a"]
        label_b, lat_b, lon_b = route["point_b"]
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [round(float(lon_a), 6), round(float(lat_a), 6)],
                        [round(float(lon_b), 6), round(float(lat_b), 6)],
                    ],
                },
                "properties": {
                    "kind": "route",
                    "name": f"{label_a} – {label_b}",
                    "endpoint_a": label_a,
                    "endpoint_b": label_b,
                    "ride_count": int(route["ride_count"]),
                    "struck": bool(route["struck"]),
                    "reason": route["reason"],
                    "first_seen": route["first_seen"],
                    "last_seen": route["last_seen"],
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


def route_rows_with_alias_names(
    conn: sqlite3.Connection, alias_names: dict[int, str]
) -> list[dict[str, object]]:
    """``route_rows`` plus alias display names on endpoint labels."""
    rows = []
    for row in route_rows(conn):
        data = dict(row)
        for side, kind, alias_id in (
            ("a", data["endpoint_a_kind"], data["endpoint_a_alias_id"]),
            ("b", data["endpoint_b_kind"], data["endpoint_b_alias_id"]),
        ):
            if kind == "alias" and alias_id is not None:
                label, lat, lon = data[f"point_{side}"]
                data[f"point_{side}"] = (alias_names.get(int(alias_id), label), lat, lon)
        rows.append(data)
    return rows


def build_kml(conn: sqlite3.Connection) -> str:
    """Full KML document: station placemarks plus active/struck route lines."""
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        "<name>Bikeshare History</name>",
        "<Style id=\"route-active\">",
        "<LineStyle><color>ff00c8ff</color><width>3</width></LineStyle>",
        "</Style>",
        "<Style id=\"route-struck\">",
        "<LineStyle><color>ff9e9e9e</color><width>2</width></LineStyle>",
        "</Style>",
        "<Folder><name>Stations</name>",
    ]
    for station in station_rows(conn):
        description_lines = [
            f"Rides: {int(station['ride_count'])}",
            f"Source: {station['source']}",
        ]
        if station["alias_name"]:
            description_lines.insert(0, f"Group: {station['alias_name']}")
        description = escape("\n".join(description_lines))
        parts.append(
            f"<Placemark><name>{escape(str(station['station_raw']))}</name>"
            f"<description>{description}</description>"
            f"<Point><coordinates>{float(station['longitude'])},{float(station['latitude'])},0</coordinates></Point>"
            "</Placemark>"
        )
    parts.append("</Folder><Folder><name>Routes</name>")
    alias_names = {row["id"]: row["name"] for row in conn.execute(
        "SELECT id, name FROM station_aliases"
    ).fetchall()}
    for route in route_rows_with_alias_names(conn, alias_names):
        label_a, lat_a, lon_a = route["point_a"]
        label_b, lat_b, lon_b = route["point_b"]
        style_ref = "route-struck" if route["struck"] else "route-active"
        description_lines = [
            f"Rides: {int(route['ride_count'])}",
        ]
        if route["first_seen"]:
            description_lines.append(f"First seen: {route['first_seen']}")
        if route["last_seen"]:
            description_lines.append(f"Last seen: {route['last_seen']}")
        if route["struck"]:
            reason = route["reason"] or "no reason given"
            description_lines.append(f"Ignored: {reason}")
        description = escape("\n".join(description_lines))
        coords = (
            f"{float(lon_a)},{float(lat_a)},0 {float(lon_b)},{float(lat_b)},0"
        )
        parts.append(
            f"<Placemark><name>{escape(f'{label_a} – {label_b}')}</name>"
            f"<styleUrl>#{style_ref}</styleUrl>"
            f"<description>{description}</description>"
            f"<LineString><tessellate>1</tessellate><coordinates>{coords}</coordinates></LineString>"
            "</Placemark>"
        )
    parts.append("</Folder></Document></kml>")
    return "\n".join(parts)
