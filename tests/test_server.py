import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest

from app import db, server
from tests.helpers import load_fixture


@pytest.fixture
def server_client():
    db_path = Path(__file__).resolve().parent / "tmp" / "server_test.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    original_path = server.DB_PATH
    server.DB_PATH = str(db_path)
    client = server.app.test_client()
    yield client

    server.DB_PATH = original_path
    if db_path.exists():
        db_path.unlink()


def upload(client, fixture_name):
    return client.post(
        "/upload",
        data={"file": (io.BytesIO(load_fixture(fixture_name).encode("utf-8")), fixture_name)},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def test_upload_to_issues_to_cost_workflow(server_client):
    response = upload(server_client, "complete.html")
    assert response.status_code == 200
    assert b"Imported 1 rides" in response.data

    assert server_client.get("/").status_code == 200
    assert server_client.get("/aliases").status_code == 200
    assert server_client.get("/routes").status_code == 200
    assert server_client.get("/patterns").status_code == 200
    assert server_client.get("/review").status_code == 200
    assert server_client.get("/issues").status_code == 200
    assert server_client.get("/cost").status_code == 200

    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)
    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Example Ave & Sample St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Test Rd & Demo Blvd"},
        follow_redirects=True,
    )

    routes_response = server_client.get("/routes")
    assert b"home" in routes_response.data
    assert b"work" in routes_response.data
    assert b"1" in routes_response.data
    assert b"March 3, 2024 9:15 AM" in routes_response.data

    conn = db.connect(server.DB_PATH)
    imported_at = conn.execute("SELECT imported_at FROM imports").fetchone()[0]
    conn.close()
    assert imported_at.encode("utf-8") not in routes_response.data

    filtered_response = server_client.get(
        "/routes?alias_id=%d&endpoint=both" % home_id
    )
    assert filtered_response.status_code == 200
    assert b"Endpoint rides" in filtered_response.data
    assert b"1 starts" in filtered_response.data
    assert b"0 ends" in filtered_response.data

    alias_only_response = server_client.get("/routes?alias_id=%d" % home_id)
    assert alias_only_response.status_code == 200
    assert b"Endpoint rides" in alias_only_response.data

    conn = db.connect(server.DB_PATH)
    route_id = conn.execute("SELECT id FROM routes").fetchone()[0]
    conn.close()

    server_client.post(
        "/review/%d/strike" % route_id,
        data={"reason": "prefer walking"},
        follow_redirects=True,
    )
    review_response = server_client.get("/review")
    assert b"prefer walking" in review_response.data
    cost_response = server_client.get("/cost")
    assert b"No active routes yet." in cost_response.data

    server_client.post("/review/%d/undo" % route_id, follow_redirects=True)
    cost_response = server_client.get("/cost")
    assert b"No active routes yet." not in cost_response.data


def test_cost_page_shows_two_tiers_settings_and_totals(server_client):
    response = server_client.get("/cost")
    assert response.status_code == 200
    assert b"Non-member single ride" in response.data
    assert b"Annual member" in response.data
    assert b"Day Pass" not in response.data
    assert b"D4E" not in response.data
    assert b"All non-struck rides (all-time)" in response.data
    assert b"Rides on/after January 1, 2024" in response.data
    assert b"Manual parking share" in response.data
    assert b"Observed active-route parking rate" in response.data
    assert b"Annual totals" in response.data
    assert b"Upfront membership fee" in response.data
    assert b"Ride fees (including unlock fees)" in response.data
    assert b"Chicago transaction tax" in response.data
    assert response.data.index(b"Settings") < response.data.index(b"Annual totals")
    assert response.data.index(b"Annual totals") < response.data.index(b"Active routes")
    assert b"ranked by modeled annual cost" in response.data


