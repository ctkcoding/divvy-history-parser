import pytest

from app.aliases import assign_station, create_alias
from app.ingest import ingest_html
from app.routes import get_active_routes, get_routes, rebuild_routes, set_strike, undo_strike
from tests.helpers import load_fixture


def setup_routes(conn):
    ingest_html("routes.html", load_fixture("routes.html"), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Example Ave & Sample St")
    assign_station(conn, work, "Test Rd & Demo Blvd")
    rebuild_routes(conn)
    routes = get_routes(conn)
    return routes[0], routes[1]


def test_strike_persists_reason_and_excludes_future_routes(memory_db):
    home_work, home_home = setup_routes(memory_db)
    set_strike(memory_db, home_work["id"], "no longer commuting")

    routes = get_routes(memory_db)
    struck = next(route for route in routes if route["id"] == home_work["id"])
    assert struck["struck"] == 1
    assert struck["reason"] == "no longer commuting"
    assert struck["ride_count"] == 2  # historical frequency remains visible

    active_ids = {route["id"] for route in get_active_routes(memory_db)}
    assert home_work["id"] not in active_ids
    assert home_home["id"] in active_ids


def test_strike_is_undoable(memory_db):
    home_work, _ = setup_routes(memory_db)
    set_strike(memory_db, home_work["id"], "prefer walking")
    undo_strike(memory_db, home_work["id"])
    route = next(r for r in get_routes(memory_db) if r["id"] == home_work["id"])
    assert route["struck"] == 0
    assert route["reason"] is None
    assert route["ride_count"] == 2
    assert home_work["id"] in {r["id"] for r in get_active_routes(memory_db)}


def test_strike_missing_route_rejected(memory_db):
    with pytest.raises(ValueError, match="does not exist"):
        set_strike(memory_db, 999, "missing")
