"""Tests for simple (packaged) mode wiring in app/server.py.

The module reads BIKESHARE_SIMPLE_MODE at import time, so these tests reload
the server module with the env var set, then restore full mode afterwards.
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
    monkeypatch.setenv("BIKESHARE_SIMPLE_MODE", "1")
    monkeypatch.setenv("BIKESHARE_DB_PATH", str(tmp_path / "divvy.db"))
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
    assert data["app"] == "bikeshare-history"
    assert data["mode"] == "simple"


def test_legacy_divvy_env_vars_still_work(monkeypatch, tmp_path):
    monkeypatch.delenv("BIKESHARE_SIMPLE_MODE", raising=False)
    monkeypatch.delenv("BIKESHARE_DB_PATH", raising=False)
    monkeypatch.setenv("DIVVY_SIMPLE_MODE", "1")
    monkeypatch.setenv("DIVVY_DB_PATH", str(tmp_path / "divvy.db"))
    module = importlib.reload(server_module)
    try:
        assert module.SIMPLE_MODE is True
        assert module.DB_PATH == str(tmp_path / "divvy.db")
        response = module.app.test_client().get("/version")
        assert json.loads(response.data)["app"] == "bikeshare-history"
    finally:
        monkeypatch.undo()
        importlib.reload(server_module)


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
    # First visit: one dismissible card explains the four-step flow.
    home = simple_client.get("/").data
    assert b'class="card intro-card"' in home
    assert b"Repair ride cards that didn" in home
    assert b"locate any station names that still need coordinates" in home
    assert b"Cost" in home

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

    page = simple_client.get("/fix").data
    assert b'id="stations"' in page
    assert b"2 station names needing locations" in page
    assert b"0 of 2 station names are located so far" in page
    assert b"Resolve all remaining" in page
    assert b"Look up location" in page
    assert b"self-hosted Photon" not in page
    assert b'data-geocoder-local="0"' in page
    assert b"wizard-note" not in page
    assert b'class="card station-banner"' not in page

    explore_page = simple_client.get("/explore").data
    assert b'class="card status-strip"' in explore_page
    assert b"2 station names needing locations" in explore_page
    assert b'href="/fix"' in explore_page
    assert b"stations.js" not in explore_page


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
    assert "/geocode/pack/download" in rules
    assert "/fix/geocoder/retry" not in rules
    assert "/patterns" not in rules
    assert "/review" not in rules


def test_offline_pack_download_card_and_route(simple_server, simple_client, monkeypatch, tmp_path):
    page = simple_client.get("/fix").data
    assert b'id="offline-pack-card"' in page
    assert b'id="geocode-pack-download-form"' in page
    assert b"Download offline locations for Chicago" in page
    assert b"OpenStreetMap contributors" in page

    downloaded = tmp_path / "chicago.ogp"
    downloaded.write_bytes(b"pack")
    calls = []

    def fake_download(city_key):
        calls.append(city_key)
        return downloaded

    monkeypatch.setattr(simple_server.open_geocode, "download_pack", fake_download)
    response = simple_client.post(
        "/geocode/pack/download", data={"ajax": "1", "city": "chicago"}
    )
    assert response.status_code == 200
    payload = json.loads(response.data)
    assert payload["ok"] is True
    assert payload["city"] == "chicago"
    assert payload["size"] == 4
    assert "Chicago" in payload["message"]
    assert calls == ["chicago"]

    # Invalid city falls back to the active city.
    response = simple_client.post(
        "/geocode/pack/download", data={"ajax": "1", "city": "bogus"}
    )
    assert response.status_code == 200
    assert calls == ["chicago", "chicago"]

    def fail_download(city_key):
        raise simple_server.photon.PhotonError("download failed")

    monkeypatch.setattr(simple_server.open_geocode, "download_pack", fail_download)
    response = simple_client.post(
        "/geocode/pack/download", data={"ajax": "1", "city": "chicago"}
    )
    assert response.status_code == 502
    payload = json.loads(response.data)
    assert payload == {"ok": False, "error": "download failed"}

    # Native (no-JS) form fallback flashes and redirects back to the stations view.
    response = simple_client.post(
        "/geocode/pack/download",
        data={"city": "chicago"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert "/fix" in response.headers["Location"]
    assert "#stations" in response.headers["Location"]


def test_offline_pack_installed_ui_copy(simple_server, simple_client):
    class FakeLocalGeocoder:
        def local_available(self, city):
            return city == "chicago"

        def status(self):
            return {"running": True, "healthy": True}

    simple_server.set_geocoder(FakeLocalGeocoder())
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
    page = simple_client.get("/fix").data
    assert b"Offline \xe2\x9c\x93" in page
    assert b"Offline locations for Chicago are installed" in page
    assert b'id="geocode-pack-download-form"' not in page
    assert b'data-geocoder-local="1"' in page
    assert b"downloaded offline location data for Chicago first" in page
    assert b"online fallback" in page


def test_delayed_exit_cleans_up_geocoder(simple_server, monkeypatch):
    class FakeGeocoder:
        def __init__(self):
            self.cleaned = False

        def cleanup(self):
            self.cleaned = True

    fake = FakeGeocoder()
    simple_server.set_geocoder(fake)
    exited = []
    monkeypatch.setattr(simple_server.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(simple_server.os, "_exit", lambda code: exited.append(code))
    simple_server._delayed_exit()
    assert fake.cleaned is True
    assert exited == [0]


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
    # hint; Fix data still owns the location UI in that case.
    simple_server.PMTILES_PATH = str(tmp_path / "missing.pmtiles")
    page = simple_client.get("/explore").data
    assert b"doesn't include the bundled map tiles" in page
    assert b'id="map-card"' not in page
    assert b'href="/fix"' in page
    assert b"Stations to map" not in page

    fix_page = simple_client.get("/fix").data
    assert b'id="manual-map-notice"' in fix_page
    assert b'data-simple-mode="1"' in fix_page
    assert b"Enable the map backend" not in fix_page


def test_full_mode_keeps_patterns_and_review():
    # After the fixture restores full mode, the hidden pages stay reachable.
    assert "patterns_page" in server_module.app.view_functions
    assert "review_page" in server_module.app.view_functions
    rules = {rule.rule for rule in server_module.app.url_map.iter_rules()}
    assert "/patterns" in rules
    assert "/review" in rules
    assert "quit_app" not in server_module.app.view_functions
