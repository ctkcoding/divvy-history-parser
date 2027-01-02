import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest

from app import cities, db, server
from tests.helpers import load_fixture


@pytest.fixture
def server_client():
    db_path = Path(__file__).resolve().parent / "tmp" / "server_test.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    # Clean up any per-city databases a test may create beside the Chicago one.
    for config in cities.city_list():
        sibling = db_path.parent / config.db_filename
        if sibling.exists():
            sibling.unlink()

    original_path = server.DB_PATH
    server.DB_PATH = str(db_path)
    client = server.app.test_client()
    yield client

    server.DB_PATH = original_path
    if db_path.exists():
        db_path.unlink()
    for config in cities.city_list():
        sibling = db_path.parent / config.db_filename
        if sibling.exists():
            sibling.unlink()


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
    assert server_client.get("/explore?view=aliases").status_code == 200
    assert server_client.get("/explore?view=routes").status_code == 200
    assert server_client.get("/patterns").status_code == 200
    assert server_client.get("/review").status_code == 200
    assert server_client.get("/explore?view=rides").status_code == 200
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

    routes_response = server_client.get("/explore?view=routes")
    assert b"home" in routes_response.data
    assert b"work" in routes_response.data
    assert b"1" in routes_response.data
    assert b"March 3, 2024 9:15 AM" in routes_response.data

    # NOTE: the old check that imported_at never leaks onto the routes page is
    # gone by design — the unified filter row shows import metadata (filename,
    # imported_at, counts) on every Explore view. The routes table itself
    # still aggregates across imports with no per-import columns.

    filtered_response = server_client.get(
        "/explore?view=routes&alias_id=%d&endpoint=both" % home_id
    )
    assert filtered_response.status_code == 200
    assert b"Endpoint rides" in filtered_response.data
    assert b"1 starts" in filtered_response.data
    assert b"0 ends" in filtered_response.data

    alias_only_response = server_client.get("/explore?view=routes&alias_id=%d" % home_id)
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
    server_client.post("/cost", data={"action": "generate"}, follow_redirects=True)
    cost_response = server_client.get("/cost")
    assert b"No active routes yet." in cost_response.data

    server_client.post("/review/%d/undo" % route_id, follow_redirects=True)
    server_client.post("/cost", data={"action": "generate"}, follow_redirects=True)
    cost_response = server_client.get("/cost")
    assert b"No active routes yet." not in cost_response.data


def test_cost_page_requires_generate_then_shows_basis_and_totals(server_client):
    upload(server_client, "routes.html")
    response = server_client.get("/cost")
    assert response.status_code == 200
    assert b"Generate cost prediction" in response.data
    assert b'class="primary-action cost-generate"' in response.data
    assert b"More assumptions" in response.data
    assert b"Ready when you are" in response.data
    assert b"Annual totals" not in response.data
    assert b"All non-struck rides (all-time)" not in response.data
    assert b"Rides on/after January 1, 2024" not in response.data
    assert b"Save settings" not in response.data
    assert b"Non-member single ride" in response.data
    assert b"Annual member" in response.data
    assert b"Day Pass" not in response.data
    assert b"D4E" not in response.data
    assert b"Manual parking share" in response.data
    assert b"Observed active-route parking rate" in response.data

    generated = server_client.post(
        "/cost", data={"action": "generate"}, follow_redirects=True
    )
    assert generated.status_code == 200
    assert b"Cost prediction generated." in generated.data
    assert b"Your annual prediction" in generated.data
    assert b"Prediction basis:" in generated.data
    assert b"Low data:" in generated.data
    assert b"Annual totals" in generated.data
    assert b"Upfront membership fee" in generated.data
    assert b"Ride fees (including unlock fees)" in generated.data
    assert b"Chicago transaction tax" in generated.data
    assert b"Patterns, Review, and the trend pivot date are hidden for now." in generated.data
    assert generated.data.index(b"Generate cost prediction") < generated.data.index(b"Annual totals")
    assert generated.data.index(b"Prediction basis:") < generated.data.index(b"Annual totals")
    assert b"ranked by modeled annual cost" in generated.data