def test_cost_settings_post_validates_and_persists(server_client):
    response = server_client.post(
        "/cost",
        data={
            "cost_membership_tier": "annual_member",
            "cost_membership_fee": "99",
            "cost_include_membership_fee": "1",
            "cost_bike_assumption": "custom",
            "cost_custom_ebike_percent": "50",
            "cost_duration_mode": "fixed_minutes",
            "cost_fixed_minutes": "15",
            "cost_parking_share": "18.75",
            "cost_parking_source": "observed",
            "cost_parking_waiver": "0",
            "cost_tax_rate": "15",
            "cost_projection_basis": "after_pivot",
            "cost_projection_multiplier": "2",
            "annual_classic_free_minutes": "60",
            "page": "1",
        },
        follow_redirects=True,
    )
    assert b"Cost settings saved." in response.data
    assert b"99.00" in response.data
    assert b"Annual member" in response.data

    conn = db.connect(server.DB_PATH)
    tier = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_membership_tier'"
    ).fetchone()[0]
    basis = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_projection_basis'"
    ).fetchone()[0]
    parking_source = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_parking_source'"
    ).fetchone()[0]
    conn.close()
    assert tier == "annual_member"
    assert basis == "after_pivot"
    assert parking_source == "observed"

    invalid = server_client.post(
        "/cost",
        data={
            "cost_membership_tier": "annual_member",
            "cost_membership_fee": "143.90",
            "cost_include_membership_fee": "1",
            "cost_bike_assumption": "historical",
            "cost_custom_ebike_percent": "6.8",
            "cost_duration_mode": "historical_average",
            "cost_fixed_minutes": "20",
            "cost_parking_share": "18.75",
            "cost_parking_source": "manual",
            "cost_parking_waiver": "0",
            "cost_tax_rate": "150",
            "cost_projection_basis": "after_pivot",
            "cost_projection_multiplier": "1",
            "annual_classic_free_minutes": "60",
            "page": "1",
        },
        follow_redirects=True,
    )
    assert b"Tax rate must be at most 100." in invalid.data

    conn = db.connect(server.DB_PATH)
    tax_rate = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_tax_rate'"
    ).fetchone()[0]
    conn.close()
    assert tax_rate == "15.00"


