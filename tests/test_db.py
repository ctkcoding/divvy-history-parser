from app.db import connect, init_db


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
        VALUES (7, 1, 2, 5, '2024-03-16 08:00', '2024-05-13 16:31')
        """
    )
    conn.execute(
        """
        INSERT INTO route_decisions (id, route_id, struck, reason)
        VALUES (3, 7, 1, 'no longer commuting')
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
    assert decision["reason"] == "no longer commuting"

    init_db(conn)
    assert conn.execute("SELECT COUNT(*) FROM routes").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM route_decisions").fetchone()[0] == 1
    conn.close()
