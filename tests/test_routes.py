from app.aliases import assign_station, create_alias
from app.ingest import ingest_html
from app.routes import canonical_pair, get_routes, rebuild_routes
from tests.helpers import load_fixture


def setup_aliases(conn, fixture):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Example Ave & Sample St")
    assign_station(conn, work, "Test Rd & Demo Blvd")
    rebuild_routes(conn)
    return home, work


def test_routes_combine_both_directions(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    routes = get_routes(memory_db)
    assert len(routes) == 2
    assert routes[0]["alias_a_name"] == "home"
    assert routes[0]["alias_b_name"] == "work"
    assert routes[0]["ride_count"] == 2
    assert routes[1]["alias_a_name"] == "home"
    assert routes[1]["alias_b_name"] == "home"
    assert routes[1]["ride_count"] == 1


def test_routes_sorted_by_descending_frequency(memory_db):
    setup_aliases(memory_db, "routes.html")
    counts = [route["ride_count"] for route in get_routes(memory_db)]
    assert counts == sorted(counts, reverse=True)


def test_canonical_pair_uses_smaller_alias_first(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    route = get_routes(memory_db)[0]
    assert (route["alias_a_id"], route["alias_b_id"]) == canonical_pair(home, work)
    assert route["alias_a_id"] < route["alias_b_id"]


def test_endpoint_filter_start_and_end(memory_db):
    home, _ = setup_aliases(memory_db, "routes.html")
    start_routes = get_routes(memory_db, endpoint_alias_id=home, endpoint="start")
    end_routes = get_routes(memory_db, endpoint_alias_id=home, endpoint="end")
    assert len(start_routes) == 2
    assert len(end_routes) == 2


def test_endpoint_filter_excludes_routes_without_that_direction(memory_db):
    home, _ = setup_aliases(memory_db, "one_direction.html")
    assert len(get_routes(memory_db)) == 1
    assert get_routes(memory_db, endpoint_alias_id=home, endpoint="start") == []
    assert len(get_routes(memory_db, endpoint_alias_id=home, endpoint="end")) == 1


def test_both_endpoint_filter_returns_routes_touching_alias(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    home_both = get_routes(memory_db, endpoint_alias_id=home, endpoint="both")
    work_both = get_routes(memory_db, endpoint_alias_id=work, endpoint="both")
    assert len(home_both) == 2
    assert len(work_both) == 1


def test_both_endpoint_filter_includes_one_direction_routes(memory_db):
    home, _ = setup_aliases(memory_db, "one_direction.html")
    both_routes = get_routes(memory_db, endpoint_alias_id=home, endpoint="both")
    assert len(both_routes) == 1
    assert both_routes[0]["start_count"] == 0
    assert both_routes[0]["end_count"] == 1


def test_endpoint_filter_rows_include_direction_counts(memory_db):
    home, _ = setup_aliases(memory_db, "routes.html")
    start_routes = get_routes(memory_db, endpoint_alias_id=home, endpoint="start")
    end_routes = get_routes(memory_db, endpoint_alias_id=home, endpoint="end")

    home_work_start = next(
        route
        for route in start_routes
        if route["alias_a_name"] == "home" and route["alias_b_name"] == "work"
    )
    assert home_work_start["ride_count"] == 2
    assert home_work_start["start_count"] == 1
    assert home_work_start["end_count"] == 1

    home_home_end = next(
        route
        for route in end_routes
        if route["alias_a_name"] == "home" and route["alias_b_name"] == "home"
    )
    assert home_home_end["ride_count"] == 1
    assert home_home_end["start_count"] == 1
    assert home_home_end["end_count"] == 1


def test_duplicates_do_not_inflate_route_frequency(memory_db):
    home, work = setup_aliases(memory_db, "duplicate.html")
    routes = get_routes(memory_db)
    assert len(routes) == 1
    assert routes[0]["ride_count"] == 1
    assert (routes[0]["alias_a_id"], routes[0]["alias_b_id"]) == canonical_pair(home, work)
    duplicate_issue = memory_db.execute(
        "SELECT * FROM import_issues WHERE error_reason LIKE 'Duplicate ride%'"
    ).fetchone()
    assert duplicate_issue is not None


def test_route_first_and_last_seen_metadata(memory_db):
    setup_aliases(memory_db, "routes.html")
    route = get_routes(memory_db)[0]
    assert route["first_seen"]
    assert route["last_seen"]
    assert route["first_seen"] <= route["last_seen"]
