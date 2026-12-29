from datetime import datetime, timedelta

from app import db
from app.aliases import assign_station, create_alias
from app.ingest import ingest_html
from app.routes import (
    MAX_EXAMPLE_STATIONS,
    ROUTES_FINGERPRINT_KEY,
    alias_endpoint_key,
    canonical_endpoint_pair,
    canonical_pair,
    endpoint_options,
    endpoint_counts,
    enrich_route_period_stats,
    frequency_tier,
    get_routes,
    trend_color_class,
    parse_ride_start_datetime,
    rebuild_routes,
    rebuild_routes_if_needed,
    route_period_stats,
    routes_are_current,
    station_endpoint_key,
    trim_routes_for_period,
)
from tests.helpers import load_fixture

TEST_PIVOT = datetime(2025, 7, 1)


def set_test_pivot(conn):
    db.set_setting(conn, "routes_pivot_date", TEST_PIVOT.strftime("%Y-%m-%d"))


def setup_aliases(conn, fixture):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Halsted St & 63rd St")
    assign_station(conn, work, "Halsted St & 69th St")
    rebuild_routes(conn)
    return home, work


def setup_partial_aliases(conn, fixture):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    assign_station(conn, home, "Halsted St & 63rd St")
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
    assert home_station["endpoint_b_name"] == "Halsted St & 69th St"
    assert home_station["endpoint_b_kind"] == "station"
    assert home_station["endpoint_b_station_raw"] == "Halsted St & 69th St"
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
    assert route["endpoint_a_name"] == "Halsted St & 63rd St"
    assert route["endpoint_b_name"] == "Halsted St & 69th St"
    assert route["endpoint_a_kind"] == "station"
    assert route["endpoint_b_kind"] == "station"
    assert route["endpoint_a_key"] == station_endpoint_key("Halsted St & 63rd St")
    assert route["endpoint_b_key"] == station_endpoint_key("Halsted St & 69th St")
    assert route["ride_count"] == 1


def test_unmapped_self_route(memory_db):
    ingest_html("routes.html", load_fixture("routes.html"), conn=memory_db)
    rebuild_routes(memory_db)
    routes = get_routes(memory_db)
    assert len(routes) == 2
    assert routes[0]["endpoint_a_name"] == "Halsted St & 63rd St"
    assert routes[0]["endpoint_b_name"] == "Halsted St & 69th St"
    assert routes[0]["ride_count"] == 2
    assert routes[1]["endpoint_a_name"] == "Halsted St & 63rd St"
    assert routes[1]["endpoint_b_name"] == "Halsted St & 63rd St"
    assert routes[1]["ride_count"] == 1


def test_endpoint_filter_for_unmapped_station(memory_db):
    setup_partial_aliases(memory_db, "routes.html")
    western_key = station_endpoint_key("Halsted St & 69th St")

    both_routes = get_routes(memory_db, endpoint_key=western_key, endpoint="both")
    assert len(both_routes) == 1
    route = both_routes[0]
    assert route["endpoint_a_name"] == "home"
    assert route["endpoint_b_name"] == "Halsted St & 69th St"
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
    assert labels == ["home", "Halsted St & 69th St", "beach"]

    home_option = options[0]
    assert home_option["kind"] == "alias"
    assert home_option["key"] == alias_endpoint_key(
        memory_db.execute("SELECT id FROM station_aliases WHERE name = 'home'").fetchone()[0]
    )
    assert home_option["trip_count"] == 3
    assert home_option["route_count"] == 2

    western_option = options[1]
    assert western_option["kind"] == "station"
    assert western_option["key"] == station_endpoint_key("Halsted St & 69th St")
    assert western_option["trip_count"] == 2
    assert western_option["route_count"] == 1

    beach_option = options[2]
    assert beach_option["kind"] == "alias"
    assert beach_option["trip_count"] == 0
    assert beach_option["route_count"] == 0


