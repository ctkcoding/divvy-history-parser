import io
from pathlib import Path
from urllib.parse import quote

import pytest

from app import db, server
from tests.helpers import load_fixture


FIXTURE_PMTILES = Path(__file__).resolve().parent / "fixtures" / "chicago_test.pmtiles"


class FakeManager:
    """Test double for PhotonManager; records lifecycle and proxy calls."""

    def __init__(self, proxy_result=None):
        self.calls = []
        self.running = False
        self.error = None
        self.proxy_result = proxy_result or {"features": []}

    def start(self):
        self.calls.append("start")
        self.running = True
        return {"running": True, "healthy": True, "pid": 1234, "error": None}

    def stop(self):
        self.calls.append("stop")
        self.running = False
        return {"running": False, "healthy": False, "pid": None, "error": None}

    def status(self):
        return {"running": self.running, "healthy": self.running, "pid": 1234}

    def proxy(self, endpoint, params=None):
        self.calls.append((endpoint, params or {}))
        return self.proxy_result


def photon_feature(longitude, latitude):
    return {
        "features": [
            {
                "geometry": {"type": "Point", "coordinates": [longitude, latitude]},
                "properties": {"name": "test"},
            }
        ]
    }


@pytest.fixture
def map_client():
    db_path = Path(__file__).resolve().parent / "tmp" / "map_server_test.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    original_db_path = server.DB_PATH
    original_pmtiles_path = server.PMTILES_PATH
    original_manager = server.PHOTON_MANAGER

    server.DB_PATH = str(db_path)
    server.PMTILES_PATH = str(FIXTURE_PMTILES)
    fake_manager = FakeManager(proxy_result=photon_feature(-87.65, 41.88))
    server.PHOTON_MANAGER = fake_manager
    client = server.app.test_client()

    yield client, fake_manager

    server.DB_PATH = original_db_path
    server.PMTILES_PATH = original_pmtiles_path
    server.PHOTON_MANAGER = original_manager
    if db_path.exists():
        db_path.unlink()


def upload(client, fixture_name):
    return client.post(
        "/upload",
        data={"file": (io.BytesIO(load_fixture(fixture_name).encode("utf-8")), fixture_name)},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def setup_one_direction(client):
    upload(client, "one_direction.html")
    client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    conn.close()

    client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    return home_id


def setup_home_work(client):
    upload(client, "routes.html")
    client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute(
        "SELECT id FROM station_aliases WHERE name = 'home'"
    ).fetchone()[0]
    work_id = conn.execute(
        "SELECT id FROM station_aliases WHERE name = 'work'"
    ).fetchone()[0]
    conn.close()

    client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )
    return home_id, work_id


def make_unlocated_endpoint(client):
    setup_one_direction(client)

    conn = db.connect(server.DB_PATH)
    conn.execute(
        """
        UPDATE rides
        SET end_station_raw = '1234 N Clark St'
        WHERE id = (
            SELECT id FROM rides
            WHERE end_station_raw IS NOT NULL
            LIMIT 1
        )
        """
    )
    conn.commit()
    conn.close()


def test_explore_disabled_map_skips_assets_and_shows_attribution(map_client):
    client, fake_manager = map_client
    response = client.get("/explore")
    assert response.status_code == 200
    assert b"Protomaps \xc2\xa9 OpenStreetMap contributors" in response.data
    assert b"vendor/map/maplibre-gl.css" not in response.data
    assert b"vendor/map/maplibre-gl.js" not in response.data
    assert b"vendor/map/pmtiles.js" not in response.data
    assert b"Map assets are skipped" in response.data
    # map.js is gated behind the backend toggle like the other map assets.
    assert b"map.js" not in response.data
    assert fake_manager.calls == ["stop"]


def test_hidden_pages_render_stepper_without_wizard_bar(map_client):
    client, _fake_manager = map_client
    # Hidden feature pages keep the stepper but render no wizard bar...
    response = client.get("/patterns")
    assert response.status_code == 200
    assert b'class="stepper"' in response.data
    assert b'class="wizard-bar"' not in response.data
    # ...and the old standalone pages redirect into the wizard.
    shim = client.get("/map")
    assert shim.status_code == 302
    assert shim.headers["Location"].endswith("/explore#map-card")