def test_alias_reassign_and_unassign_via_server(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)
    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    aliases_response = server_client.get("/aliases")
    assert b"Reassign" in aliases_response.data
    assert b"Unmap" in aliases_response.data

    reassign_response = server_client.post(
        "/aliases/reassign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )
    assert b"Reassigned" in reassign_response.data

    conn = db.connect(server.DB_PATH)
    alias_id = conn.execute(
        "SELECT alias_id FROM alias_stations WHERE station_raw = ?",
        ("Halsted St & 69th St",),
    ).fetchone()[0]
    conn.close()
    assert alias_id == home_id

    unassign_response = server_client.post(
        "/aliases/unassign",
        data={"station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )
    assert b"Unmapped" in unassign_response.data

    conn = db.connect(server.DB_PATH)
    mapped = conn.execute(
        "SELECT COUNT(*) FROM alias_stations WHERE station_raw = ?",
        ("Halsted St & 69th St",),
    ).fetchone()[0]
    conn.close()
    assert mapped == 0

    aliases_response = server_client.get("/aliases")
    assert b"Halsted St &amp; 69th St" in aliases_response.data


def test_alias_pickers_are_filterable_comboboxes(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    aliases_response = server_client.get("/aliases")
    assert aliases_response.status_code == 200
    assert b'class="alias-combobox"' in aliases_response.data
    assert b'data-alias-required="true"' in aliases_response.data
    assert f'data-alias-id="{home_id}"'.encode() in aliases_response.data
    assert f'data-alias-id="{work_id}"'.encode() in aliases_response.data
    assert b'name="alias_id"' in aliases_response.data
    assert b"<select" not in aliases_response.data

    routes_response = server_client.get("/routes")
    assert routes_response.status_code == 200
    assert b'class="alias-combobox endpoint-combobox"' in routes_response.data
    assert b'data-empty-means-all="true"' in routes_response.data
    assert f'data-endpoint-key="alias:{home_id}"'.encode() in routes_response.data
    assert f'data-endpoint-key="alias:{work_id}"'.encode() in routes_response.data
    assert b'id="route-endpoint-key"' in routes_response.data
    assert b'<select id="route-endpoint-key"' not in routes_response.data
    assert b'<select id="route-endpoint"' in routes_response.data

    filtered_response = server_client.get("/routes?alias_id=%d" % home_id)
    assert filtered_response.status_code == 200
    assert b'value="home"' in filtered_response.data
    assert f'value="alias:{home_id}"'.encode() in filtered_response.data


def test_alias_assign_without_alias_id_is_rejected(server_client):
    upload(server_client, "routes.html")
    response = server_client.post(
        "/aliases/assign",
        data={"station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    assert b"Choose an alias before submitting." in response.data

    conn = db.connect(server.DB_PATH)
    mapped = conn.execute(
        "SELECT COUNT(*) FROM alias_stations WHERE station_raw = ?",
        ("Halsted St & 63rd St",),
    ).fetchone()[0]
    conn.close()
    assert mapped == 0


def test_upload_validation_and_duplicate_reimport(server_client):
    upload(server_client, "complete.html")
    duplicate_response = upload(server_client, "complete.html")
    assert b"already imported" in duplicate_response.data

    plain_response = server_client.post(
        "/upload",
        data={"file": (io.BytesIO(b"plain text"), "plain.txt")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"does not look like HTML" in plain_response.data


def test_issue_page_shows_preview_raw_html_and_actions(server_client):
    upload(server_client, "error.html")
    issues_response = server_client.get("/issues")
    assert b"Something went wrong" in issues_response.data
    assert b"Raw card HTML snippet" in issues_response.data
    assert b"Clean into ride" in issues_response.data
    assert b"Discard" in issues_response.data

    conn = db.connect(server.DB_PATH)
    issue_id = conn.execute("SELECT id FROM import_issues WHERE status = 'pending'").fetchone()[0]
    conn.close()

    server_client.post("/issues/%d/clean" % issue_id, follow_redirects=True)
    cleaned_response = server_client.get("/issues")
    assert b"Status: cleaned" in cleaned_response.data

    upload(server_client, "collapsed.html")
    conn = db.connect(server.DB_PATH)
    pending_id = conn.execute("SELECT id FROM import_issues WHERE status = 'pending'").fetchone()[0]
    conn.close()
    server_client.post("/issues/%d/discard" % pending_id, follow_redirects=True)
    discarded_response = server_client.get("/issues")
    assert b"Status: discarded" in discarded_response.data


def test_duplicate_issue_cannot_be_cleaned_via_server(server_client):
    upload(server_client, "duplicate.html")
    conn = db.connect(server.DB_PATH)
    issue_id = conn.execute(
        "SELECT id FROM import_issues WHERE error_reason LIKE 'Duplicate ride%'"
    ).fetchone()[0]
    conn.close()
    response = server_client.post("/issues/%d/clean" % issue_id, follow_redirects=True)
    assert b"Duplicate issues cannot be cleaned" in response.data


def test_routes_endpoint_picker_includes_unmapped_stations_and_filters(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    conn.close()
    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )

    routes_response = server_client.get("/routes")
    assert routes_response.status_code == 200
    assert b'data-endpoint-key="station:Halsted St &amp; 69th St"' in routes_response.data
    assert b'data-label="Halsted St &amp; 69th St"' in routes_response.data
    assert b"unmapped" in routes_response.data
    assert b"trips" in routes_response.data
    assert b"routes" in routes_response.data

    station_key = "station:Halsted St & 69th St"
    filtered_response = server_client.get(
        "/routes?endpoint_key=%s&endpoint=both" % quote(station_key, safe="")
    )
    assert filtered_response.status_code == 200
    assert b"Endpoint rides" in filtered_response.data
    assert b"home" in filtered_response.data
    assert b"Halsted St &amp; 69th St" in filtered_response.data
    assert b"1 starts" in filtered_response.data
    assert b"1 ends" in filtered_response.data


def test_routes_page_combines_seen_and_shows_trend(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    response = server_client.get("/routes")
    assert response.status_code == 200
    assert b"<th>Rides</th>" in response.data
    assert b"<th>All-time rides</th>" not in response.data
    assert b"<th>Seen</th>" in response.data
    assert b"<th>Frequency trend</th>" in response.data
    assert b"<th>First seen</th>" not in response.data
    assert b"<th>Last seen</th>" not in response.data
    assert b"more after" in response.data
    assert b'class="trend after-mid"' in response.data
    assert b"0 before / 2 after" in response.data
    assert b"First" in response.data
    assert b"Last" in response.data


def test_routes_page_filters_by_frequency_trend(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    after_response = server_client.get("/routes?trend=" + quote("more after"))
    assert after_response.status_code == 200
    assert b"<table>" in after_response.data
    assert b"more after" in after_response.data
    assert b'class="trend after-mid"' in after_response.data
    assert b"0 before / 2 after" in after_response.data

    before_response = server_client.get("/routes?trend=" + quote("more before"))
    assert before_response.status_code == 200
    assert b"<table>" not in before_response.data
    assert b"No routes match the current filters." in before_response.data

    even_response = server_client.get("/routes?trend=" + quote("about even"))
    assert even_response.status_code == 200
    assert b"<table>" not in even_response.data
    assert b"No routes match the current filters." in even_response.data


def test_routes_page_filters_by_date_period(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    after_response = server_client.get("/routes?period=after")
    assert after_response.status_code == 200
    assert b"<table>" in after_response.data
    assert b"<th>Rides</th>" in after_response.data
    assert b"<th>All-time rides</th>" not in after_response.data
    assert b"more after" in after_response.data
    assert b"0 before / 2 after" in after_response.data
    assert b"March 1, 2024" in after_response.data
    assert b"March 3, 2024" in after_response.data

    before_response = server_client.get("/routes?period=before")
    assert before_response.status_code == 200
    assert b"<table>" not in before_response.data
    assert b"No routes match the current filters." in before_response.data

    all_response = server_client.get("/routes?period=all")
    assert all_response.status_code == 200
    assert b"<table>" in all_response.data
    assert b"<th>Rides</th>" in all_response.data
    assert b"0 before / 2 after" in all_response.data


def test_patterns_page_shows_statistical_windows(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    import_id = conn.execute(
        "SELECT id FROM imports ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    for index in range(10):
        when = datetime(2025, 6, 1) + timedelta(days=index * 9)
        conn.execute(
            """
            INSERT INTO rides (
                import_id, date_raw, start_station_raw, start_time_raw,
                end_station_raw, details_status, dedup_key
            ) VALUES (?, ?, ?, 'Started at 12:00 AM', ?, 'complete', ?)
            """,
            (
                import_id,
                when.strftime("%B %d, %Y"),
                "Halsted St & 63rd St",
                "Halsted St & 69th St",
                f"server-seasonal-{index}",
            ),
        )
    conn.commit()
    conn.close()

    response = server_client.get("/patterns")
    assert response.status_code == 200
    assert b"Route frequency patterns" in response.data
    assert b"Detected windows" in response.data
    assert b"2025" in response.data
    assert b"home" in response.data
    assert b"work" in response.data


def test_alias_mapping_confirmation_migrates_strike(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )

    conn = db.connect(server.DB_PATH)
    route_id = conn.execute(
        """
        SELECT id FROM routes
        WHERE endpoint_a_key = 'alias:%d'
          AND endpoint_b_key = 'station:Halsted St & 69th St'
        """ % home_id
    ).fetchone()[0]
    conn.close()

    server_client.post(
        "/review/%d/strike" % route_id,
        data={"reason": "no longer needed"},
        follow_redirects=True,
    )

    assign_response = server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )
    assert b"Confirm mapping" in assign_response.data
    assert b"Migrate strikes to the new route(s)" in assign_response.data
    assert b"no longer needed" in assign_response.data

    confirm_response = server_client.post(
        "/aliases/mapping/confirm",
        data={
            "mode": "assign",
            "alias_id": work_id,
            "station_raw": "Halsted St & 69th St",
            "strike_migration": "migrate",
        },
        follow_redirects=True,
    )
    assert b"Strike decisions migrated" in confirm_response.data

    conn = db.connect(server.DB_PATH)
    migrated = conn.execute(
        """
        SELECT d.struck, d.reason
        FROM routes rt
        JOIN route_decisions d ON d.route_id = rt.id
        WHERE rt.endpoint_a_key = 'alias:%d'
          AND rt.endpoint_b_key = 'alias:%d'
        """ % (home_id, work_id)
    ).fetchone()
    old_route = conn.execute(
        """
        SELECT COUNT(*) FROM routes
        WHERE endpoint_b_key = 'station:Halsted St & 69th St'
        """
    ).fetchone()[0]
    conn.close()
    assert migrated["struck"] == 1
    assert migrated["reason"] == "no longer needed"
    assert old_route == 0


def test_unassign_confirmation_migrates_strike(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    conn = db.connect(server.DB_PATH)
    route_id = conn.execute(
        """
        SELECT id FROM routes
        WHERE endpoint_a_key = 'alias:%d'
          AND endpoint_b_key = 'alias:%d'
        """ % (home_id, work_id)
    ).fetchone()[0]
    conn.close()

    server_client.post(
        "/review/%d/strike" % route_id,
        data={"reason": "walk instead"},
        follow_redirects=True,
    )

    unassign_response = server_client.post(
        "/aliases/unassign",
        data={"station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )
    assert b"Confirm unmapping" in unassign_response.data
    assert b"walk instead" in unassign_response.data

    confirm_response = server_client.post(
        "/aliases/mapping/confirm",
        data={
            "mode": "unassign",
            "station_raw": "Halsted St & 69th St",
            "strike_migration": "migrate",
        },
        follow_redirects=True,
    )
    assert b"Strike decisions migrated" in confirm_response.data

    conn = db.connect(server.DB_PATH)
    migrated = conn.execute(
        """
        SELECT d.struck, d.reason
        FROM routes rt
        JOIN route_decisions d ON d.route_id = rt.id
        WHERE rt.endpoint_a_key = 'alias:%d'
          AND rt.endpoint_b_key = 'station:Halsted St & 69th St'
        """ % home_id
    ).fetchone()
    conn.close()
    assert migrated["struck"] == 1
    assert migrated["reason"] == "walk instead"


def test_rides_page_shows_raw_sections_counts_and_aliases(server_client):
    upload(server_client, "routes.html")
    upload(server_client, "error.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    response = server_client.get("/rides")
    assert response.status_code == 200
    assert b'href="/rides"' in response.data
    assert b"Normalized rides" in response.data
    assert b"Non-normalized cards" in response.data
    assert b'<span class="badge ok">3 rides</span>' in response.data
    assert b'<span class="badge warn">1 quarantined cards</span>' in response.data
    assert b"Halsted St &amp; 63rd St" in response.data
    assert b"Halsted St &amp; 69th St" in response.data
    assert b'<span class="badge">home</span>' in response.data
    assert b'<span class="badge">work</span>' in response.data
    assert b"Something went wrong" in response.data
    assert b">pending</span>" in response.data
    assert b"routes.html" in response.data
    assert b"error.html" in response.data
    assert b"Showing: all imports" in response.data

    conn = db.connect(server.DB_PATH)
    error_import_id = conn.execute(
        "SELECT id FROM imports WHERE filename = 'error.html'"
    ).fetchone()[0]
    conn.close()

    filtered_response = server_client.get("/rides?import_id=%d" % error_import_id)
    assert filtered_response.status_code == 200
    assert b'<span class="badge ok">0 rides</span>' in filtered_response.data
    assert b'<span class="badge warn">1 quarantined cards</span>' in filtered_response.data
    assert b"Showing: error.html" in filtered_response.data
    assert b"Halsted St &amp; 63rd St" not in filtered_response.data


def test_rides_page_cleaned_issue_becomes_normalized_ride(server_client):
    upload(server_client, "error.html")
    conn = db.connect(server.DB_PATH)
    issue_id = conn.execute(
        "SELECT id FROM import_issues WHERE status = 'pending'"
    ).fetchone()[0]
    conn.close()

    server_client.post("/issues/%d/clean" % issue_id, follow_redirects=True)
    response = server_client.get("/rides")
    assert b'<span class="badge ok">1 rides</span>' in response.data
    assert b'<span class="badge warn">0 quarantined cards</span>' in response.data
    assert b">cleaned</span>" in response.data
    assert b">error</span>" in response.data
    assert b"No pending or discarded quarantine records" in response.data


def test_rides_page_empty_sections(server_client):
    response = server_client.get("/rides")
    assert response.status_code == 200
    assert b'<span class="badge ok">0 rides</span>' in response.data
    assert b'<span class="badge warn">0 quarantined cards</span>' in response.data
    assert b"No normalized rides match the current filter." in response.data
    assert b"No pending or discarded quarantine records match the current filter." in response.data


def test_rides_page_paginates_each_section_independently(server_client):
    upload(server_client, "routes.html")
    conn = db.connect(server.DB_PATH)
    import_id = conn.execute("SELECT id FROM imports ORDER BY id DESC LIMIT 1").fetchone()[0]
    preview = json.dumps({"date_raw": "January 15, 2025"}, sort_keys=True)
    for index in range(202):
        conn.execute(
            """
            INSERT INTO rides (
                import_id, date_raw, start_station_raw, start_time_raw,
                end_station_raw, end_time_raw, details_status, dedup_key
            ) VALUES (?, 'March 3, 2024', 'Halsted St & 63rd St',
                      'Started at 5:15 PM', 'Halsted St & 69th St',
                      'Ended at 5:20 PM', 'complete', ?)
            """,
            (import_id, f"rides-page-synthetic-{index}"),
        )
    for index in range(205):
        conn.execute(
            """
            INSERT INTO import_issues (import_id, raw_html, parsed_preview, error_reason, status)
            VALUES (?, 'raw', ?, 'Synthetic quarantine', 'pending')
            """,
            (import_id, preview),
        )
    conn.commit()
    conn.close()

    response = server_client.get("/rides?page=2&issue_page=2")
    assert response.status_code == 200
    assert "Showing 201–205 of 205 rides".encode("utf-8") in response.data
    assert "Showing 201–205 of 205 quarantined cards".encode("utf-8") in response.data
    assert b"page 2 of 2" in response.data
    assert b"issue_page=1" in response.data


def test_review_strike_and_undo_preserve_page_and_anchor(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)
    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    server_client.post(
        "/aliases/assign",
        data={"alias_id": home_id, "station_raw": "Halsted St & 63rd St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Halsted St & 69th St"},
        follow_redirects=True,
    )

    review_response = server_client.get("/review")
    assert b'name="page" value="1"' in review_response.data
    assert b'id="route-' in review_response.data

    conn = db.connect(server.DB_PATH)
    route_id = conn.execute("SELECT id FROM routes LIMIT 1").fetchone()[0]
    conn.close()

    struck = server_client.post(
        f"/review/{route_id}/strike",
        data={"reason": "test", "page": "2"},
        follow_redirects=False,
    )
    assert struck.status_code == 302
    struck_location = struck.headers["Location"]
    assert "page=2" in struck_location
    assert f"#route-{route_id}" in struck_location

    undone = server_client.post(
        f"/review/{route_id}/undo",
        data={"page": "2"},
        follow_redirects=False,
    )
    assert undone.status_code == 302
    undone_location = undone.headers["Location"]
    assert "page=2" in undone_location
    assert f"#route-{route_id}" in undone_location


def test_pagination_clamps_and_slices():
    items = list(range(450))
    page_items, page_info = server.paginate(items, 2)
    assert len(page_items) == 200
    assert page_items[0] == 200
    assert page_items[-1] == 399
    assert page_info == {
        "total": 450,
        "page": 2,
        "total_pages": 3,
        "per_page": 200,
        "shown_from": 201,
        "shown_to": 400,
    }

    page_items, page_info = server.paginate(items, 99)
    assert len(page_items) == 50
    assert page_items[0] == 400
    assert page_items[-1] == 449
    assert page_info["page"] == 3
    assert page_info["shown_from"] == 401
    assert page_info["shown_to"] == 450


def test_wizard_stepper_renders_with_locked_future_steps(server_client):
    response = server_client.get("/")
    assert response.status_code == 200
    assert b'class="stepper"' in response.data
    # Upload is the current step on the first page.
    assert b'class="step current" aria-current="step"' in response.data
    # Future steps are locked (non-interactive spans) on a fresh session.
    assert b'class="step locked"' in response.data
    assert b'class="step visited"' not in response.data
    # Map is an auxiliary link that is always available.
    assert b'class="step-map-link" href="/map"' in response.data
    # The wizard bar offers the first step forward; Upload has no Back.
    assert b'class="wizard-bar"' in response.data
    assert b"Next: Issues" in response.data
    assert b'class="wizard-back"' not in response.data


def test_wizard_marks_visited_steps(server_client):
    server_client.get("/issues")
    response = server_client.get("/")
    # Visited steps become clickable links in the stepper.
    assert b'class="step visited" href="/issues"' in response.data
    # Steps beyond the visited one stay locked.
    assert b'class="step locked"' in response.data


def test_wizard_back_and_next_links(server_client):
    response = server_client.get("/rides")
    assert response.status_code == 200
    assert b'class="wizard-back" href="/issues"' in response.data
    assert b'class="wizard-next" href="/aliases"' in response.data
    assert b"Next: Aliases" in response.data


def test_wizard_lenient_gating_allows_direct_urls(server_client):
    # Locked steps are still reachable by URL and mark themselves visited.
    response = server_client.get("/cost")
    assert response.status_code == 200
    response = server_client.get("/")
    assert b'class="step visited" href="/cost"' in response.data


def test_wizard_last_step_has_no_next_and_offers_reset(server_client):
    server_client.get("/issues")
    response = server_client.get("/cost")
    assert b'class="wizard-next"' not in response.data
    assert b"end of the wizard" in response.data
    assert b"Start over" in response.data

    server_client.post("/wizard/reset", follow_redirects=True)
    response = server_client.get("/")
    # Reset clears all visited steps.
    assert b'class="step visited"' not in response.data