def test_parse_ride_start_datetime_handles_local_time():
    assert parse_ride_start_datetime("March 3, 2024", "Started at 5:15 PM") == datetime(
        2024, 3, 3, 17, 15
    )
    assert parse_ride_start_datetime("March 3, 2024", "Started at 12:05 AM") == datetime(
        2024, 3, 3, 0, 5
    )
    assert parse_ride_start_datetime("March 3, 2024", "Started at 12:05 PM") == datetime(
        2024, 3, 3, 12, 5
    )
    assert parse_ride_start_datetime(None, "Started at 5:15 PM") is None
    assert parse_ride_start_datetime("March 3, 2024", None) is None


def test_route_first_and_last_seen_metadata(memory_db):
    setup_aliases(memory_db, "routes.html")
    routes = get_routes(memory_db)
    home_work = routes[0]
    home_home = routes[1]

    assert home_work["first_seen"] == "2024-03-02 08:00"
    assert home_work["last_seen"] == "2024-03-03 17:15"
    assert home_work["first_seen"] <= home_work["last_seen"]

    assert home_home["first_seen"] == "2024-03-01 09:00"
    assert home_home["last_seen"] == "2024-03-01 09:00"


def test_route_metadata_ignores_import_timestamp(memory_db):
    setup_aliases(memory_db, "routes.html")
    imported_at = memory_db.execute("SELECT imported_at FROM imports").fetchone()[0]
    routes = get_routes(memory_db)
    assert routes[0]["first_seen"] != imported_at
    assert routes[0]["last_seen"] != imported_at