def test_map_toggle_enable_starts_backend_and_loads_assets(map_client):
    client, fake_manager = map_client
    response = client.post(
        "/map/toggle", data={"map_enabled": "1"}, follow_redirects=True
    )
    assert response.status_code == 200
    assert "start" in fake_manager.calls
    assert b"vendor/map/maplibre-gl.css" in response.data
    assert b"vendor/map/maplibre-gl.js" in response.data
    assert b"vendor/map/pmtiles.js" in response.data
    assert b"map.js" in response.data
    assert b"Protomaps \xc2\xa9 OpenStreetMap contributors" in response.data
    assert b"running and healthy" in response.data

    conn = db.connect(server.DB_PATH)
    assert db.get_setting(conn, server.MAP_ENABLED_KEY, "0") == "1"
    conn.close()


def test_map_toggle_disable_stops_backend(map_client):
    client, fake_manager = map_client
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    fake_manager.calls = []
    response = client.post("/map/toggle", data={}, follow_redirects=True)
    assert response.status_code == 200
    assert fake_manager.calls
    assert all(call == "stop" for call in fake_manager.calls)

    conn = db.connect(server.DB_PATH)
    assert db.get_setting(conn, server.MAP_ENABLED_KEY, "0") == "0"
    conn.close()


def test_map_backend_lifecycle_json(map_client):
    client, fake_manager = map_client
    started = client.post("/map/backend/start")
    assert started.status_code == 200
    assert started.get_json()["running"] is True
    stopped = client.post("/map/backend/stop")
    assert stopped.status_code == 200
    assert stopped.get_json()["running"] is False
    status = client.get("/map/backend/status")
    assert status.status_code == 200
    assert "pid" in status.get_json()


def test_pmtiles_range_request_returns_partial_content(map_client):
    client, _ = map_client
    full = client.get("/map/tiles/chicago.pmtiles")
    assert full.status_code == 200
    assert full.mimetype == "application/vnd.pmtiles"

    ranged = client.get(
        "/map/tiles/chicago.pmtiles", headers={"Range": "bytes=0-99"}
    )
    assert ranged.status_code == 206
    assert len(ranged.data) == 100
    assert ranged.headers["Content-Range"] == "bytes 0-99/{}".format(
        FIXTURE_PMTILES.stat().st_size
    )


def test_map_data_endpoint_filters_and_direction_counts(map_client):
    client, _ = map_client
    home_id = setup_one_direction(client)
    endpoint_key = f"alias:{home_id}"

    starts = client.get(
        f"/map/data.json?route_mode=alias&endpoint_key={quote(endpoint_key, safe='')}&endpoint=start"
    )
    assert starts.status_code == 200
    assert starts.get_json()["routes"] == []

    ends = client.get(
        f"/map/data.json?route_mode=alias&endpoint_key={quote(endpoint_key, safe='')}&endpoint=end"
    )
    payload = ends.get_json()
    assert len(payload["routes"]) == 1
    route = payload["routes"][0]
    assert route["ride_count"] == 1
    assert route["start_count"] == 0
    assert route["end_count"] == 1
    assert route["struck"] == 0
    assert payload["attribution"] == "Protomaps © OpenStreetMap contributors"

    both = client.get(
        f"/map/data.json?route_mode=alias&endpoint_key={quote(endpoint_key, safe='')}&endpoint=both"
    )
    payload = both.get_json()
    assert len(payload["routes"]) == 1
    assert payload["routes"][0]["end_count"] == 1


def test_map_data_flags_struck_routes(map_client):
    client, _ = map_client
    home_id = setup_one_direction(client)

    conn = db.connect(server.DB_PATH)
    route_id = conn.execute("SELECT id FROM routes LIMIT 1").fetchone()[0]
    conn.close()
    client.post(
        f"/review/{route_id}/strike",
        data={"reason": "test"},
        follow_redirects=True,
    )

    payload = client.get(
        f"/map/data.json?route_mode=alias&endpoint_key=alias:{home_id}&endpoint=both"
    ).get_json()
    assert payload["routes"][0]["struck"] == 1
    assert payload["routes"][0]["reason"] == "test"


def test_explore_station_mode_defaults_and_picker_offers_aliases(map_client):
    client, fake_manager = map_client
    setup_home_work(client)
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    response = client.get("/explore?route_mode=station")
    assert response.status_code == 200
    assert b"Actual station routes" in response.data
    assert b'data-route-mode="station"' in response.data
    assert b'<option value="station" selected>' in response.data
    # The unified picker offers aliases (plus unmapped stations); the Rides
    # sub-view still shows the raw station names with alias badges.
    assert b'data-endpoint-key="alias:' in response.data
    assert b"home" in response.data
    assert b"work" in response.data
    assert b"Halsted St &amp; 63rd St" in response.data
    assert b"Halsted St &amp; 69th St" in response.data


