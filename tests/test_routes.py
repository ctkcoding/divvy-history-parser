from datetime import datetime

from app.aliases import assign_station, create_alias
from app.ingest import ingest_html
from app.routes import (
    alias_endpoint_key,
    canonical_pair,
    endpoint_options,
    get_routes,
    parse_ride_start_datetime,
    rebuild_routes,
    station_endpoint_key,
)
from tests.helpers import load_fixture


def setup_aliases(conn, fixture):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Example Ave & Sample St")
    assign_station(conn, work, "Test Rd & Demo Blvd")
    rebuild_routes(conn)
    return home, work


def setup_partial_aliases(conn, fixture):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    assign_station(conn, home, "Example Ave & Sample St")
    rebuild_routes(conn)
    return home


def test_routes_combine_both_directions(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    routes = get_routes(memory_db)
    assert len(routes) == 2
    assert routes[0]["endpoint_a_name"] == "home"
    assert routes[0]["endpoint_b_name"] == "work"
    assert routes[0]["ride_count"] == 2
    assert routes[1]["endpoint_a_name"] == "home"
    assert routes[1]["endpoint_b_name"] == "home"
    assert routes[1]["ride_count"] == 1


def test_routes_sorted_by_descending_frequency(memory_db):
    setup_aliases(memory_db, "routes.html")
    counts = [route["ride_count"] for route in get_routes(memory_db)]
    assert counts == sorted(counts, reverse=True)


def test_canonical_pair_uses_smaller_alias_first(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    route = get_routes(memory_db)[0]
    assert (route["endpoint_a_alias_id"], route["endpoint_b_alias_id"]) == canonical_pair(home, work)
    assert route["endpoint_a_alias_id"] < route["endpoint_b_alias_id"]
    assert route["endpoint_a_kind"] == "alias"
    assert route["endpoint_b_kind"] == "alias"


def test_endpoint_filter_start_and_end(memory_db):
    home, _ = setup_aliases(memory_db, "routes.html")
    home_key = alias_endpoint_key(home)
    start_routes = get_routes(memory_db, endpoint_key=home_key, endpoint="start")
    end_routes = get_routes(memory_db, endpoint_key=home_key, endpoint="end")
    assert len(start_routes) == 2
    assert len(end_routes) == 2


def test_endpoint_filter_excludes_routes_without_that_direction(memory_db):
    home, _ = setup_aliases(memory_db, "one_direction.html")
    home_key = alias_endpoint_key(home)
    assert len(get_routes(memory_db)) == 1
    assert get_routes(memory_db, endpoint_key=home_key, endpoint="start") == []
    assert len(get_routes(memory_db, endpoint_key=home_key, endpoint="end")) == 1


def test_both_endpoint_filter_returns_routes_touching_alias(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    home_both = get_routes(memory_db, endpoint_key=alias_endpoint_key(home), endpoint="both")
    work_both = get_routes(memory_db, endpoint_key=alias_endpoint_key(work), endpoint="both")
    assert len(home_both) == 2
    assert len(work_both) == 1


def test_both_endpoint_filter_includes_one_direction_routes(memory_db):
    home, _ = setup_aliases(memory_db, "one_direction.html")
    both_routes = get_routes(
        memory_db, endpoint_key=alias_endpoint_key(home), endpoint="both"
    )
    assert len(both_routes) == 1
    assert both_routes[0]["start_count"] == 0
    assert both_routes[0]["end_count"] == 1


def test_endpoint_filter_rows_include_direction_counts(memory_db):
    home, _ = setup_aliases(memory_db, "routes.html")
    home_key = alias_endpoint_key(home)
    start_routes = get_routes(memory_db, endpoint_key=home_key, endpoint="start")
    end_routes = get_routes(memory_db, endpoint_key=home_key, endpoint="end")

    home_work_start = next(
        route
        for route in start_routes
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "work"
    )
    assert home_work_start["ride_count"] == 2
    assert home_work_start["start_count"] == 1
    assert home_work_start["end_count"] == 1

    home_home_end = next(
        route
        for route in end_routes
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "home"
    )
    assert home_home_end["ride_count"] == 1
    assert home_home_end["start_count"] == 1
    assert home_home_end["end_count"] == 1


def test_duplicates_do_not_inflate_route_frequency(memory_db):
    home, work = setup_aliases(memory_db, "duplicate.html")
    routes = get_routes(memory_db)
    assert len(routes) == 1
    assert routes[0]["ride_count"] == 1
    assert (routes[0]["endpoint_a_alias_id"], routes[0]["endpoint_b_alias_id"]) == canonical_pair(
        home, work
    )
    duplicate_issue = memory_db.execute(
        "SELECT * FROM import_issues WHERE error_reason LIKE 'Duplicate ride%'"
    ).fetchone()
    assert duplicate_issue is not None


def test_routes_include_unmapped_station_endpoints(memory_db):
    setup_partial_aliases(memory_db, "routes.html")
    routes = get_routes(memory_db)
    assert len(routes) == 2

    home_station = routes[0]
    assert home_station["endpoint_a_name"] == "home"
    assert home_station["endpoint_a_kind"] == "alias"
    assert home_station["endpoint_b_name"] == "Test Rd & Demo Blvd"
    assert home_station["endpoint_b_kind"] == "station"
    assert home_station["endpoint_b_station_raw"] == "Test Rd & Demo Blvd"
    assert home_station["ride_count"] == 2

    home_home = routes[1]
    assert home_home["endpoint_a_name"] == "home"
    assert home_home["endpoint_b_name"] == "home"
    assert home_home["ride_count"] == 1


def test_unmapped_station_pair_route_is_canonical(memory_db):
    ingest_html("one_direction.html", load_fixture("one_direction.html"), conn=memory_db)
    rebuild_routes(memory_db)
    routes = get_routes(memory_db)
    assert len(routes) == 1
    route = routes[0]
    assert route["endpoint_a_name"] == "Example Ave & Sample St"
    assert route["endpoint_b_name"] == "Test Rd & Demo Blvd"
    assert route["endpoint_a_kind"] == "station"
    assert route["endpoint_b_kind"] == "station"
    assert route["endpoint_a_key"] == station_endpoint_key("Example Ave & Sample St")
    assert route["endpoint_b_key"] == station_endpoint_key("Test Rd & Demo Blvd")
    assert route["ride_count"] == 1


def test_unmapped_self_route(memory_db):
    ingest_html("routes.html", load_fixture("routes.html"), conn=memory_db)
    rebuild_routes(memory_db)
    routes = get_routes(memory_db)
    assert len(routes) == 2
    assert routes[0]["endpoint_a_name"] == "Example Ave & Sample St"
    assert routes[0]["endpoint_b_name"] == "Test Rd & Demo Blvd"
    assert routes[0]["ride_count"] == 2
    assert routes[1]["endpoint_a_name"] == "Example Ave & Sample St"
    assert routes[1]["endpoint_b_name"] == "Example Ave & Sample St"
    assert routes[1]["ride_count"] == 1


def test_endpoint_filter_for_unmapped_station(memory_db):
    setup_partial_aliases(memory_db, "routes.html")
    western_key = station_endpoint_key("Test Rd & Demo Blvd")

    both_routes = get_routes(memory_db, endpoint_key=western_key, endpoint="both")
    assert len(both_routes) == 1
    route = both_routes[0]
    assert route["endpoint_a_name"] == "home"
    assert route["endpoint_b_name"] == "Test Rd & Demo Blvd"
    assert route["ride_count"] == 2
    assert route["start_count"] == 1
    assert route["end_count"] == 1

    assert len(get_routes(memory_db, endpoint_key=western_key, endpoint="start")) == 1
    assert len(get_routes(memory_db, endpoint_key=western_key, endpoint="end")) == 1


def test_endpoint_options_include_aliases_and_unmapped_stations_sorted(memory_db):
    setup_partial_aliases(memory_db, "routes.html")
    create_alias(memory_db, "beach")
    rebuild_routes(memory_db)

    options = endpoint_options(memory_db)
    labels = [option["label"] for option in options]
    assert labels == ["home", "Test Rd & Demo Blvd", "beach"]

    home_option = options[0]
    assert home_option["kind"] == "alias"
    assert home_option["key"] == alias_endpoint_key(
        memory_db.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    )
    assert home_option["trip_count"] == 3
    assert home_option["route_count"] == 2

    western_option = options[1]
    assert western_option["kind"] == "station"
    assert western_option["key"] == station_endpoint_key("Test Rd & Demo Blvd")
    assert western_option["trip_count"] == 2
    assert western_option["route_count"] == 1

    beach_option = options[2]
    assert beach_option["kind"] == "alias"
    assert beach_option["trip_count"] == 0
    assert beach_option["route_count"] == 0


def test_parse_ride_start_datetime_handles_local_time():
    assert parse_ride_start_datetime("May 13, 2024", "Started at 10:09 AM") == datetime(
        2026, 11, 24, 16, 31
    )
    assert parse_ride_start_datetime("May 13, 2024", "Started at 12:05 AM") == datetime(
        2026, 11, 24, 0, 5
    )
    assert parse_ride_start_datetime("May 13, 2024", "Started at 12:05 PM") == datetime(
        2026, 11, 24, 12, 5
    )
    assert parse_ride_start_datetime(None, "Started at 10:09 AM") is None
    assert parse_ride_start_datetime("May 13, 2024", None) is None


def test_route_first_and_last_seen_metadata(memory_db):
    setup_aliases(memory_db, "routes.html")
    routes = get_routes(memory_db)
    home_work = routes[0]
    home_home = routes[1]

    assert home_work["first_seen"] == "2024-05-02 08:00"
    assert home_work["last_seen"] == "2024-05-13 16:31"
    assert home_work["first_seen"] <= home_work["last_seen"]

    assert home_home["first_seen"] == "2024-04-18 09:00"
    assert home_home["last_seen"] == "2024-04-18 09:00"


def test_route_metadata_ignores_import_timestamp(memory_db):
    setup_aliases(memory_db, "routes.html")
    imported_at = memory_db.execute("SELECT imported_at FROM imports").fetchone()[0]
    routes = get_routes(memory_db)
    assert routes[0]["first_seen"] != imported_at
    assert routes[0]["last_seen"] != imported_at
