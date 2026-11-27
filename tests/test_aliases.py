import pytest

from app.aliases import (
    assign_station,
    create_alias,
    delete_alias,
    list_aliases,
    migrate_strike_decisions,
    strike_migration_plan,
    unassign_station,
    unmapped_stations,
)
from app.ingest import ingest_html
from app.routes import get_routes, rebuild_routes, set_strike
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
    assert routes[0]["endpoint_a_name"] == "home"
    assert routes[0]["endpoint_b_name"] == "home"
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
    assert len(routes) == 2

    home_station = routes[0]
    assert home_station["endpoint_a_name"] == "home"
    assert home_station["endpoint_b_name"] == "Test Rd & Demo Blvd"
    assert home_station["endpoint_b_kind"] == "station"
    assert home_station["ride_count"] == 2

    home_home = routes[1]
    assert home_home["endpoint_a_name"] == "home"
    assert home_home["endpoint_b_name"] == "home"
    assert home_home["ride_count"] == 1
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
    assert len(routes) == 2

    home_station = routes[0]
    assert home_station["endpoint_a_name"] == "home"
    assert home_station["endpoint_b_name"] == "Test Rd & Demo Blvd"
    assert home_station["endpoint_b_kind"] == "station"
    assert home_station["ride_count"] == 2

    home_home = routes[1]
    assert home_home["endpoint_a_name"] == "home"
    assert home_home["endpoint_b_name"] == "home"
    assert home_home["ride_count"] == 1


def test_strike_migration_plan_assign_unmapped_station(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    rebuild_routes(memory_db)
    home_station = next(
        route for route in get_routes(memory_db) if route["ride_count"] == 2
    )
    set_strike(memory_db, home_station["id"], "no longer commuting")

    work = create_alias(memory_db, "work")
    plan = strike_migration_plan(
        memory_db, "Test Rd & Demo Blvd", work, "assign"
    )
    assert len(plan) == 1
    group = plan[0]
    assert group["new_label"] == "home ↔ work"
    assert len(group["old_routes"]) == 1
    assert group["old_routes"][0]["old_label"] == "home ↔ Test Rd & Demo Blvd"
    assert group["old_routes"][0]["reason"] == "no longer commuting"

    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    migrate_strike_decisions(memory_db, plan)

    migrated = next(
        route
        for route in get_routes(memory_db)
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "work"
    )
    assert migrated["struck"] == 1
    assert migrated["reason"] == "no longer commuting"
    assert migrated["ride_count"] == 2


def test_strike_migration_skips_route_that_still_exists(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, home, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    home_home = next(
        route for route in get_routes(memory_db) if route["ride_count"] == 3
    )
    set_strike(memory_db, home_home["id"], "walk instead")

    work = create_alias(memory_db, "work")
    plan = strike_migration_plan(
        memory_db, "Test Rd & Demo Blvd", work, "reassign"
    )
    assert plan == []

    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    routes = get_routes(memory_db)
    home_home_after = next(
        route
        for route in routes
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "home"
    )
    assert home_home_after["struck"] == 1
    assert home_home_after["reason"] == "walk instead"


def test_strike_migration_plan_reassign_and_migrate(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    home_work = next(
        route for route in get_routes(memory_db) if route["ride_count"] == 2
    )
    set_strike(memory_db, home_work["id"], "prefer walking")

    beach = create_alias(memory_db, "beach")
    plan = strike_migration_plan(
        memory_db, "Test Rd & Demo Blvd", beach, "reassign"
    )
    assert len(plan) == 1
    assert plan[0]["new_label"] == "home ↔ beach"
    assert plan[0]["old_routes"][0]["reason"] == "prefer walking"

    assign_station(memory_db, beach, "Test Rd & Demo Blvd")
    migrate_strike_decisions(memory_db, plan)
    migrated = next(
        route
        for route in get_routes(memory_db)
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "beach"
    )
    assert migrated["struck"] == 1
    assert migrated["reason"] == "prefer walking"


def test_strike_migration_plan_unassign_and_migrate(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    home_work = next(
        route for route in get_routes(memory_db) if route["ride_count"] == 2
    )
    set_strike(memory_db, home_work["id"], "no longer needed")

    plan = strike_migration_plan(
        memory_db, "Test Rd & Demo Blvd", None, "unassign"
    )
    assert len(plan) == 1
    assert plan[0]["new_label"] == "home ↔ Test Rd & Demo Blvd"
    assert plan[0]["old_routes"][0]["reason"] == "no longer needed"

    unassign_station(memory_db, "Test Rd & Demo Blvd")
    migrate_strike_decisions(memory_db, plan)
    migrated = next(
        route
        for route in get_routes(memory_db)
        if route["endpoint_a_name"] == "home"
        and route["endpoint_b_name"] == "Test Rd & Demo Blvd"
    )
    assert migrated["struck"] == 1
    assert migrated["reason"] == "no longer needed"


def test_migrate_strike_decisions_combines_unique_reasons(memory_db):
    ingest(memory_db, "routes.html")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    route = next(
        route for route in get_routes(memory_db) if route["ride_count"] == 2
    )

    plan = [
        {
            "new_pair": (route["endpoint_a_key"], route["endpoint_b_key"]),
            "new_label": "home ↔ work",
            "old_routes": [
                {"old_label": "old A", "reason": "reason one"},
                {"old_label": "old B", "reason": "reason two"},
                {"old_label": "old C", "reason": "reason one"},
            ],
        }
    ]
    migrate_strike_decisions(memory_db, plan)
    migrated = next(
        route for route in get_routes(memory_db) if route["ride_count"] == 2
    )
    assert migrated["struck"] == 1
    assert migrated["reason"] == "reason one; reason two"