def add_period_import(conn, filename="period-test"):
    conn.execute(
        "INSERT INTO imports (filename, html_hash) VALUES (?, ?)",
        (filename, filename + "-hash"),
    )
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def add_period_ride(
    conn,
    import_id,
    when,
    start_station_raw,
    end_station_raw,
    dedup_key,
    start_time_raw="Started at 12:00 AM",
):
    conn.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, details_status, dedup_key
        ) VALUES (?, ?, ?, ?, ?, 'complete', ?)
        """,
        (
            import_id,
            when.strftime("%B %d, %Y"),
            start_station_raw,
            start_time_raw,
            end_station_raw,
            dedup_key,
        ),
    )


def setup_period_aliases(conn):
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Halsted St & 63rd St")
    assign_station(conn, work, "Halsted St & 69th St")
    return home, work


def test_route_period_stats_normalizes_counts(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db)
    home, work = setup_period_aliases(memory_db)
    earliest = TEST_PIVOT - timedelta(days=365)
    latest = TEST_PIVOT + timedelta(days=180)

    for index in range(20):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"home-work-before-{index}",
        )
    for index in range(20):
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"home-work-after-{index}",
        )
    for index in range(20):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 63rd St",
            "Halsted St & 63rd St",
            f"home-home-before-{index}",
        )
    for index in range(2):
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 63rd St",
            "Halsted St & 63rd St",
            f"home-home-after-{index}",
        )

    rebuild_routes(memory_db)
    stats = route_period_stats(memory_db)
    assert stats["before_days"] == 365
    assert stats["after_days"] == 180

    home_work = canonical_endpoint_pair(
        alias_endpoint_key(home), alias_endpoint_key(work)
    )
    home_home = canonical_endpoint_pair(
        alias_endpoint_key(home), alias_endpoint_key(home)
    )

    assert stats["routes"][home_work]["rides_before_pivot"] == 20
    assert stats["routes"][home_work]["rides_after_pivot"] == 20
    assert stats["routes"][home_work]["trend"] == "more after"

    assert stats["routes"][home_home]["rides_before_pivot"] == 20
    assert stats["routes"][home_home]["rides_after_pivot"] == 2
    assert stats["routes"][home_home]["trend"] == "more before"

    assert stats["routes"][home_work]["before_first_seen"] == "2024-07-01 00:00"
    assert stats["routes"][home_work]["before_last_seen"] == "2024-07-01 00:00"
    assert stats["routes"][home_work]["after_first_seen"] == "2025-12-28 00:00"
    assert stats["routes"][home_work]["after_last_seen"] == "2025-12-28 00:00"


def test_route_period_stats_marks_even_rates(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db, "period-even")
    home, work = setup_period_aliases(memory_db)
    earliest = TEST_PIVOT - timedelta(days=180)
    latest = TEST_PIVOT + timedelta(days=180)

    add_period_ride(
        memory_db,
        import_id,
        earliest,
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
        "home-work-even-before",
    )
    add_period_ride(
        memory_db,
        import_id,
        latest,
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
        "home-work-even-after",
    )

    rebuild_routes(memory_db)
    stats = route_period_stats(memory_db)
    assert stats["before_days"] == 180
    assert stats["after_days"] == 180

    home_work = canonical_endpoint_pair(
        alias_endpoint_key(home), alias_endpoint_key(work)
    )
    assert stats["routes"][home_work]["trend"] == "about even"
    assert stats["routes"][home_work]["trend_tier"] == "grey"
    assert stats["routes"][home_work]["trend_class"] == "even-low"


def test_route_period_stats_ranks_even_routes_by_frequency(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db, "period-even-ranks")
    home, work = setup_period_aliases(memory_db)
    earliest = TEST_PIVOT - timedelta(days=180)
    latest = TEST_PIVOT + timedelta(days=180)

    add_period_ride(
        memory_db,
        import_id,
        earliest,
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
        "even-low-before",
    )
    add_period_ride(
        memory_db,
        import_id,
        latest,
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
        "even-low-after",
    )

    for index in range(3):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 69th St",
            "Halsted St & 69th St",
            f"even-high-before-{index}",
        )
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 69th St",
            "Halsted St & 69th St",
            f"even-high-after-{index}",
        )

    rebuild_routes(memory_db)
    stats = route_period_stats(memory_db)
    home_work = canonical_endpoint_pair(
        alias_endpoint_key(home), alias_endpoint_key(work)
    )
    work_work = canonical_endpoint_pair(
        alias_endpoint_key(work), alias_endpoint_key(work)
    )

    assert stats["routes"][home_work]["trend"] == "about even"
    assert stats["routes"][home_work]["trend_class"] == "even-low"
    assert stats["routes"][work_work]["trend"] == "about even"
    assert stats["routes"][work_work]["trend_class"] == "even-high"


def test_trim_routes_for_period_trims_counts_and_dates(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db, "period-trim")
    home, work = setup_period_aliases(memory_db)
    earliest = TEST_PIVOT - timedelta(days=365)
    before_later = earliest + timedelta(days=30)
    latest = TEST_PIVOT + timedelta(days=180)

    for index in range(10):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"trim-home-work-before-early-{index}",
        )
    for index in range(10):
        add_period_ride(
            memory_db,
            import_id,
            before_later,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"trim-home-work-before-later-{index}",
        )
    for index in range(10):
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"trim-home-work-after-{index}",
        )

    for index in range(20):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 63rd St",
            "Halsted St & 63rd St",
            f"trim-home-home-before-{index}",
        )
    for index in range(2):
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 63rd St",
            "Halsted St & 63rd St",
            f"trim-home-home-after-{index}",
        )

    for index in range(3):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 69th St",
            "Halsted St & 69th St",
            f"trim-work-work-before-{index}",
        )

    rebuild_routes(memory_db)
    stats = route_period_stats(memory_db)
    routes = enrich_route_period_stats(get_routes(memory_db), stats)

    after_routes = trim_routes_for_period(routes, "after")
    assert len(after_routes) == 2
    assert all(route["ride_count"] == route["rides_after_pivot"] for route in after_routes)
    assert all(route["first_seen"] == route["after_first_seen"] for route in after_routes)
    assert all(route["last_seen"] == route["after_last_seen"] for route in after_routes)
    assert not any(
        route["endpoint_a_key"] == alias_endpoint_key(work)
        and route["endpoint_b_key"] == alias_endpoint_key(work)
        for route in after_routes
    )

    home_work = next(
        route
        for route in after_routes
        if route["endpoint_a_key"] == alias_endpoint_key(home)
        and route["endpoint_b_key"] == alias_endpoint_key(work)
    )
    assert home_work["ride_count"] == 10
    assert home_work["first_seen"] == "2025-12-28 00:00"
    assert home_work["last_seen"] == "2025-12-28 00:00"
    assert home_work["rides_before_pivot"] == 20
    assert home_work["rides_after_pivot"] == 10

    before_routes = trim_routes_for_period(routes, "before")
    assert len(before_routes) == 3
    assert all(route["ride_count"] == route["rides_before_pivot"] for route in before_routes)
    assert all(route["first_seen"] == route["before_first_seen"] for route in before_routes)
    assert all(route["last_seen"] == route["before_last_seen"] for route in before_routes)

    home_work = next(
        route
        for route in before_routes
        if route["endpoint_a_key"] == alias_endpoint_key(home)
        and route["endpoint_b_key"] == alias_endpoint_key(work)
    )
    assert home_work["ride_count"] == 20
    assert home_work["first_seen"] == "2024-07-01 00:00"
    assert home_work["last_seen"] == "2024-07-31 00:00"


def test_endpoint_counts_are_period_aware(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db, "period-endpoint")
    home, work = setup_period_aliases(memory_db)
    earliest = TEST_PIVOT - timedelta(days=365)
    latest = TEST_PIVOT + timedelta(days=180)

    for index in range(2):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"endpoint-before-{index}",
        )
    for index in range(3):
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"endpoint-after-{index}",
        )

    rebuild_routes(memory_db)
    pair = canonical_endpoint_pair(
        alias_endpoint_key(home), alias_endpoint_key(work)
    )

    before_counts = endpoint_counts(memory_db, alias_endpoint_key(home), period="before")
    assert before_counts[pair]["start_count"] == 2
    assert before_counts[pair]["end_count"] == 0

    after_counts = endpoint_counts(memory_db, alias_endpoint_key(home), period="after")
    assert after_counts[pair]["start_count"] == 3
    assert after_counts[pair]["end_count"] == 0

    after_routes = get_routes(
        memory_db,
        endpoint_key=alias_endpoint_key(home),
        endpoint="start",
        period="after",
    )
    assert len(after_routes) == 1
    assert after_routes[0]["start_count"] == 3
    assert after_routes[0]["ride_count"] == 5


def test_route_period_stats_includes_unmapped_station(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db, "period-station")
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Halsted St & 63rd St")
    earliest = TEST_PIVOT - timedelta(days=365)
    latest = TEST_PIVOT + timedelta(days=180)

    add_period_ride(
        memory_db,
        import_id,
        earliest,
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
        "home-station-before",
    )
    add_period_ride(
        memory_db,
        import_id,
        latest,
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
        "home-station-after",
    )

    rebuild_routes(memory_db)
    stats = route_period_stats(memory_db)
    pair = canonical_endpoint_pair(
        alias_endpoint_key(home),
        station_endpoint_key("Halsted St & 69th St"),
    )
    assert stats["routes"][pair]["rides_before_pivot"] == 1
    assert stats["routes"][pair]["rides_after_pivot"] == 1
    assert stats["routes"][pair]["trend"] == "more after"


def test_enrich_route_period_stats_adds_fields(memory_db):
    set_test_pivot(memory_db)
    import_id = add_period_import(memory_db, "period-enrich")
    home, work = setup_period_aliases(memory_db)
    earliest = TEST_PIVOT - timedelta(days=365)
    latest = TEST_PIVOT + timedelta(days=180)

    for index in range(10):
        add_period_ride(
            memory_db,
            import_id,
            earliest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"enrich-before-{index}",
        )
    for index in range(3):
        add_period_ride(
            memory_db,
            import_id,
            latest,
            "Halsted St & 63rd St",
            "Halsted St & 69th St",
            f"enrich-after-{index}",
        )

    rebuild_routes(memory_db)
    stats = route_period_stats(memory_db)
    routes = enrich_route_period_stats(get_routes(memory_db), stats)
    assert all(
        "trend" in route and "trend_tier" in route and "trend_class" in route
        for route in routes
    )

    filtered = enrich_route_period_stats(
        get_routes(
            memory_db, endpoint_key=alias_endpoint_key(home), endpoint="both"
        ),
        stats,
    )
    assert filtered
    assert all("rides_before_pivot" in route for route in filtered)


def test_frequency_tier_uses_distinct_levels():
    levels = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0]
    assert frequency_tier(1.0, levels) == "grey"
    assert frequency_tier(5.0, levels) == "light-green"
    assert frequency_tier(9.0, levels) == "deep-green"
    assert frequency_tier(1.0, [1.0]) == "light-green"
    assert frequency_tier(1.0, [1.0, 2.0]) == "light-green"


def test_trend_color_class_maps_trend_and_tier():
    assert trend_color_class("more before", "grey") == "before-low"
    assert trend_color_class("more before", "light-green") == "before-mid"
    assert trend_color_class("more before", "deep-green") == "before-high"
    assert trend_color_class("more after", "grey") == "after-low"
    assert trend_color_class("more after", "light-green") == "after-mid"
    assert trend_color_class("more after", "deep-green") == "after-high"
    assert trend_color_class("about even", "grey") == "even-low"
    assert trend_color_class("about even", "light-green") == "even-high"
    assert trend_color_class("about even", "deep-green") == "even-high"


def test_alias_route_examples_include_raw_stations_from_both_directions(memory_db):
    import_id = add_period_import(memory_db, "route-examples")
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Halsted St & 63rd St")
    assign_station(memory_db, home, "Example St & 1 Ave")
    assign_station(memory_db, home, "Example St & 2 Ave")
    assign_station(memory_db, work, "Halsted St & 69th St")
    assign_station(memory_db, work, "Sample St & 3 Ave")
    assign_station(memory_db, work, "Sample St & 4 Ave")
    assign_station(memory_db, work, "Sample St & 5 Ave")

    when = datetime(2024, 3, 3)
    rides = [
        ("Halsted St & 63rd St", "Halsted St & 69th St", "ex-1"),
        ("Halsted St & 63rd St", "Halsted St & 69th St", "ex-2"),
        ("Example St & 1 Ave", "Halsted St & 69th St", "ex-3"),
        ("Example St & 2 Ave", "Halsted St & 69th St", "ex-4"),
        ("Halsted St & 69th St", "Halsted St & 63rd St", "ex-5"),
        ("Halsted St & 63rd St", "Sample St & 3 Ave", "ex-6"),
        ("Halsted St & 63rd St", "Sample St & 4 Ave", "ex-7"),
        ("Halsted St & 63rd St", "Sample St & 5 Ave", "ex-8"),
    ]
    for start_raw, end_raw, dedup_key in rides:
        add_period_ride(memory_db, import_id, when, start_raw, end_raw, dedup_key)

    rebuild_routes(memory_db)
    home_key = alias_endpoint_key(home)
    work_key = alias_endpoint_key(work)
    route = next(
        item
        for item in get_routes(memory_db)
        if item["endpoint_a_key"] == home_key and item["endpoint_b_key"] == work_key
    )

    assert route["endpoint_a_name"] == "home"
    assert route["endpoint_b_name"] == "work"
    assert route["ride_count"] == 8
    assert route["endpoint_a_example_stations"] == [
        "Halsted St & 63rd St",
        "Example St & 1 Ave",
        "Example St & 2 Ave",
    ]
    assert route["endpoint_b_example_stations"] == [
        "Halsted St & 69th St",
        "Sample St & 3 Ave",
        "Sample St & 4 Ave",
    ]
    assert len(route["endpoint_b_example_stations"]) == MAX_EXAMPLE_STATIONS
    assert "Sample St & 5 Ave" not in route["endpoint_b_example_stations"]

    filtered = get_routes(
        memory_db,
        endpoint_key=home_key,
        endpoint="start",
    )
    filtered_route = next(
        item for item in filtered if item["endpoint_b_key"] == work_key
    )
    assert filtered_route["ride_count"] == 8
    assert filtered_route["start_count"] == 7
    assert filtered_route["end_count"] == 1
    assert filtered_route["endpoint_a_example_stations"] == route[
        "endpoint_a_example_stations"
    ]


def test_unmapped_endpoint_examples_keep_raw_station_names(memory_db):
    setup_partial_aliases(memory_db, "routes.html")
    routes = get_routes(memory_db)
    home_station = next(
        route
        for route in routes
        if route["endpoint_b_name"] == "Halsted St & 69th St"
    )
    assert home_station["endpoint_a_example_stations"] == [
        "Halsted St & 63rd St"
    ]
    assert home_station["endpoint_b_example_stations"] == [
        "Halsted St & 69th St"
    ]

    home_home = next(
        route
        for route in routes
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "home"
    )
    assert home_home["endpoint_a_example_stations"] == [
        "Halsted St & 63rd St"
    ]
    assert home_home["endpoint_b_example_stations"] == [
        "Halsted St & 63rd St"
    ]


def _insert_direct_ride(conn, dedup, date_raw, start_time_raw, start, end):
    """Insert a ride row directly, bypassing ingest/rebuild (fingerprint tests)."""
    import_id = conn.execute("SELECT id FROM imports LIMIT 1").fetchone()["id"]
    conn.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, details_status, dedup_key
        ) VALUES (?, ?, ?, ?, ?, 'complete', ?)
        """,
        (import_id, date_raw, start, start_time_raw, end, dedup),
    )
    conn.commit()


