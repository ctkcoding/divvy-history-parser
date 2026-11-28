from datetime import datetime, timedelta

from app.aliases import assign_station, create_alias
from app.periods import (
    detect_route_windows,
    global_frequency_windows,
    log_likelihood_ratio,
    poisson_tail,
)
from app.routes import (
    alias_endpoint_key,
    canonical_endpoint_pair,
    rebuild_routes,
    station_endpoint_key,
)

ARCHIVE_START = datetime(2021, 8, 1)
ARCHIVE_END = datetime(2026, 11, 24)
SUMMER_START = datetime(2025, 6, 1)
SUMMER_END = datetime(2025, 8, 31)


def add_import(conn, filename):
    conn.execute(
        "INSERT INTO imports (filename, html_hash) VALUES (?, ?)",
        (filename, filename + "-hash"),
    )
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def add_ride(conn, import_id, when, start_station_raw, end_station_raw, dedup_key):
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
            start_station_raw,
            end_station_raw,
            dedup_key,
        ),
    )


def setup_aliases(conn, assign_work=True):
    home = create_alias(conn, "home")
    assign_station(conn, home, "Example Ave & Sample St")
    if assign_work:
        work = create_alias(conn, "work")
        assign_station(conn, work, "Test Rd & Demo Blvd")
        return home, work
    return home, None


def evenly_spaced(start, end, count):
    span_days = (end - start).days
    return [
        start + timedelta(days=int(index * span_days / (count - 1)))
        for index in range(count)
    ]


def seasonal_dates(seasonal_count=120, outside_count=80):
    summer = evenly_spaced(SUMMER_START, SUMMER_END, seasonal_count)
    outside = evenly_spaced(ARCHIVE_START, ARCHIVE_END, outside_count)
    return summer + outside


def test_poisson_tail_handles_large_rate():
    assert poisson_tail(0, 0) == 1.0
    assert poisson_tail(5, 0) == 0.0
    assert poisson_tail(6568, 1408) < 1e-10
    assert poisson_tail(10, 2) < 0.1


def test_log_likelihood_ratio():
    assert log_likelihood_ratio(10, 2) > 0
    assert log_likelihood_ratio(2, 10) == 0


def test_uniform_route_has_no_significant_windows(memory_db):
    import_id = add_import(memory_db, "period-uniform")
    home, work = setup_aliases(memory_db)
    for index, when in enumerate(evenly_spaced(ARCHIVE_START, ARCHIVE_END, 200)):
        add_ride(
            memory_db,
            import_id,
            when,
            "Example Ave & Sample St",
            "Test Rd & Demo Blvd",
            f"uniform-{index}",
        )

    rebuild_routes(memory_db)
    pair = canonical_endpoint_pair(alias_endpoint_key(home), alias_endpoint_key(work))
    route = next(
        result for result in detect_route_windows(memory_db) if result["endpoint_a_key"] == pair[0] and result["endpoint_b_key"] == pair[1]
    )
    assert route["eligible"] is True
    assert route["windows"] == []


def test_seasonal_route_detects_window(memory_db):
    import_id = add_import(memory_db, "period-seasonal")
    home, work = setup_aliases(memory_db)
    for index, when in enumerate(seasonal_dates()):
        add_ride(
            memory_db,
            import_id,
            when,
            "Example Ave & Sample St",
            "Test Rd & Demo Blvd",
            f"seasonal-{index}",
        )

    rebuild_routes(memory_db)
    pair = canonical_endpoint_pair(alias_endpoint_key(home), alias_endpoint_key(work))
    route = next(
        result for result in detect_route_windows(memory_db) if result["endpoint_a_key"] == pair[0] and result["endpoint_b_key"] == pair[1]
    )
    assert route["eligible"] is True
    assert route["windows"]
    assert any(
        window["start_label"].endswith("2025")
        and window["end_label"].endswith("2025")
        for window in route["windows"]
    )


def test_sparse_route_is_skipped(memory_db):
    import_id = add_import(memory_db, "period-sparse")
    home, work = setup_aliases(memory_db)
    for index in range(4):
        add_ride(
            memory_db,
            import_id,
            SUMMER_START + timedelta(days=index * 7),
            "Example Ave & Sample St",
            "Test Rd & Demo Blvd",
            f"sparse-{index}",
        )

    rebuild_routes(memory_db)
    pair = canonical_endpoint_pair(alias_endpoint_key(home), alias_endpoint_key(work))
    route = next(
        result for result in detect_route_windows(memory_db) if result["endpoint_a_key"] == pair[0] and result["endpoint_b_key"] == pair[1]
    )
    assert route["eligible"] is False
    assert route["windows"] == []


def test_global_windows_detect_seasonal_cluster(memory_db):
    import_id = add_import(memory_db, "period-global")
    setup_aliases(memory_db)
    for index, when in enumerate(seasonal_dates()):
        add_ride(
            memory_db,
            import_id,
            when,
            "Example Ave & Sample St",
            "Test Rd & Demo Blvd",
            f"global-{index}",
        )

    rebuild_routes(memory_db)
    windows = global_frequency_windows(memory_db)
    assert windows
    assert any(window["start_label"].endswith("2025") for window in windows)


def test_station_endpoint_route_windows(memory_db):
    import_id = add_import(memory_db, "period-station")
    home, _ = setup_aliases(memory_db, assign_work=False)
    for index, when in enumerate(seasonal_dates(seasonal_count=20, outside_count=4)):
        add_ride(
            memory_db,
            import_id,
            when,
            "Example Ave & Sample St",
            "Test Rd & Demo Blvd",
            f"station-{index}",
        )

    rebuild_routes(memory_db)
    pair = canonical_endpoint_pair(
        alias_endpoint_key(home),
        station_endpoint_key("Test Rd & Demo Blvd"),
    )
    route = next(
        result for result in detect_route_windows(memory_db) if result["endpoint_a_key"] == pair[0] and result["endpoint_b_key"] == pair[1]
    )
    assert route["eligible"] is True
    assert route["endpoint_a_kind"] == "alias"
    assert route["endpoint_b_kind"] == "station"
    assert route["windows"]