def test_explore_defaults_to_station_mode_and_offers_fullscreen(map_client):
    client, fake_manager = map_client
    setup_home_work(client)
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)

    response = client.get("/explore")
    assert response.status_code == 200
    assert b'data-route-mode="station"' in response.data
    assert b'<option value="station" selected>' in response.data
    assert b'id="map-fullscreen"' in response.data
    assert b"Actual station routes" in response.data

    payload = client.get("/map/data.json").get_json()
    assert payload["route_mode"] == "station"
    assert all(route["endpoint_a_location"]["kind"] == "station" for route in payload["routes"])


def test_explore_disabled_map_skips_fullscreen_control(map_client):
    client, _ = map_client
    response = client.get("/explore")
    assert response.status_code == 200
    assert b'id="map-fullscreen"' not in response.data


def test_map_data_station_mode_groups_raw_stations(map_client):
    client, _ = map_client
    setup_home_work(client)
    payload = client.get("/map/data.json?route_mode=station").get_json()
    assert payload["route_mode"] == "station"
    assert len(payload["routes"]) == 2
    assert all(route["endpoint_a_location"]["kind"] == "station" for route in payload["routes"])
    assert all(route["located"] for route in payload["routes"])
    assert all(option["kind"] == "station" for option in payload["endpoint_options"])
    assert all(option["mapped"] for option in payload["endpoint_options"])


def test_map_data_station_mode_endpoint_filter(map_client):
    client, _ = map_client
    setup_one_direction(client)
    station_key = quote("station:Halsted St & 63rd St", safe="")

    starts = client.get(
        f"/map/data.json?route_mode=station&endpoint_key={station_key}&endpoint=start"
    )
    assert starts.status_code == 200
    assert starts.get_json()["routes"] == []

    ends = client.get(
        f"/map/data.json?route_mode=station&endpoint_key={station_key}&endpoint=end"
    )
    assert ends.status_code == 200
    payload = ends.get_json()
    assert len(payload["routes"]) == 1
    route = payload["routes"][0]
    assert route["endpoint_a_name"] == "Halsted St & 63rd St"
    assert route["endpoint_b_name"] == "Halsted St & 69th St"
    assert route["start_count"] == 0
    assert route["end_count"] == 1


def test_map_data_rejects_invalid_route_mode_and_incompatible_endpoint(map_client):
    client, _ = map_client
    setup_one_direction(client)
    invalid = client.get("/map/data.json?route_mode=centroid")
    assert invalid.status_code == 400
    assert "route_mode" in invalid.get_json()["error"]

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute(
        "SELECT id FROM station_aliases WHERE name = 'home'"
    ).fetchone()[0]
    conn.close()

    alias_key = quote(f"alias:{home_id}", safe="")
    incompatible = client.get(
        f"/map/data.json?route_mode=station&endpoint_key={alias_key}&endpoint=both"
    )
    assert incompatible.status_code == 400
    assert "station endpoint key" in incompatible.get_json()["error"]


def test_explore_map_ignores_incompatible_endpoint_key(map_client):
    client, _ = map_client
    home_id = setup_one_direction(client)
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    # An alias key in station mode is kept for the Routes view but dropped
    # from the map canvas data attributes (no /map/data.json error).
    response = client.get(f"/explore?route_mode=station&endpoint_key=alias:{home_id}")
    assert response.status_code == 200
    assert b'data-endpoint-key=""' in response.data
    assert b'data-endpoint=""' in response.data
    # The Routes sub-view still honors the alias filter.
    routes_response = client.get(f"/explore?view=routes&route_mode=station&endpoint_key=alias:{home_id}")
    assert routes_response.status_code == 200
    assert b"Endpoint rides" in routes_response.data


def test_map_geocode_caches_photon_coordinates(map_client):
    client, fake_manager = map_client
    response = client.post("/map/geocode", data={"station_raw": "1234 N Clark St"})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["station_raw"] == "1234 N Clark St"
    assert payload["location"]["source"] == "photon"
    assert payload["location"]["latitude"] == 41.88
    assert payload["location"]["longitude"] == -87.65
    assert fake_manager.calls[0] == "start"
    assert [call[0] for call in fake_manager.calls[1:]] == ["api"]

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, latitude FROM station_locations WHERE station_raw = ?",
        ("1234 N Clark St",),
    ).fetchone()
    conn.close()
    assert row["source"] == "photon"
    assert row["latitude"] == 41.88


