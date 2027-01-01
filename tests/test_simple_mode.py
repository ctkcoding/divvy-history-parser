"""Tests for simple (packaged) mode wiring in app/server.py.

The module reads DIVVY_SIMPLE_MODE at import time, so these tests reload the
server module with the env var set, then restore full mode afterwards.
"""

import importlib
import io
import json
import sqlite3
from pathlib import Path

import pytest

from app import server as server_module
from app.geocoder import RemoteGeocoder
from tests.helpers import load_fixture


@pytest.fixture
def simple_server(monkeypatch, tmp_path):
    monkeypatch.setenv("DIVVY_SIMPLE_MODE", "1")
    monkeypatch.setenv("DIVVY_DB_PATH", str(tmp_path / "divvy.db"))
    module = importlib.reload(server_module)
    module.set_geocoder(RemoteGeocoder())
    yield module
    monkeypatch.undo()
    importlib.reload(server_module)


@pytest.fixture
def simple_client(simple_server):
    return simple_server.app.test_client()


def test_version_endpoint_marks_simple_mode(simple_client):
    response = simple_client.get("/version")
    assert response.status_code == 200
    data = json.loads(response.data)
    assert data["app"] == "divvy-history"
    assert data["mode"] == "simple"


def test_patterns_and_review_are_absent(simple_client):
    assert simple_client.get("/patterns").status_code == 404
    assert simple_client.get("/review").status_code == 404


def test_wizard_and_export_work_in_simple_mode(simple_client):
    assert simple_client.get("/").status_code == 200
    assert simple_client.get("/explore").status_code == 200
    kml = simple_client.get("/export.kml")
    assert kml.status_code == 200
    assert b"<kml" in kml.data
    geojson = simple_client.get("/export.geojson")
    assert geojson.status_code == 200
    assert json.loads(geojson.data)["type"] == "FeatureCollection"


