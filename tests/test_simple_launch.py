"""Tests for the simple-app launch flow helpers in app/simple.py.

These cover the single-instance path: when another Divvy History app already
answers on the preferred port, a windowed run must open a window on it
instead of exiting silently (the frozen bundle has no console), while a
headless run points the browser at it.
"""

from pathlib import Path

from app import db
import app.simple as simple


def test_seed_repairs_stale_map_setting(tmp_path):
    class FakeServer:
        def __init__(self, db_path):
            self.db_path = db_path

        def city_db_path(self, city):
            return str(self.db_path)

    db_path = tmp_path / "divvy.db"
    conn = db.connect(db_path)
    db.init_db(conn)
    db.set_setting(conn, "map_enabled", "0")
    conn.commit()
    conn.close()

    server = FakeServer(db_path)
    simple._seed(server, {"chicago": Path("chicago_simple.pmtiles")})

    conn = db.connect(db_path)
    try:
        assert db.get_setting(conn, "map_enabled") == "1"
    finally:
        conn.close()


def test_seed_sets_map_setting_for_new_db(tmp_path):
    class FakeServer:
        def __init__(self, db_path):
            self.db_path = db_path

        def city_db_path(self, city):
            return str(self.db_path)

    db_path = tmp_path / "divvy.db"
    server = FakeServer(db_path)
    simple._seed(server, {"chicago": Path("chicago_simple.pmtiles")})

    conn = db.connect(db_path)
    try:
        assert db.get_setting(conn, "map_enabled") == "1"
    finally:
        conn.close()


def test_existing_instance_headless_opens_browser(monkeypatch):
    monkeypatch.setenv("DIVVY_HEADLESS", "1")
    monkeypatch.delenv("DIVVY_NO_BROWSER", raising=False)
    opened = []
    monkeypatch.setattr(simple.webbrowser, "open", lambda url: opened.append(url))
    simple._handle_existing_instance(8765)
    assert opened == ["http://127.0.0.1:8765"]


def test_existing_instance_headless_respects_no_browser(monkeypatch):
    monkeypatch.setenv("DIVVY_HEADLESS", "1")
    monkeypatch.setenv("DIVVY_NO_BROWSER", "1")
    opened = []
    monkeypatch.setattr(simple.webbrowser, "open", lambda url: opened.append(url))
    simple._handle_existing_instance(8765)
    assert opened == []


def test_existing_instance_windowed_opens_window(monkeypatch):
    monkeypatch.delenv("DIVVY_HEADLESS", raising=False)
    urls = []
    monkeypatch.setattr(simple, "_run_windowed", lambda url: urls.append(url))
    simple._handle_existing_instance(8765)
    assert urls == ["http://127.0.0.1:8765"]


def test_existing_instance_window_failure_falls_back_to_browser(monkeypatch):
    monkeypatch.delenv("DIVVY_HEADLESS", raising=False)
    monkeypatch.delenv("DIVVY_NO_BROWSER", raising=False)

    def fail(url):
        raise RuntimeError("no GUI available")

    monkeypatch.setattr(simple, "_run_windowed", fail)
    opened = []
    monkeypatch.setattr(simple.webbrowser, "open", lambda url: opened.append(url))
    simple._handle_existing_instance(8765)
    assert opened == ["http://127.0.0.1:8765"]
