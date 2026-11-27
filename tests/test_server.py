import io
from pathlib import Path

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
    assert b"May 13, 2024 10:09 AM" in routes_response.data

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
        data={"alias_id": home_id, "station_raw": "Example Ave & Sample St"},
        follow_redirects=True,
    )
    server_client.post(
        "/aliases/assign",
        data={"alias_id": work_id, "station_raw": "Test Rd & Demo Blvd"},
        follow_redirects=True,
    )

    aliases_response = server_client.get("/aliases")
    assert b"Reassign" in aliases_response.data
    assert b"Unmap" in aliases_response.data

    reassign_response = server_client.post(
        "/aliases/reassign",
        data={"alias_id": home_id, "station_raw": "Test Rd & Demo Blvd"},
        follow_redirects=True,
    )
    assert b"Reassigned" in reassign_response.data

    conn = db.connect(server.DB_PATH)
    alias_id = conn.execute(
        "SELECT alias_id FROM alias_stations WHERE station_raw = ?",
        ("Test Rd & Demo Blvd",),
    ).fetchone()[0]
    conn.close()
    assert alias_id == home_id

    unassign_response = server_client.post(
        "/aliases/unassign",
        data={"station_raw": "Test Rd & Demo Blvd"},
        follow_redirects=True,
    )
    assert b"Unmapped" in unassign_response.data

    conn = db.connect(server.DB_PATH)
    mapped = conn.execute(
        "SELECT COUNT(*) FROM alias_stations WHERE station_raw = ?",
        ("Test Rd & Demo Blvd",),
    ).fetchone()[0]
    conn.close()
    assert mapped == 0

    aliases_response = server_client.get("/aliases")
    assert b"Test Rd &amp; Demo Blvd" in aliases_response.data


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
    assert b'class="alias-combobox"' in routes_response.data
    assert b'data-empty-means-all="true"' in routes_response.data
    assert f'data-alias-id="{home_id}"'.encode() in routes_response.data
    assert f'data-alias-id="{work_id}"'.encode() in routes_response.data
    assert b'id="route-alias"' in routes_response.data
    assert b'<select id="route-alias"' not in routes_response.data
    assert b'<select id="route-endpoint"' in routes_response.data

    filtered_response = server_client.get("/routes?alias_id=%d" % home_id)
    assert filtered_response.status_code == 200
    assert b'value="home"' in filtered_response.data
    assert f'value="{home_id}"'.encode() in filtered_response.data


def test_alias_assign_without_alias_id_is_rejected(server_client):
    upload(server_client, "routes.html")
    response = server_client.post(
        "/aliases/assign",
        data={"station_raw": "Example Ave & Sample St"},
        follow_redirects=True,
    )
    assert b"Choose an alias before submitting." in response.data

    conn = db.connect(server.DB_PATH)
    mapped = conn.execute(
        "SELECT COUNT(*) FROM alias_stations WHERE station_raw = ?",
        ("Example Ave & Sample St",),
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