def test_upload_fixture_then_export(simple_server, simple_client):
    response = simple_client.post(
        "/upload",
        data={
            "file": (
                io.BytesIO(load_fixture("complete.html").encode("utf-8")),
                "complete.html",
            )
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Imported" in response.data

    # The fixture's station names are synthetic (not in the Divvy snapshot),
    # so seed coordinates manually to give the export something to place.
    conn = sqlite3.connect(simple_server.DB_PATH)
    try:
        conn.execute(
            "INSERT INTO station_locations (station_raw, latitude, longitude, source) "
            "VALUES ('Example Ave & Sample St', 41.9, -87.6, 'manual')"
        )
        conn.execute(
            "INSERT INTO station_locations (station_raw, latitude, longitude, source) "
            "VALUES ('Test Rd & Demo Blvd', 41.8, -87.7, 'manual')"
        )
        conn.commit()
    finally:
        conn.close()

    kml = simple_client.get("/export.kml")
    assert b"Placemark" in kml.data


def test_simple_mode_station_walkthrough_copy(simple_server, simple_client):
    # First visit: the intro modal and the start-here checklist both mention
    # the Stations-to-map step.
    home = simple_client.get("/").data
    assert b"walks you through giving every station name a location" in home
    assert b"fix any station names that still need a location" in home

    # Upload a capture whose synthetic station names resolve to nothing.
    response = simple_client.post(
        "/upload",
        data={
            "file": (
                io.BytesIO(load_fixture("complete.html").encode("utf-8")),
                "complete.html",
            )
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Imported" in response.data

    page = simple_client.get("/explore?view=stations").data
    assert b'class="card station-banner"' in page
    assert b"2 station names still need a location" in page
    assert b"0 of 2 station names are located so far" in page
    assert b"Look up all remaining" in page
    assert b"Look up location" in page
    assert b"self-hosted Photon" not in page
    assert b'class="hint wizard-note"' in page
    assert b"2 station names still unmapped" in page
    assert b"Stations to map (2)" in page


def test_simple_copy_and_no_photon_instantiation(simple_server, simple_client):
    page = simple_client.get("/explore?view=aliases").data
    assert b"Station groups" in page
    assert b"Load map backend" not in page

    # The default PhotonManager must never be built in simple mode.
    assert isinstance(simple_server.PHOTON_MANAGER, RemoteGeocoder)
    simple_client.get("/explore")
    assert isinstance(simple_server.PHOTON_MANAGER, RemoteGeocoder)


def test_simple_map_ignores_stale_disabled_setting(simple_server, simple_client):
    # The simple app has no map-backend toggle: bundled tiles must load even
    # when an old DB still carries map_enabled=0 (the bug that showed the
    # misleading "enable the map backend" copy with no toggle to click).
    simple_server.PMTILES_PATH = str(
        Path(__file__).resolve().parents[1]
        / "app"
        / "data"
        / "simple"
        / "chicago_simple.pmtiles"
    )
    assert simple_client.get("/").status_code == 200
    conn = sqlite3.connect(simple_server.DB_PATH)
    try:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('map_enabled', '0') "
            "ON CONFLICT(key) DO UPDATE SET value = '0'"
        )
        conn.commit()
    finally:
        conn.close()

    page = simple_client.get("/explore").data
    assert b'id="map-card"' in page
    assert b'id="map"' in page
    assert b'map.js' in page
    assert b'id="map-toast"' in page
    assert b'data-simple-mode="1"' in page
    assert b'data-min-zoom="11"' in page
    assert b"Map assets are skipped" not in page
    assert b"Enable the map backend" not in page
    assert b"Load map backend" not in page


def test_map_toggle_is_inert(simple_server, simple_client):
    # Touch the app first so the database file is initialized.
    assert simple_client.get("/").status_code == 200
    response = simple_client.post("/map/toggle", data={"map_enabled": "1"})
    assert response.status_code == 302
    conn = sqlite3.connect(simple_server.DB_PATH)
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'map_enabled'"
        ).fetchone()
    finally:
        conn.close()
    assert row is None


def test_simple_only_routes_registered(simple_server):
    rules = {rule.rule for rule in simple_server.app.url_map.iter_rules()}
    assert "/version" in rules
    assert "/export.kml" in rules
    assert "/export.geojson" in rules
    assert "/data/open" in rules
    assert "/quit" in rules
    assert "/patterns" not in rules
    assert "/review" not in rules


def test_data_open_uses_launcher(monkeypatch, simple_server):
    calls = []

    class FakePopen:
        def __init__(self, command):
            calls.append(command)

    monkeypatch.setattr(simple_server, "subprocess", type("S", (), {"Popen": FakePopen}))
    client = simple_server.app.test_client()
    response = client.post("/data/open", follow_redirects=False)
    assert response.status_code == 302
    assert len(calls) == 1


def test_explore_without_tiles_shows_hint_card(simple_server, simple_client, tmp_path):
    # A build without the bundled tile archive swaps the map card for a short
    # hint; the Stations to map tab owns the location UI in that case.
    simple_server.PMTILES_PATH = str(tmp_path / "missing.pmtiles")
    page = simple_client.get("/explore").data
    assert b"include the bundled map tiles" in page
    assert b'id="map-card"' not in page
    assert b'href="/explore?view=stations"' in page
    assert b"Stations to map" in page

    stations = simple_client.get("/explore?view=stations").data
    assert b'id="manual-map-notice"' in stations
    assert b'data-simple-mode="1"' in stations
    assert b"Enable the map backend" not in stations


def test_full_mode_keeps_patterns_and_review():
    # After the fixture restores full mode, the hidden pages stay reachable.
    assert "patterns_page" in server_module.app.view_functions
    assert "review_page" in server_module.app.view_functions
    rules = {rule.rule for rule in server_module.app.url_map.iter_rules()}
    assert "/patterns" in rules
    assert "/review" in rules
    assert "quit_app" not in server_module.app.view_functions