def test_routes_are_current_false_without_signature(memory_db):
    setup_aliases(memory_db, "routes.html")
    # A legacy database has routes but no stored fingerprint.
    memory_db.execute(
        "DELETE FROM app_settings WHERE key = ?", (ROUTES_FINGERPRINT_KEY,)
    )
    memory_db.commit()
    assert routes_are_current(memory_db) is False


def test_rebuild_routes_if_needed_skips_when_unchanged(memory_db):
    setup_aliases(memory_db, "routes.html")
    assert routes_are_current(memory_db) is True
    # Nothing changed since the last rebuild, so the rescan is skipped.
    assert rebuild_routes_if_needed(memory_db) is False
    assert len(get_routes(memory_db)) == 2


def test_rebuild_routes_if_needed_rebuilds_without_signature(memory_db):
    setup_aliases(memory_db, "routes.html")
    memory_db.execute(
        "DELETE FROM app_settings WHERE key = ?", (ROUTES_FINGERPRINT_KEY,)
    )
    memory_db.commit()
    assert rebuild_routes_if_needed(memory_db) is True
    # The rebuild refreshed the signature; the next call skips again.
    assert routes_are_current(memory_db) is True
    assert rebuild_routes_if_needed(memory_db) is False


def test_rebuild_routes_if_needed_detects_new_ride(memory_db):
    setup_aliases(memory_db, "routes.html")
    assert rebuild_routes_if_needed(memory_db) is False
    _insert_direct_ride(
        memory_db,
        "fingerprint-new-ride",
        "March 3, 2024",
        "Started at 5:15 PM",
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
    )
    # The ride changed the inputs, so the rebuild runs and re-signs.
    assert rebuild_routes_if_needed(memory_db) is True
    assert rebuild_routes_if_needed(memory_db) is False


def test_rebuild_routes_if_needed_detects_alias_change(memory_db):
    home, work = setup_aliases(memory_db, "routes.html")
    assert rebuild_routes_if_needed(memory_db) is False
    # Reassign the home station to the work alias without rebuilding.
    memory_db.execute(
        "UPDATE alias_stations SET alias_id = ? WHERE station_raw = ?",
        (work, "Halsted St & 63rd St"),
    )
    memory_db.commit()
    assert rebuild_routes_if_needed(memory_db) is True
    assert rebuild_routes_if_needed(memory_db) is False