def test_map_geocode_lazy_start_only_when_backend_stopped(map_client):
    client, fake_manager = map_client
    fake_manager.start()
    fake_manager.calls = []
    response = client.post("/map/geocode", data={"station_raw": "1234 N Clark St"})
    assert response.status_code == 200
    assert [call[0] for call in fake_manager.calls] == ["api"]


def test_map_geocode_failure_becomes_unlocated(map_client):
    client, fake_manager = map_client
    fake_manager.proxy_result = {"features": []}
    response = client.post("/map/geocode", data={"station_raw": "1234 N Clark St"})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["location"]["source"] == "unlocated"
    assert payload["location"]["latitude"] is None
    assert "No Chicago address match" in payload["location"]["geocode_error"]
    assert fake_manager.calls[0] == "start"
    assert [call[0] for call in fake_manager.calls[1:]] == ["api", "structured"]

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source FROM station_locations WHERE station_raw = ?",
        ("1234 N Clark St",),
    ).fetchone()
    conn.close()
    assert row["source"] == "unlocated"


def test_station_manual_override(map_client):
    client, _ = map_client
    station_raw = "1234 N Clark St"
    response = client.post(
        "/stations/{}/location".format(quote(station_raw, safe="")),
        data={"latitude": "41.88", "longitude": "-87.63"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Saved manual location" in response.data

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, latitude, longitude FROM station_locations WHERE station_raw = ?",
        (station_raw,),
    ).fetchone()
    conn.close()
    assert row["source"] == "manual"
    assert row["latitude"] == 41.88
    assert row["longitude"] == -87.63


def test_station_manual_override_rejects_bad_bounds(map_client):
    client, _ = map_client
    response = client.post(
        "/stations/{}/location".format(quote("1234 N Clark St", safe="")),
        data={"latitude": "95", "longitude": "-87.63"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Latitude must be between -90 and 90" in response.data


def test_station_lookup_commits_photon_location_for_maps(map_client):
    client, fake_manager = map_client
    make_unlocated_endpoint(client)
    # Setup redirects land on /explore, which runs the Photon lifecycle;
    # reset the log so the lookup's own calls are asserted in isolation.
    fake_manager.calls = []
    station_raw = "1234 N Clark St"
    response = client.post(
        "/stations/{}/location/lookup".format(quote(station_raw, safe="")),
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Saved Photon lookup" in response.data
    assert fake_manager.calls[0] == "start"
    assert fake_manager.calls[1][0] == "api"

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, latitude, longitude, geocode_error FROM station_locations WHERE station_raw = ?",
        (station_raw,),
    ).fetchone()
    conn.close()
    assert row["source"] == "photon"
    assert row["latitude"] == 41.88
    assert row["longitude"] == -87.65
    assert row["geocode_error"] is None

    payload = client.get("/map/data.json?route_mode=station").get_json()
    station = next(
        item for item in payload["stations"] if item["station_raw"] == station_raw
    )
    assert station["latitude"] == 41.88
    assert station["longitude"] == -87.65
    assert station["source"] == "photon"


def test_station_lookup_failure_commits_unlocated_error(map_client):
    client, fake_manager = map_client
    fake_manager.proxy_result = {"features": []}
    make_unlocated_endpoint(client)
    fake_manager.calls = []
    station_raw = "1234 N Clark St"
    response = client.post(
        "/stations/{}/location/lookup".format(quote(station_raw, safe="")),
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Photon lookup failed" in response.data
    assert fake_manager.calls[0] == "start"
    assert [call[0] for call in fake_manager.calls[1:3]] == ["api", "structured"]

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, geocode_error FROM station_locations WHERE station_raw = ?",
        (station_raw,),
    ).fetchone()
    conn.close()
    assert row["source"] == "unlocated"
    assert "No Chicago address match" in row["geocode_error"]


def test_station_lookup_ajax_returns_json_and_commits(map_client):
    client, fake_manager = map_client
    make_unlocated_endpoint(client)
    fake_manager.calls = []
    station_raw = "1234 N Clark St"
    response = client.post(
        "/stations/{}/location/lookup".format(quote(station_raw, safe="")),
        data={"ajax": "1"},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["station_raw"] == station_raw
    assert payload["location"]["source"] == "photon"
    assert payload["location"]["latitude"] == 41.88
    assert payload["location"]["longitude"] == -87.65
    assert payload["message"].startswith("Saved Photon lookup")
    assert fake_manager.calls[0] == "start"
    assert fake_manager.calls[1][0] == "api"

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, latitude FROM station_locations WHERE station_raw = ?",
        (station_raw,),
    ).fetchone()
    conn.close()
    assert row["source"] == "photon"
    assert row["latitude"] == 41.88


def test_station_lookup_ajax_failure_returns_unlocated_json(map_client):
    client, fake_manager = map_client
    fake_manager.proxy_result = {"features": []}
    make_unlocated_endpoint(client)
    fake_manager.calls = []
    station_raw = "1234 N Clark St"
    response = client.post(
        "/stations/{}/location/lookup".format(quote(station_raw, safe="")),
        data={"ajax": "1"},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is False
    assert payload["location"]["source"] == "unlocated"
    assert payload["location"]["latitude"] is None
    assert "No Chicago address match" in payload["location"]["geocode_error"]
    assert payload["message"].startswith("Photon lookup failed")
    assert [call[0] for call in fake_manager.calls[1:]] == ["api", "structured"]

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, geocode_error FROM station_locations WHERE station_raw = ?",
        (station_raw,),
    ).fetchone()
    conn.close()
    assert row["source"] == "unlocated"
    assert "No Chicago address match" in row["geocode_error"]


def test_station_lookup_ajax_rejects_empty_station(map_client):
    client, _ = map_client
    response = client.post(
        "/stations/{}/location/lookup".format(quote("   ", safe="")),
        data={"ajax": "1"},
    )
    assert response.status_code == 400
    assert "cannot be empty" in response.get_json()["error"]


def test_station_lookup_lazy_start_only_when_backend_stopped(map_client):
    client, fake_manager = map_client
    fake_manager.start()
    fake_manager.calls = []
    response = client.post(
        "/stations/{}/location/lookup".format(quote("1234 N Clark St", safe="")),
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert [call[0] for call in fake_manager.calls] == ["api"]


def test_zip_boundary_endpoint_serves_bundled_polygon(map_client):
    client, _ = map_client
    response = client.get("/zips/60640.json")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["zip"] == "60640"
    assert payload["city"] == "chicago"
    assert len(payload["centroid"]) == 2
    assert len(payload["bbox"]) == 4
    assert payload["geometry"]["type"] in {"Polygon", "MultiPolygon"}

    missing = client.get("/zips/99999.json")
    assert missing.status_code == 404
    assert "99999" in missing.get_json()["error"]


def test_station_manual_override_ajax_returns_json_and_clears_queue(map_client):
    client, _ = map_client
    raw = "600 W Montrose Harbor Dr, Chicago, IL 60640"
    make_unlocated_endpoint(client)
    conn = db.connect(server.DB_PATH)
    conn.execute(
        "UPDATE rides SET end_station_raw = ? WHERE id = (SELECT id FROM rides ORDER BY id LIMIT 1)",
        (raw,),
    )
    conn.execute(
        """
        INSERT INTO station_locations (
            station_raw, latitude, longitude, source, confidence,
            geocode_error, geocoded_at, manual_queue
        ) VALUES (?, NULL, NULL, 'unlocated', 'none',
                  'Photon result falls in ZIP 60613, not address ZIP 60640',
                  CURRENT_TIMESTAMP, 1)
        """,
        (raw,),
    )
    conn.commit()
    conn.close()

    response = client.post(
        "/stations/{}/location".format(quote(raw, safe="")),
        data={"latitude": "41.963982", "longitude": "-87.638181", "ajax": "1"},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["station_raw"] == raw
    assert payload["location"]["source"] == "manual"
    assert payload["location"]["manual_queue"] == 0
    assert payload["message"].startswith("Saved manual location")

    conn = db.connect(server.DB_PATH)
    row = conn.execute(
        "SELECT source, latitude, longitude, manual_queue FROM station_locations WHERE station_raw = ?",
        (raw,),
    ).fetchone()
    conn.close()
    assert row["source"] == "manual"
    assert row["latitude"] == 41.963982
    assert row["longitude"] == -87.638181
    assert row["manual_queue"] == 0


def test_explore_stations_shows_manual_queue_dialog_and_located_adjust(map_client):
    client, _ = map_client
    setup_one_direction(client)
    raw = "600 W Montrose Harbor Dr, Chicago, IL 60640"
    conn = db.connect(server.DB_PATH)
    conn.execute(
        """
        UPDATE rides SET end_station_raw = ?
        WHERE id = (SELECT id FROM rides WHERE end_station_raw IS NOT NULL LIMIT 1)
        """,
        (raw,),
    )
    conn.execute(
        """
        INSERT INTO station_locations (
            station_raw, latitude, longitude, source, confidence,
            geocode_error, geocoded_at, manual_queue
        ) VALUES (?, NULL, NULL, 'unlocated', 'none',
                  'Photon result falls in ZIP 60613, not address ZIP 60640',
                  CURRENT_TIMESTAMP, 1)
        """,
        (raw,),
    )
    conn.commit()
    conn.close()

    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    page = client.get("/explore?view=stations").data
    assert b'id="manual-queue"' in page
    assert b"Manual mapping queue (1)" in page
    assert b"Place pin on map" in page
    assert b'class="manual-map-trigger"' in page
    assert b'data-zip="60640"' in page
    assert b'id="manual-map-dialog"' in page
    assert b"manual-map.js" in page
    assert b'id="located-stations"' in page
    assert b"Adjust a located station" in page
    assert b"Adjust on map" in page
    # The queued row is not duplicated in the pending unlocated table.
    assert b'id="unlocated-table"' not in page


def test_explore_enabled_shows_unlocated_and_override_form(map_client):
    client, fake_manager = map_client
    setup_one_direction(client)

    conn = db.connect(server.DB_PATH)
    conn.execute(
        """
        UPDATE rides
        SET end_station_raw = '1234 N Clark St'
        WHERE id = (
            SELECT id FROM rides
            WHERE end_station_raw IS NOT NULL
            LIMIT 1
        )
        """
    )
    conn.commit()
    conn.close()

    fake_manager.proxy_result = {"features": []}
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    client.post("/map/geocode", data={"station_raw": "1234 N Clark St"})
    response = client.get("/explore?view=stations")
    assert response.status_code == 200
    assert b"1234 N Clark St" in response.data
    assert b"Manual override" in response.data
    assert b"Photon lookup" in response.data
    assert b"Look up with Photon" in response.data
    assert b"photon-lookup-form" in response.data
    assert b'id="unlocated-table"' in response.data
    assert b'id="unlocated-status"' in response.data
    assert b"Address lookup" not in response.data


def test_explore_stations_tab_houses_unlocated_ui(map_client):
    client, fake_manager = map_client
    setup_one_direction(client)

    conn = db.connect(server.DB_PATH)
    conn.execute(
        """
        UPDATE rides
        SET end_station_raw = '1234 N Clark St'
        WHERE id = (
            SELECT id FROM rides
            WHERE end_station_raw IS NOT NULL
            LIMIT 1
        )
        """
    )
    conn.commit()
    conn.close()

    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)

    # The Stations to map tab is offered on every sub-view.
    for view in ("rides", "routes", "aliases", "stations"):
        page = client.get(f"/explore?view={view}").data
        assert b'href="/explore?view=stations"' in page
        assert b"Stations to map" in page

    # The unlocated table and its forms live only on the stations view.
    stations_page = client.get("/explore?view=stations").data
    assert b'id="unlocated-table"' in stations_page
    assert b'id="unlocated-status"' in stations_page
    assert b"1234 N Clark St" in stations_page
    assert b"photon-lookup-form" in stations_page

    rides_page = client.get("/explore").data
    assert b'id="unlocated-table"' not in rides_page
    assert b'id="unlocated-status"' not in rides_page
    assert b"Unlocated locations" not in rides_page
    assert b"Locations that need fixing" not in rides_page

    # The map card points at the tab instead of duplicating the table.
    assert b"unlocated raw location" in rides_page
    assert b'Stations to map</a> tab below' in rides_page


def test_explore_unlocated_banner_progress_and_bulk_controls(map_client):
    client, fake_manager = map_client
    make_unlocated_endpoint(client)

    page = client.get("/explore?view=stations").data
    # The banner is prominent on the stations view and every other sub-view.
    assert b'class="card station-banner"' in page
    assert b"1 raw location still lacks coordinates" in page
    assert b"Open Stations to map" in page
    # Progress header, bulk controls, and failure guidance on the stations view.
    assert b'id="unlocated-progress"' in page
    assert b"2 of 3 station names are located so far" in page
    assert b'id="resolve-all-stations"' in page
    assert b"Resolve all remaining" in page
    assert b'id="unlocated-failure-hint"' in page
    # The sub-tab carries the outstanding count.
    assert b"Stations to map (1)" in page
    # The walkthrough script loads on the stations view regardless of the
    # map backend toggle (this client has the map disabled).
    assert b"stations.js" in page
    # Soft wizard nudge beside the Next button.
    assert b'class="hint wizard-note"' in page
    assert b"1 raw location still unmapped" in page

    rides_page = client.get("/explore").data
    assert b'class="card station-banner"' in rides_page
    assert b"wizard-note" in rides_page
    assert b"Stations to map (1)" in rides_page
    # The table, bulk controls, and walkthrough script stay on the stations view.
    assert b'id="resolve-all-stations"' not in rides_page
    assert b"stations.js" not in rides_page


def test_explore_without_unlocated_hides_banner_and_bulk_controls(map_client):
    client, fake_manager = map_client
    # one_direction.html's stations are exact snapshot names; with the home
    # alias assigned, everything resolves offline.
    setup_one_direction(client)

    page = client.get("/explore?view=stations").data
    assert b'class="card station-banner"' not in page
    assert b'id="unlocated-progress"' not in page
    assert b'id="resolve-all-stations"' not in page
    assert b"wizard-note" not in page
    assert b"Stations to map</a>" in page
    assert b"All located" in page
    assert b"nothing needs fixing" not in page  # full-mode success wording
    assert b"Every raw location currently has coordinates." in page


def test_aliases_map_json_station_and_alias_focus(map_client):
    client, _ = map_client
    home_id = setup_one_direction(client)

    station_payload = client.get(
        "/aliases/map.json?station_raw={}".format(
            quote("Halsted St & 63rd St", safe="")
        )
    ).get_json()
    station_focus = station_payload["focus"]
    assert station_focus["kind"] == "station"
    assert station_focus["located"] is True
    assert station_focus["radius_miles"] == 1.0
    assert "radius_circle" not in station_focus
    assert len(station_focus["frame_bounds"]) == 2
    assert station_focus["frame_bounds"][0][1] <= station_focus["center"]["latitude"]
    assert station_focus["center"]["latitude"] <= station_focus["frame_bounds"][1][1]

    alias_payload = client.get(
        "/aliases/map.json?alias_id={}".format(home_id)
    ).get_json()
    alias_focus = alias_payload["focus"]
    assert alias_focus["kind"] == "alias"
    assert alias_focus["located"] is True
    assert alias_focus["radius_miles"] == 0.5
    assert alias_focus["center"] == alias_focus["centroid"]
    assert "radius_circle" not in alias_focus
    assert len(alias_focus["frame_bounds"]) == 2
    assert alias_focus["frame_bounds"][0][1] <= alias_focus["centroid"]["latitude"]
    assert alias_focus["centroid"]["latitude"] <= alias_focus["frame_bounds"][1][1]
    assert alias_focus["stations"][0]["station_raw"] == "Halsted St & 63rd St"
    assert alias_payload["attribution"] == "Protomaps © OpenStreetMap contributors"


def test_review_map_json_route_focus(map_client):
    client, _ = map_client
    setup_one_direction(client)

    conn = db.connect(server.DB_PATH)
    route_id = conn.execute("SELECT id FROM routes LIMIT 1").fetchone()[0]
    conn.close()

    payload = client.get(f"/review/map.json?route_id={route_id}").get_json()
    focus = payload["focus"]
    assert focus["kind"] == "route"
    assert focus["route_id"] == route_id
    assert focus["ride_count"] == 1
    assert focus["struck"] is False
    assert len(focus["route_line"]["geometry"]["coordinates"]) == 2
    assert len(focus["frame_bounds"]) == 2
    assert payload["attribution"] == "Protomaps © OpenStreetMap contributors"


def test_review_map_json_validation(map_client):
    client, _ = map_client
    missing = client.get("/review/map.json")
    assert missing.status_code == 400
    assert "Provide route_id" in missing.get_json()["error"]

    unknown = client.get("/review/map.json?route_id=999")
    assert unknown.status_code == 400
    assert "does not exist" in unknown.get_json()["error"]


def test_review_page_gates_map_assets(map_client):
    client, fake_manager = map_client
    setup_one_direction(client)

    disabled = client.get("/review")
    assert disabled.status_code == 200
    assert b'class="name-link review-map-trigger"' in disabled.data
    assert b"data-route-id=" in disabled.data
    assert b"review-map-dialog" not in disabled.data
    assert b"vendor/map/maplibre-gl.js" not in disabled.data
    assert b"vendor/map/pmtiles.js" not in disabled.data

    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    enabled = client.get("/review")
    assert enabled.status_code == 200
    assert b"review-map-dialog" in enabled.data
    assert b"vendor/map/maplibre-gl.css" in enabled.data
    assert b"vendor/map/maplibre-gl.js" in enabled.data
    assert b"vendor/map/pmtiles.js" in enabled.data
    assert b"review-map.js" in enabled.data


def test_aliases_map_json_validation(map_client):
    client, _ = map_client
    missing = client.get("/aliases/map.json")
    assert missing.status_code == 400
    assert "Provide alias_id or station_raw" in missing.get_json()["error"]

    both = client.get("/aliases/map.json?alias_id=1&station_raw=Halsted")
    assert both.status_code == 400
    assert "not both" in both.get_json()["error"]

    unknown = client.get("/aliases/map.json?alias_id=999")
    assert unknown.status_code == 400
    assert "does not exist" in unknown.get_json()["error"]


def test_aliases_view_gates_map_assets(map_client):
    client, fake_manager = map_client
    setup_one_direction(client)

    disabled = client.get("/explore?view=aliases")
    assert disabled.status_code == 200
    assert b'class="name-link alias-map-trigger"' in disabled.data
    assert b"data-alias-id=" in disabled.data
    assert b"data-station-raw=" in disabled.data
    assert b"alias-map-dialog" not in disabled.data
    assert b"vendor/map/maplibre-gl.js" not in disabled.data
    assert b"vendor/map/pmtiles.js" not in disabled.data

    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    enabled = client.get("/explore?view=aliases")
    assert enabled.status_code == 200
    assert b"alias-map-dialog" in enabled.data
    assert b"vendor/map/maplibre-gl.css" in enabled.data
    assert b"vendor/map/maplibre-gl.js" in enabled.data
    assert b"vendor/map/pmtiles.js" in enabled.data
    assert b"aliases-map.js" in enabled.data


def test_pmtiles_zoom_bounds_reads_archive_metadata(map_client):
    # The committed fixture archive is built over zoom 0-1.
    assert server.pmtiles_zoom_bounds(str(FIXTURE_PMTILES)) == (0, 1)


def test_pmtiles_zoom_bounds_falls_back_for_unreadable_archive(map_client):
    missing = Path(__file__).resolve().parent / "tmp" / "absent_archive.pmtiles"
    assert server.pmtiles_zoom_bounds(str(missing)) == server.DEFAULT_MAP_ZOOMS
    junk = Path(__file__).resolve().parent / "tmp" / "junk_archive.pmtiles"
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"not a pmtiles archive")
    try:
        assert server.pmtiles_zoom_bounds(str(junk)) == server.DEFAULT_MAP_ZOOMS
    finally:
        junk.unlink()


def test_simple_bundled_pmtiles_spans_zoom_11_to_13():
    # The committed simple-app tile bundle must carry exactly zoom 11-13;
    # the packaged apps and the map zoom clamp both key off these bounds.
    archive = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "data"
        / "simple"
        / "chicago_simple.pmtiles"
    )
    assert archive.exists(), "run scripts/build_simple_pmtiles.sh to rebuild"
    assert server.pmtiles_zoom_bounds(str(archive)) == (11, 13)


def test_explore_map_canvases_carry_zoom_bounds(map_client):
    client, _ = map_client
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    response = client.get("/explore")
    html = response.get_data(as_text=True)
    # Fixture archive metadata is zoom 0-1; the canvas contract passes it on.
    assert 'data-min-zoom="0"' in html
    assert 'data-max-zoom="1"' in html


def test_explore_enabled_map_renders_loading_overlay(map_client):
    client, _ = map_client
    client.post("/map/toggle", data={"map_enabled": "1"}, follow_redirects=True)
    html = client.get("/explore").get_data(as_text=True)
    # The wrapper positions the loading card over the MapLibre canvas; the card
    # carries the bar and the phase/counter text map.js drives.
    assert 'class="map-wrap"' in html
    assert 'id="map-loading"' in html
    assert 'id="map-loading-bar"' in html
    assert 'id="map-loading-text"' in html
    assert "Loading map" in html
    # Errors pop a dismissible alert toast above the map.
    assert 'id="map-toast"' in html
    assert 'role="alert"' in html
    assert 'id="map-toast-text"' in html
    assert 'id="map-toast-close"' in html


def test_explore_disabled_map_omits_loading_overlay(map_client):
    client, _ = map_client
    # Map is off by default; the canvas and its overlay are skipped entirely.
    html = client.get("/explore").get_data(as_text=True)
    assert 'id="map-loading"' not in html
    assert 'class="map-wrap"' not in html
