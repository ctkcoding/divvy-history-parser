"""Tests for the KML/GeoJSON export module against a seeded database."""

import json
import xml.etree.ElementTree as ET

from app import export

KML_NS = "{http://www.opengis.net/kml/2.2}"


def seed(conn):
    conn.execute(
        "INSERT INTO imports (filename, html_hash, complete_count) "
        "VALUES ('f.html', 'hash-1', 2)"
    )
    conn.execute(
        "INSERT INTO rides (import_id, date_raw, start_station_raw, end_station_raw,"
        " details_status, dedup_key) VALUES (1, 'Mar 3, 2024', 'A St & 1 St',"
        " 'B St & 2 St', 'complete', 'key-1')"
    )
    conn.execute(
        "INSERT INTO rides (import_id, date_raw, start_station_raw, end_station_raw,"
        " details_status, dedup_key) VALUES (1, 'Mar 4, 2024', 'A St & 1 St',"
        " 'B St & 2 St', 'complete', 'key-2')"
    )
    conn.execute(
        "INSERT INTO station_locations (station_raw, latitude, longitude, source) "
        "VALUES ('A St & 1 St', 41.9, -87.6, 'system_snapshot')"
    )
    conn.execute(
        "INSERT INTO station_locations (station_raw, latitude, longitude, source) "
        "VALUES ('B St & 2 St', 41.8, -87.7, 'photon')"
    )
    conn.execute(
        "INSERT INTO station_locations (station_raw, latitude, longitude, source) "
        "VALUES ('C St & 3 St', NULL, NULL, 'unlocated')"
    )
    conn.execute("INSERT INTO station_aliases (name) VALUES ('home')")
    conn.execute(
        "INSERT INTO alias_stations (alias_id, station_raw) VALUES (1, 'A St & 1 St')"
    )
    conn.execute(
        """
        INSERT INTO routes (
            endpoint_a_key, endpoint_a_kind, endpoint_a_station_raw,
            endpoint_b_key, endpoint_b_kind, endpoint_b_station_raw,
            ride_count, first_seen, last_seen
        ) VALUES (
            'station:A St & 1 St', 'station', 'A St & 1 St',
            'station:B St & 2 St', 'station', 'B St & 2 St',
            2, '2024-03-03 09:15', '2024-03-04 09:20'
        )
        """
    )
    conn.execute(
        "INSERT INTO route_decisions (route_id, struck, reason) "
        "VALUES (1, 1, 'stopped riding this one')"
    )
    conn.commit()


def station_names(kml_root):
    names = []
    for placemark in kml_root.iter(f"{KML_NS}Placemark"):
        name = placemark.find(f"{KML_NS}name")
        if name is not None and placemark.find(f"{KML_NS}Point") is not None:
            names.append(name.text)
    return names


def test_station_rows_counts_and_alias(memory_db):
    seed(memory_db)
    rows = export.station_rows(memory_db)
    assert [row["station_raw"] for row in rows] == ["A St & 1 St", "B St & 2 St"]
    # Two rides start at A; both end at B — each station is used twice.
    assert rows[0]["ride_count"] == 2
    assert rows[1]["ride_count"] == 2
    assert rows[0]["alias_name"] == "home"
    assert rows[1]["source"] == "photon"


def test_kml_placemarks_and_struck_route(memory_db):
    seed(memory_db)
    root = ET.fromstring(export.build_kml(memory_db))
    names = station_names(root)
    assert names == ["A St & 1 St", "B St & 2 St"]

    route_placemarks = [
        placemark
        for placemark in root.iter(f"{KML_NS}Placemark")
        if placemark.find(f"{KML_NS}LineString") is not None
    ]
    assert len(route_placemarks) == 1
    route = route_placemarks[0]
    assert route.find(f"{KML_NS}styleUrl").text == "#route-struck"
    coords = route.find(f"{KML_NS}LineString/{KML_NS}coordinates").text
    assert coords == "-87.6,41.9,0 -87.7,41.8,0"
    description = route.find(f"{KML_NS}description").text
    assert "stopped riding this one" in description


def test_kml_alias_route_uses_centroid_and_active_style(memory_db):
    seed(memory_db)
    memory_db.execute(
        """
        INSERT INTO routes (
            endpoint_a_key, endpoint_a_kind, endpoint_a_alias_id,
            endpoint_b_key, endpoint_b_kind, endpoint_b_station_raw,
            ride_count, first_seen, last_seen
        ) VALUES (
            'alias:1', 'alias', 1,
            'station:B St & 2 St', 'station', 'B St & 2 St',
            1, '2024-03-03 09:15', NULL
        )
        """
    )
    memory_db.commit()
    root = ET.fromstring(export.build_kml(memory_db))
    routes = [
        placemark
        for placemark in root.iter(f"{KML_NS}Placemark")
        if placemark.find(f"{KML_NS}LineString") is not None
    ]
    alias_route = next(
        route
        for route in routes
        if route.find(f"{KML_NS}name").text == "home – B St & 2 St"
    )
    assert alias_route.find(f"{KML_NS}styleUrl").text == "#route-active"
    coords = alias_route.find(f"{KML_NS}LineString/{KML_NS}coordinates").text
    assert coords.startswith("-87.6,41.9,0 ")


def test_geojson_features(memory_db):
    seed(memory_db)
    data = export.build_geojson(memory_db)
    assert data["type"] == "FeatureCollection"
    kinds = [feature["properties"]["kind"] for feature in data["features"]]
    assert kinds.count("station") == 2
    assert kinds.count("route") == 1

    station = next(
        feature
        for feature in data["features"]
        if feature["properties"]["kind"] == "station"
        and feature["properties"]["name"] == "A St & 1 St"
    )
    assert station["geometry"] == {"type": "Point", "coordinates": [-87.6, 41.9]}
    assert station["properties"]["alias"] == "home"
    assert station["properties"]["ride_count"] == 2

    route = next(
        feature
        for feature in data["features"]
        if feature["properties"]["kind"] == "route"
    )
    assert route["geometry"]["type"] == "LineString"
    assert route["properties"]["struck"] is True
    assert route["properties"]["reason"] == "stopped riding this one"
    assert route["properties"]["name"] == "A St & 1 St – B St & 2 St"


def test_unlocated_stations_are_excluded(memory_db):
    seed(memory_db)
    rows = export.station_rows(memory_db)
    assert "C St & 3 St" not in {row["station_raw"] for row in rows}