def test_cost_page_uses_nyc_pricing(server_client):
    server_client.get("/city/select?city=nyc")
    response = server_client.get("/cost")
    assert response.status_code == 200
    # The rate card reflects Citi Bike's published pricing.
    assert b"Citi Bike published rates" in response.data
    assert b"$4.99" in response.data
    assert b"$0.27/min" in response.data
    assert b"$3.65" in response.data
    assert b"$239.00/year" in response.data
    assert b"Lyft Pink All Access" in response.data
    # Chicago-only labels and the old placeholder banner are gone.
    assert b"Chicago transaction tax" not in response.data
    assert b"is not modeled yet" not in response.data


def test_cost_page_uses_dc_pricing(server_client):
    server_client.get("/city/select?city=dc")
    response = server_client.get("/cost")
    assert response.status_code == 200
    assert b"Capital Bikeshare published rates" in response.data
    assert b"$0.15/min" in response.data
    assert b"$0.05/min" in response.data
    assert b"$0.35/min" in response.data
    assert b"$120.00/year" in response.data
    assert b"Sales tax" in response.data
    assert b"Chicago transaction tax" not in response.data
    assert b"is not modeled yet" not in response.data


def test_cost_settings_post_validates_and_persists(server_client):
    response = server_client.post(
        "/cost",
        data={
            "action": "generate",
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
            "annual_classic_free_minutes": "60",
            "page": "1",
        },
        follow_redirects=True,
    )
    assert b"Cost prediction generated." in response.data
    assert b"99.00" in response.data
    assert b"Annual member" in response.data

    conn = db.connect(server.DB_PATH)
    tier = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_membership_tier'"
    ).fetchone()[0]
    parking_source = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_parking_source'"
    ).fetchone()[0]
    generated_at = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'cost_last_generated_at'"
    ).fetchone()[0]
    conn.close()
    assert tier == "annual_member"
    assert parking_source == "observed"
    assert generated_at

    invalid = server_client.post(
        "/cost",
        data={
            "action": "generate",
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


def test_cost_reset_clears_generated_prediction(server_client):
    server_client.post("/cost", data={"action": "generate"}, follow_redirects=True)
    reset = server_client.post("/cost", data={"action": "reset"}, follow_redirects=True)
    assert b"Cost assumptions reset" in reset.data
    assert b"Ready when you are" in reset.data
    assert b"Annual totals" not in reset.data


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

    aliases_response = server_client.get("/explore?view=aliases")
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

    aliases_response = server_client.get("/explore?view=aliases")
    assert b"Halsted St &amp; 69th St" in aliases_response.data


def test_alias_pickers_are_filterable_comboboxes(server_client):
    upload(server_client, "routes.html")
    server_client.post("/aliases/create", data={"name": "home"}, follow_redirects=True)
    server_client.post("/aliases/create", data={"name": "work"}, follow_redirects=True)

    conn = db.connect(server.DB_PATH)
    home_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    work_id = conn.execute("SELECT id FROM station_aliases WHERE name = 'work'").fetchone()[0]
    conn.close()

    aliases_response = server_client.get("/explore?view=aliases")
    assert aliases_response.status_code == 200
    assert b'class="alias-combobox"' in aliases_response.data
    assert b'data-alias-required="true"' in aliases_response.data
    assert f'data-alias-id="{home_id}"'.encode() in aliases_response.data
    assert f'data-alias-id="{work_id}"'.encode() in aliases_response.data
    assert b'name="alias_id"' in aliases_response.data

    routes_response = server_client.get("/explore?view=routes")
    assert routes_response.status_code == 200
    assert b'class="alias-combobox endpoint-combobox"' in routes_response.data
    assert b'data-empty-means-all="true"' in routes_response.data
    assert f'data-endpoint-key="alias:{home_id}"'.encode() in routes_response.data
    assert f'data-endpoint-key="alias:{work_id}"'.encode() in routes_response.data
    assert b'id="explore-endpoint-key"' in routes_response.data
    assert b'<select id="explore-endpoint-key"' not in routes_response.data
    assert b'<select id="explore-endpoint"' in routes_response.data

    filtered_response = server_client.get("/explore?view=routes&alias_id=%d" % home_id)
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
    root_response = server_client.get("/")
    assert b'id="data-cleanup"' not in root_response.data
    assert b"1 ride card needing fixes" in root_response.data
    assert b'href="/fix"' in root_response.data
    issues_response = server_client.get("/fix")
    assert b'id="ride-cards"' in issues_response.data
    assert b"Ride cards needing fixes" in issues_response.data
    assert b"Something went wrong" in issues_response.data
    assert b"Raw card HTML snippet" in issues_response.data
    assert b"Clean into ride" in issues_response.data
    assert b"Discard" in issues_response.data

    conn = db.connect(server.DB_PATH)
    issue_id = conn.execute("SELECT id FROM import_issues WHERE status = 'pending'").fetchone()[0]
    conn.close()

    cleaned_response = server_client.post("/issues/%d/clean" % issue_id, follow_redirects=True)
    assert b"Issue cleaned into ride" in cleaned_response.data
    # The cleaned issue leaves the Fix queue and becomes a normalized ride.
    assert b"Something went wrong" not in cleaned_response.data
    assert b"Nothing to fix" in cleaned_response.data
    rides_response = server_client.get("/explore?view=rides")
    assert b">cleaned</span>" in rides_response.data
    assert b"Non-normalized cards" not in rides_response.data

    conn = db.connect(server.DB_PATH)
    status = conn.execute(
        "SELECT status FROM import_issues WHERE id = ?", (issue_id,)
    ).fetchone()[0]
    conn.close()
    assert status == "cleaned"

    upload(server_client, "collapsed.html")
    conn = db.connect(server.DB_PATH)
    pending_id = conn.execute("SELECT id FROM import_issues WHERE status = 'pending'").fetchone()[0]
    conn.close()
    discarded_response = server_client.post("/issues/%d/discard" % pending_id, follow_redirects=True)
    assert b"Issue discarded" in discarded_response.data

    conn = db.connect(server.DB_PATH)
    status = conn.execute(
        "SELECT status FROM import_issues WHERE id = ?", (pending_id,)
    ).fetchone()[0]
    conn.close()
    assert status == "discarded"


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

    routes_response = server_client.get("/explore?view=routes")
    assert routes_response.status_code == 200
    assert b'data-endpoint-key="station:Halsted St &amp; 69th St"' in routes_response.data
    assert b'data-label="Halsted St &amp; 69th St"' in routes_response.data
    assert b"unmapped" in routes_response.data
    assert b"trips" in routes_response.data
    assert b"routes" in routes_response.data

    station_key = "station:Halsted St & 69th St"
    filtered_response = server_client.get(
        "/explore?view=routes&endpoint_key=%s&endpoint=both" % quote(station_key, safe="")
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

    response = server_client.get("/explore?view=routes")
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

    after_response = server_client.get("/explore?view=routes&trend=" + quote("more after"))
    assert after_response.status_code == 200
    assert b"<table>" in after_response.data
    assert b"more after" in after_response.data
    assert b'class="trend after-mid"' in after_response.data
    assert b"0 before / 2 after" in after_response.data

    before_response = server_client.get("/explore?view=routes&trend=" + quote("more before"))
    assert before_response.status_code == 200
    assert b"<table>" not in before_response.data
    assert b"No routes match the current filters." in before_response.data

    even_response = server_client.get("/explore?view=routes&trend=" + quote("about even"))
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

    after_response = server_client.get("/explore?view=routes&period=after")
    assert after_response.status_code == 200
    assert b"<table>" in after_response.data
    assert b"<th>Rides</th>" in after_response.data
    assert b"<th>All-time rides</th>" not in after_response.data
    assert b"more after" in after_response.data
    assert b"0 before / 2 after" in after_response.data
    assert b"March 1, 2024" in after_response.data
    assert b"March 3, 2024" in after_response.data

    before_response = server_client.get("/explore?view=routes&period=before")
    assert before_response.status_code == 200
    assert b"<table>" not in before_response.data
    assert b"No routes match the current filters." in before_response.data

    all_response = server_client.get("/explore?view=routes&period=all")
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


def test_rides_page_shows_normalized_counts_and_aliases_without_duplicate_issues(server_client):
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

    response = server_client.get("/explore?view=rides")
    assert response.status_code == 200
    assert b'class="subtab active" href="/explore?view=rides"' in response.data
    assert b"Normalized rides" in response.data
    assert b"Non-normalized cards" not in response.data
    assert b"quarantined cards" not in response.data
    assert b'<span class="badge ok">3 rides</span>' in response.data
    assert b"Halsted St &amp; 63rd St" in response.data
    assert b"Halsted St &amp; 69th St" in response.data
    assert b'<span class="badge">home</span>' in response.data
    assert b'<span class="badge">work</span>' in response.data
    assert b"Something went wrong" not in response.data
    assert b"Showing: all imports" in response.data

    # The pending issue lives only on Fix data.
    fix_response = server_client.get("/fix")
    assert b"Something went wrong" in fix_response.data
    assert b">pending</span>" in fix_response.data
    assert b"error.html" in fix_response.data
    assert b'id="ride-cards"' in fix_response.data

    conn = db.connect(server.DB_PATH)
    error_import_id = conn.execute(
        "SELECT id FROM imports WHERE filename = 'error.html'"
    ).fetchone()[0]
    conn.close()

    filtered_response = server_client.get("/explore?view=rides&import_id=%d" % error_import_id)
    assert filtered_response.status_code == 200
    assert b'<span class="badge ok">0 rides</span>' in filtered_response.data
    assert b"Showing: error.html" in filtered_response.data
    assert b"Halsted St &amp; 63rd St" not in filtered_response.data
    assert b"Something went wrong" not in filtered_response.data


def test_rides_page_cleaned_issue_becomes_normalized_ride(server_client):
    upload(server_client, "error.html")
    conn = db.connect(server.DB_PATH)
    issue_id = conn.execute(
        "SELECT id FROM import_issues WHERE status = 'pending'"
    ).fetchone()[0]
    conn.close()

    server_client.post("/issues/%d/clean" % issue_id, follow_redirects=True)
    response = server_client.get("/explore?view=rides")
    assert b'<span class="badge ok">1 rides</span>' in response.data
    assert b">cleaned</span>" in response.data
    assert b">error</span>" in response.data
    assert b"Something went wrong" not in response.data
    assert b"Nothing to fix" in server_client.get("/fix").data


def test_rides_page_empty_section(server_client):
    response = server_client.get("/explore?view=rides")
    assert response.status_code == 200
    assert b'<span class="badge ok">0 rides</span>' in response.data
    assert b"No normalized rides match the current filter." in response.data
    assert b"quarantined cards" not in response.data


def test_rides_page_paginates_without_issue_section(server_client):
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

    response = server_client.get("/explore?view=rides&page=2&issue_page=2")
    assert response.status_code == 200
    assert "Showing 201\u2013" in response.get_data(as_text=True)
    assert "of 205 rides".encode("utf-8") in response.data
    assert b"page 2 of 2" in response.data
    assert b"issue_page=1" not in response.data
    assert b"quarantined cards" not in response.data
    assert b"205 ride cards needing fixes" in server_client.get("/fix").data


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
    # The four steps are Upload, Fix data, Explore, and Cost.
    assert b"Fix data" in response.data
    assert b"Upload" in response.data
    assert b"Explore" in response.data
    assert b"Cost" in response.data
    assert b'class="step-map-link"' not in response.data
    assert b'id="data-cleanup"' not in response.data
    # The top row offers Next right-aligned; Upload has no Back.
    assert b'class="wizard-next wizard-next-top"' in response.data
    assert b"Next: Fix data" in response.data
    assert b'class="wizard-back"' not in response.data
    assert b'class="wizard-bar"' in response.data
    # One dismissible first-run card replaces the old modal and checklist.
    assert b'class="card intro-card"' in response.data
    assert b'class="intro-dialog"' not in response.data
    assert b"Get started" in response.data


def test_wizard_intro_card_dismissal(server_client):
    response = server_client.get("/")
    assert b'class="card intro-card"' in response.data

    dismissed = server_client.post("/wizard/intro/dismiss", follow_redirects=True)
    assert dismissed.status_code == 200
    assert b'class="card intro-card"' not in dismissed.data

    # Start over clears step progress but does not resurface the intro card.
    server_client.get("/explore")
    server_client.post("/wizard/reset", follow_redirects=True)
    response = server_client.get("/")
    assert b'class="step visited"' not in response.data
    assert b'class="card intro-card"' not in response.data


def test_wizard_marks_visited_steps(server_client):
    server_client.get("/explore")
    response = server_client.get("/")
    # Visited steps become clickable links in the stepper.
    assert b'class="step visited" href="/explore"' in response.data
    # Steps beyond the visited one stay locked.
    assert b'class="step locked"' in response.data


def test_wizard_back_and_next_links(server_client):
    response = server_client.get("/explore")
    assert response.status_code == 200
    # Explore follows Fix data, so Back points to /fix.
    assert b'class="wizard-back wizard-back-top" href="/fix"' in response.data
    assert b'class="wizard-next wizard-next-top" href="/cost"' in response.data
    assert b"Next: Cost" in response.data
    assert b'class="wizard-back" href="/fix"' in response.data
    assert b'class="wizard-next" href="/cost"' in response.data

    fix_response = server_client.get("/fix")
    assert b'class="wizard-back wizard-back-top" href="/"' in fix_response.data
    assert b'class="wizard-next wizard-next-top" href="/explore"' in fix_response.data
    assert b"Next: Explore" in fix_response.data


def test_wizard_lenient_gating_allows_direct_urls(server_client):
    # Locked steps are still reachable by URL and mark themselves visited.
    response = server_client.get("/cost")
    assert response.status_code == 200
    response = server_client.get("/")
    assert b'class="step visited" href="/cost"' in response.data


def test_wizard_last_step_has_no_next_and_offers_reset(server_client):
    server_client.get("/explore")
    response = server_client.get("/cost")
    # Back is present (top and bottom); Next is gone everywhere.
    assert b'class="wizard-next"' not in response.data
    assert b'class="wizard-back"' in response.data
    assert b"end of the wizard" in response.data
    assert b"Start over" in response.data

    server_client.post("/wizard/reset", follow_redirects=True)
    response = server_client.get("/")
    # Reset clears all visited steps.
    assert b'class="step visited"' not in response.data


def test_legacy_page_urls_redirect_into_the_wizard(server_client):
    cases = {
        "/rides": "/explore?view=rides",
        "/routes": "/explore?view=routes",
        "/aliases": "/explore?view=aliases",
        "/issues": "/fix#ride-cards",
    }
    for url, target in cases.items():
        response = server_client.get(url)
        assert response.status_code == 302, url
        assert response.headers["Location"] == target, url


def test_explore_page_intro_paragraph_and_subtabs(server_client):
    response = server_client.get("/explore")
    assert response.status_code == 200
    assert b"Explore your data" in response.data
    # Rides is the default sub-view; stations moved to Fix data.
    assert b'class="subtab active" href="/explore?view=rides"' in response.data
    assert b'href="/explore?view=routes"' in response.data
    assert b'href="/explore?view=aliases"' in response.data
    assert b'href="/explore?view=stations"' not in response.data
    assert b"Stations to map" not in response.data
    # The unified filter row carries the familiar controls with a hidden view
    # and sits above the map card.
    assert b'name="view" value="rides"' in response.data
    assert b'name="route_mode"' in response.data
    assert b'name="endpoint_key"' in response.data
    assert b'name="trend"' in response.data
    assert b'name="period"' in response.data
    assert b'name="import_id"' in response.data
    assert response.data.index(b"explore-filter-form") < response.data.index(b'id="map-card"')
    assert b'name="pivot_date"' not in response.data
    assert b'id="map-card"' in response.data
    # Legacy stations URL redirects into Fix data.
    legacy = server_client.get("/explore?view=stations")
    assert legacy.status_code == 302
    assert legacy.headers["Location"] == "/fix#stations"

    routes_response = server_client.get("/explore?view=routes")
    assert b'class="subtab active" href="/explore?view=routes"' in routes_response.data

    aliases_response = server_client.get("/explore?view=aliases")
    assert b"interchangeable" in aliases_response.data


def test_scroll_restore_script_renders_on_every_page(server_client):
    # Scroll percentage preservation is wired into base.html, so every page
    # (wizard steps, explore views, hidden pages) loads the script.
    for url in ("/", "/fix", "/explore", "/cost"):
        response = server_client.get(url)
        assert response.status_code == 200
        assert b"scroll-restore.js" in response.data


def upload_with_city(client, fixture_name, city):
    client.get(f"/city/select?city={city}", follow_redirects=True)
    return client.post(
        "/upload",
        data={"file": (io.BytesIO(load_fixture(fixture_name).encode("utf-8")), fixture_name)},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def test_city_db_path_resolution(server_client):
    # Chicago uses DB_PATH verbatim; other cities use their own file beside it.
    base = Path(server.DB_PATH).parent
    assert server.city_db_path("chicago") == server.DB_PATH
    assert server.city_db_path("nyc") == str(base / "citibike.db")
    assert server.city_db_path("dc") == str(base / "capitalbikeshare.db")
    # Unknown cities fall back to the Chicago default.
    assert server.city_db_path("bogus") == server.DB_PATH


def test_city_pmtiles_path_resolution(server_client):
    original = server.PMTILES_PATH
    try:
        server.PMTILES_PATH = "/tmp/chicago.pmtiles"
        assert server.city_pmtiles_path("chicago") == "/tmp/chicago.pmtiles"
        assert server.city_pmtiles_path("nyc") == "/tmp/nyc.pmtiles"
        assert server.city_pmtiles_path("dc") == "/tmp/dc.pmtiles"

        # A *_simple.pmtiles base selects the simple archive names for siblings.
        server.PMTILES_PATH = "/tmp/chicago_simple.pmtiles"
        assert server.city_pmtiles_path("nyc") == "/tmp/nyc_simple.pmtiles"
        assert server.city_pmtiles_path("dc") == "/tmp/dc_simple.pmtiles"
    finally:
        server.PMTILES_PATH = original


def test_upload_with_city_creates_per_city_database(server_client):
    response = upload_with_city(server_client, "nyc_complete.html", "nyc")
    assert response.status_code == 200

    nyc_db = Path(server.DB_PATH).parent / "citibike.db"
    assert nyc_db.exists()
    conn = db.connect(nyc_db)
    row = conn.execute("SELECT city, filename FROM imports").fetchone()
    assert row["city"] == "nyc"
    assert row["filename"] == "nyc_complete.html"
    assert conn.execute("SELECT COUNT(*) FROM rides").fetchone()[0] == 1
    conn.close()

    # The Chicago database is never touched — per-city databases are isolated.
    assert not Path(server.DB_PATH).exists()

    # The header city switcher made nyc the active workspace before upload.
    with server_client.session_transaction() as sess:
        assert sess["city"] == "nyc"


def test_per_city_databases_are_isolated(server_client):
    upload_with_city(server_client, "complete.html", "chicago")
    upload_with_city(server_client, "nyc_complete.html", "nyc")
    upload_with_city(server_client, "dc_complete.html", "dc")

    chi = db.connect(server.DB_PATH)
    nyc = db.connect(Path(server.DB_PATH).parent / "citibike.db")
    dc = db.connect(Path(server.DB_PATH).parent / "capitalbikeshare.db")
    try:
        assert chi.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 1
        assert chi.execute("SELECT city FROM imports").fetchone()[0] == "chicago"
        assert nyc.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 1
        assert nyc.execute("SELECT city FROM imports").fetchone()[0] == "nyc"
        assert dc.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 1
        assert dc.execute("SELECT city FROM imports").fetchone()[0] == "dc"
    finally:
        chi.close()
        nyc.close()
        dc.close()


def test_city_select_route_switches_workspace(server_client):
    response = server_client.get("/city/select?city=nyc", follow_redirects=True)
    assert response.status_code == 200
    with server_client.session_transaction() as sess:
        assert sess["city"] == "nyc"
    # The switcher and pages reflect the newly active city.
    index = server_client.get("/")
    assert b"New York City" in index.data
    assert b"Citi Bike" in index.data


def test_city_select_rejects_unknown_city(server_client):
    server_client.get("/city/select?city=atlantis", follow_redirects=True)
    with server_client.session_transaction() as sess:
        # Unknown cities never set the session key; the default stays Chicago.
        assert sess.get("city") != "atlantis"


def test_upload_page_renders_city_picker_and_switcher(server_client):
    response = server_client.get("/")
    assert response.status_code == 200
    # The upload form carries a city picker defaulting to the active city.
    assert b'name="city"' in response.data
    assert b"Divvy" in response.data
    assert b"Citi Bike" in response.data
    assert b"Capital Bikeshare" in response.data
    # The compact switcher renders on every page via base.html.
    assert b"city-switcher" in response.data
