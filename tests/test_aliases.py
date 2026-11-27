import pytest

from app.aliases import (
    assign_station,
    create_alias,
    delete_alias,
    list_aliases,
    unassign_station,
    unmapped_stations,
)
from app.ingest import ingest_html
from app.routes import get_routes, rebuild_routes
from tests.helpers import load_fixture


def ingest(conn, fixture):
    return ingest_html(fixture, load_fixture(fixture), conn=conn)


def test_alias_supports_multiple_stations(memory_db):
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, home, "Test Rd & Demo Blvd")
    aliases = list_aliases(memory_db)
    assert aliases[0]["name"] == "home"
    assert set(aliases[0]["stations"]) == {
        "Example Ave & Sample St",
        "Test Rd & Demo Blvd",
    }


def test_station_belongs_to_exactly_one_alias(memory_db):
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Example Ave & Sample St")
    rows = memory_db.execute(
        "SELECT alias_id FROM alias_stations WHERE station_raw = ?",
        ("Example Ave & Sample St",),
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["alias_id"] == work


def test_unmapped_stations_shown_and_mapped(memory_db):
    ingest(memory_db, "complete.html")
    unmapped = unmapped_stations(memory_db)
    names = {row["station_raw"] for row in unmapped}
    assert names == {"Example Ave & Sample St", "Test Rd & Demo Blvd"}

    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    unmapped_after = {row["station_raw"] for row in unmapped_stations(memory_db)}
    assert unmapped_after == {"Test Rd & Demo Blvd"}


def test_duplicate_alias_name_rejected(memory_db):
    create_alias(memory_db, "home")
    with pytest.raises(ValueError, match="already exists"):
        create_alias(memory_db, "home")


def test_alias_reassignment_recomputes_routes(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    assert len(get_routes(memory_db)) == 2

    assign_station(memory_db, home, "Test Rd & Demo Blvd")
    routes = get_routes(memory_db)
    assert len(routes) == 1
    assert routes[0]["alias_a_name"] == "home"
    assert routes[0]["alias_b_name"] == "home"
    assert routes[0]["ride_count"] == 3


def test_unassign_station_recomputes_routes(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    assert len(get_routes(memory_db)) == 2

    unassign_station(memory_db, "Test Rd & Demo Blvd")
    routes = get_routes(memory_db)
    assert len(routes) == 1
    assert routes[0]["alias_a_name"] == "home"
    assert routes[0]["alias_b_name"] == "home"
    assert routes[0]["ride_count"] == 1
    assert "Test Rd & Demo Blvd" in {
        row["station_raw"] for row in unmapped_stations(memory_db)
    }


def test_unassign_station_requires_mapped_station(memory_db):
    with pytest.raises(ValueError, match="is not mapped"):
        unassign_station(memory_db, "Example Ave & Sample St")


def test_delete_alias_recomputes_routes(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    assert len(get_routes(memory_db)) == 2

    delete_alias(memory_db, work)
    routes = get_routes(memory_db)
    assert len(routes) == 1
    assert routes[0]["alias_a_name"] == "home"
    assert routes[0]["alias_b_name"] == "home"
