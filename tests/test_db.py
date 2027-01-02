import json
import sqlite3

from app import db
from app.db import connect, init_db


def test_station_locations_and_settings_schema(memory_db):
    tables = {
        row["name"]
        for row in memory_db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert "station_locations" in tables
    assert "app_settings" in tables

    memory_db.execute(
        """
        INSERT INTO station_locations (
            station_raw, latitude, longitude, source, confidence
        ) VALUES ('Example Ave & Sample St', 41.9, -87.6, 'system_snapshot', 'exact')
        """
    )
    memory_db.commit()
    row = memory_db.execute(
        "SELECT * FROM station_locations WHERE station_raw = 'Example Ave & Sample St'"
    ).fetchone()
    assert row["source"] == "system_snapshot"
    assert row["confidence"] == "exact"

    try:
        memory_db.execute(
            """
            INSERT INTO station_locations (station_raw, source)
            VALUES ('bad', 'remote_api')
            """
        )
        memory_db.commit()
    except Exception as exc:
        assert "CHECK constraint failed" in str(exc)
    else:
        raise AssertionError("expected source CHECK constraint failure")


def test_init_db_migrates_legacy_snapshot_source(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE station_locations (
            station_raw TEXT PRIMARY KEY,
            latitude REAL,
            longitude REAL,
            source TEXT NOT NULL
                CHECK (source IN ('divvy_snapshot', 'photon', 'manual', 'unlocated')),
            confidence TEXT,
            geocode_error TEXT,
            geocoded_at TEXT,
            manual_queue INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        INSERT INTO station_locations (
            station_raw, latitude, longitude, source, confidence, manual_queue
        ) VALUES
            ('Legacy Snapshot St', 41.9, -87.6, 'divvy_snapshot', 'exact', 0),
            ('Queued Snapshot St', 41.8, -87.7, 'divvy_snapshot', 'exact', 1),
            ('Photon St', 41.7, -87.8, 'photon', 'geocoded', 0)
        """
    )
    conn.commit()
    conn.close()

    conn = connect(db_path)
    try:
        init_db(conn)
        rows = {
            row["station_raw"]: dict(row)
            for row in conn.execute("SELECT * FROM station_locations").fetchall()
        }
        assert rows["Legacy Snapshot St"]["source"] == "system_snapshot"
        assert rows["Legacy Snapshot St"]["manual_queue"] == 0
        assert rows["Queued Snapshot St"]["source"] == "system_snapshot"
        assert rows["Queued Snapshot St"]["manual_queue"] == 1
        assert rows["Photon St"]["source"] == "photon"

        table_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'station_locations'"
        ).fetchone()["sql"]
        assert "'divvy_snapshot'" not in table_sql
        assert "'system_snapshot'" in table_sql

        conn.execute(
            "INSERT INTO station_locations (station_raw, source) VALUES ('New St', 'system_snapshot')"
        )
        conn.commit()
        try:
            conn.execute(
                "INSERT INTO station_locations (station_raw, source) VALUES ('Old St', 'divvy_snapshot')"
            )
        except sqlite3.IntegrityError as exc:
            assert "CHECK constraint failed" in str(exc)
        else:
            raise AssertionError("expected legacy source CHECK constraint failure")

        # Idempotent second initialization leaves the migrated table intact.
        init_db(conn)
        assert (
            conn.execute(
                "SELECT source FROM station_locations WHERE station_raw = 'Legacy Snapshot St'"
            ).fetchone()["source"]
            == "system_snapshot"
        )
    finally:
        conn.close()


def test_app_settings_get_and_set(memory_db):
    assert db.get_setting(memory_db, "map_enabled", "0") == "0"
    db.set_setting(memory_db, "map_enabled", "1")
    assert db.get_setting(memory_db, "map_enabled", "0") == "1"

    db.set_setting(memory_db, "map_enabled", "0")
    assert db.get_setting(memory_db, "map_enabled", "1") == "0"

    init_db(memory_db)
    assert db.get_setting(memory_db, "map_enabled", "0") == "0"


def test_rides_table_joins_aliases_and_filters_import(memory_db):
    import_a = memory_db.execute(
        "INSERT INTO imports (filename, html_hash, complete_count) VALUES ('a.html', 'hash-a', 1)"
    ).lastrowid
    import_b = memory_db.execute(
        "INSERT INTO imports (filename, html_hash, complete_count) VALUES ('b.html', 'hash-b', 1)"
    ).lastrowid

    home_id = memory_db.execute(
        "INSERT INTO station_aliases (name) VALUES ('home')"
    ).lastrowid
    work_id = memory_db.execute(
        "INSERT INTO station_aliases (name) VALUES ('work')"
    ).lastrowid
    memory_db.execute(
        "INSERT INTO alias_stations (alias_id, station_raw) VALUES (?, ?), (?, ?)",
        (
            home_id,
            "Example Ave & Sample St",
            work_id,
            "Test Rd & Demo Blvd",
        ),
    )

    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, end_time_raw, duration_raw, duration_minutes,
            price_total_raw, price_total, bike_id, bike_type,
            details_status, dedup_key
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'complete', ?)
        """,
        (
            import_a,
            "March 3, 2024",
            "Example Ave & Sample St",
            "Started at 9:15 AM",
            "Test Rd & Demo Blvd",
            "Ended at 9:20 AM",
            "5 min",
            5.0,
            "$0.00",
            0.0,
            "T1005",
            "classic_v2",
            "db-a-1",
        ),
    )
    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, end_time_raw, details_status, dedup_key
        ) VALUES (?, ?, ?, ?, ?, ?, 'complete', ?)
        """,
        (
            import_b,
            "March 2, 2024",
            "Test Rd & Demo Blvd",
            "Started at 8:00 AM",
            "Example Ave & Sample St",
            "Ended at 8:22 AM",
            "db-b-1",
        ),
    )
    memory_db.commit()

    rows = db.rides_table(memory_db)
    assert len(rows) == 2
    assert rows[0]["filename"] == "b.html"
    assert rows[0]["start_alias_name"] == "work"
    assert rows[0]["end_alias_name"] == "home"

    filtered = db.rides_table(memory_db, import_a)
    assert len(filtered) == 1
    assert filtered[0]["filename"] == "a.html"
    assert filtered[0]["start_alias_name"] == "home"
    assert filtered[0]["end_alias_name"] == "work"
    assert filtered[0]["duration_minutes"] == 5.0
    assert filtered[0]["price_total"] == 0.0

    options = db.import_options(memory_db)
    assert [option["filename"] for option in options] == ["b.html", "a.html"]


def test_ride_issues_shows_pending_and_discarded_only(memory_db):
    import_id = memory_db.execute(
        "INSERT INTO imports (filename, html_hash) VALUES ('issues.html', 'hash-issues')"
    ).lastrowid
    preview = json.dumps(
        {
            "date_raw": "July 20, 2024",
            "start_station_raw": None,
            "start_time_raw": "Started at 10:05 AM",
            "duration_raw": "11 min",
            "duration_minutes": 11.0,
            "price_total_raw": "$0.00",
            "price_total": 0.0,
            "bike_id": "T1009",
            "bike_type": "classic_v2",
        },
        sort_keys=True,
    )
    memory_db.execute(
        """
        INSERT INTO import_issues (import_id, raw_html, parsed_preview, error_reason, status)
        VALUES (?, 'raw', ?, 'Something went wrong', 'pending'),
               (?, 'raw', ?, 'Duplicate ride already exists', 'discarded'),
               (?, 'raw', ?, 'Ride details collapsed', 'cleaned')
        """,
        (import_id, preview, import_id, preview, import_id, preview),
    )
    memory_db.commit()

    rows = db.ride_issues(memory_db)
    assert {row["status"] for row in rows} == {"pending", "discarded"}
    assert rows[0]["filename"] == "issues.html"

    filtered = db.ride_issues(memory_db, import_id)
    assert len(filtered) == 2


def test_init_db_adds_pricing_columns_to_existing_rides_table():
    conn = connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE rides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            import_id INTEGER NOT NULL,
            date_raw TEXT NOT NULL,
            start_station_raw TEXT,
            start_time_raw TEXT,
            end_station_raw TEXT,
            end_time_raw TEXT,
            duration_raw TEXT,
            duration_minutes REAL,
            price_summary_raw TEXT,
            price_total_raw TEXT,
            price_total REAL,
            bike_id TEXT,
            bike_type TEXT,
            details_status TEXT NOT NULL,
            cleaned INTEGER NOT NULL DEFAULT 0,
            dedup_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.commit()

    init_db(conn)

    columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(rides)").fetchall()
    }
    assert "price_items" in columns
    assert "has_parking_fee" in columns
    assert "free_ebike_program" in columns
    conn.close()


def test_init_db_migrates_legacy_routes_and_preserves_decisions():
    conn = connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE station_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE routes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alias_a_id INTEGER NOT NULL REFERENCES station_aliases(id) ON DELETE CASCADE,
            alias_b_id INTEGER NOT NULL REFERENCES station_aliases(id) ON DELETE CASCADE,
            ride_count INTEGER NOT NULL DEFAULT 0,
            first_seen TEXT,
            last_seen TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (alias_a_id, alias_b_id),
            CHECK (alias_a_id <= alias_b_id)
        );

        CREATE TABLE route_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            route_id INTEGER NOT NULL UNIQUE REFERENCES routes(id) ON DELETE CASCADE,
            struck INTEGER NOT NULL DEFAULT 0,
            reason TEXT,
            decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.execute(
        "INSERT INTO station_aliases (id, name) VALUES (1, 'home'), (2, 'work')"
    )
    conn.execute(
        """
        INSERT INTO routes (id, alias_a_id, alias_b_id, ride_count, first_seen, last_seen)
        VALUES (7, 1, 2, 5, '2024-01-05 08:00', '2024-02-05 17:15')
        """
    )
    conn.execute(
        """
        INSERT INTO route_decisions (id, route_id, struck, reason)
        VALUES (3, 7, 1, 'no longer needed')
        """
    )
    conn.commit()

    init_db(conn)

    columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(routes)").fetchall()
    }
    assert "endpoint_a_key" in columns
    assert "alias_a_id" not in columns

    route = conn.execute("SELECT * FROM routes WHERE id = 7").fetchone()
    assert route["endpoint_a_key"] == "alias:1"
    assert route["endpoint_a_kind"] == "alias"
    assert route["endpoint_a_alias_id"] == 1
    assert route["endpoint_b_key"] == "alias:2"
    assert route["endpoint_b_kind"] == "alias"
    assert route["endpoint_b_alias_id"] == 2
    assert route["ride_count"] == 5

    decision = conn.execute("SELECT * FROM route_decisions WHERE route_id = 7").fetchone()
    assert decision["id"] == 3
    assert decision["struck"] == 1
    assert decision["reason"] == "no longer needed"

    init_db(conn)
    assert conn.execute("SELECT COUNT(*) FROM routes").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM route_decisions").fetchone()[0] == 1
    conn.close()


def test_imports_city_column_defaults_to_chicago(memory_db):
    columns = {
        row["name"] for row in memory_db.execute("PRAGMA table_info(imports)").fetchall()
    }
    assert "city" in columns

    import_id = memory_db.execute(
        "INSERT INTO imports (filename, html_hash) VALUES ('a.html', 'hash-a')"
    ).lastrowid
    row = memory_db.execute(
        "SELECT city FROM imports WHERE id = ?", (import_id,)
    ).fetchone()
    assert row["city"] == "chicago"


def test_init_db_migrates_legacy_imports_table_adding_city():
    conn = connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE imports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            html_hash TEXT NOT NULL UNIQUE,
            markup_signature TEXT,
            complete_count INTEGER NOT NULL DEFAULT 0,
            error_count INTEGER NOT NULL DEFAULT 0,
            collapsed_count INTEGER NOT NULL DEFAULT 0,
            duplicate_count INTEGER NOT NULL DEFAULT 0,
            imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    conn.execute(
        "INSERT INTO imports (filename, html_hash) VALUES ('legacy.html', 'hash-legacy')"
    )
    conn.commit()

    # Pre-migration: no city column.
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(imports)").fetchall()}
    assert "city" not in columns

    init_db(conn)

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(imports)").fetchall()}
    assert "city" in columns
    row = conn.execute("SELECT city FROM imports WHERE filename = 'legacy.html'").fetchone()
    assert row["city"] == "chicago"
    conn.close()


def test_import_options_includes_city(memory_db):
    import_id = memory_db.execute(
        "INSERT INTO imports (filename, html_hash, city) VALUES ('nyc.html', 'hash-nyc', 'nyc')"
    ).lastrowid
    memory_db.commit()
    options = db.import_options(memory_db)
    assert len(options) == 1
    assert options[0]["city"] == "nyc"
    assert options[0]["filename"] == "nyc.html"
