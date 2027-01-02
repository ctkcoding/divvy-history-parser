"""Entry point for the packaged simple Bikeshare History app.

Runs the same Flask wizard as the containerized app with a user-writable
data folder and no Java/Photon backend: downloaded open-geocode packs serve
cities offline, falling back to the public Photon geocoder when a city's
pack is not present.
The app opens in its own native window (system webview via pywebview:
WKWebView on macOS, WebView2 on Windows); ``BIKESHARE_HEADLESS=1`` (or the
legacy ``DIVVY_HEADLESS=1``) falls back to serving loopback-only HTTP and
opening the default browser, which is what the CI smoke test uses. Designed
to run frozen under PyInstaller (double-clickable bundle) or directly from
the repository for development.
"""

from __future__ import annotations

import atexit
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

# Running from source: make the repository root importable (frozen bundles
# already carry their resource root on sys.path, and this is a no-op then).
# This must precede the `app` imports below so `python app/simple.py` works.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app import branding, cities

APP_MARKER = branding.APP_MARKER
DEFAULT_PORT = 8765
WINDOW_TITLE = branding.APP_NAME
WINDOW_SIZE = (1180, 820)
WINDOW_MIN_SIZE = (900, 600)


def _resource_root() -> Path:
    """Bundle resource root (PyInstaller ``_MEIPASS``) or the repository root."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _data_dir() -> Path:
    """``~/BikeshareHistory`` (or ``%USERPROFILE%\\BikeshareHistory``); env-overridable.

    If the legacy ``~/DivvyHistory`` folder exists and the new folder does not,
    rename it atomically so existing databases and packs carry over. If the
    rename fails, keep using the legacy folder rather than losing access.
    """
    override = branding.env_value("DATA_DIR")
    if override:
        path = Path(override).expanduser()
    else:
        home = (
            Path(os.environ.get("USERPROFILE") or str(Path.home()))
            if os.name == "nt"
            else Path.home()
        )
        path = home / branding.DATA_DIR_NAME
        legacy = home / branding.LEGACY_DATA_DIR_NAME
        if not path.exists() and legacy.exists():
            try:
                legacy.rename(path)
            except OSError:
                path = legacy
    path.mkdir(parents=True, exist_ok=True)
    return path


def _bundle_tiles(resource_root: Path) -> dict[str, Path]:
    """Map city -> bundled PMTiles archive when one ships; skip missing cities.

    Per-city resolution mirrors ``app/server.py``: Chicago uses the configured
    bundle, other cities use their own ``<city>_simple.pmtiles`` (falling back to
    ``<city>.pmtiles``) beside it. The ``PMTILES_PATH`` env override, when set,
    forces that one archive for every city (documented limitation: a single
    archive cannot hold three cities' tiles).
    """
    override = os.environ.get("PMTILES_PATH")
    if override:
        path = Path(override).expanduser()
        if not path.exists():
            return {}
        return {c.key: path for c in cities.city_list()}

    simple_dir = resource_root / "app" / "data" / "simple"
    data_dir = resource_root / "app" / "data"
    result: dict[str, Path] = {}
    for config in cities.city_list():
        for candidate in (
            simple_dir / config.simple_tiles,
            data_dir / config.simple_tiles,
            simple_dir / config.full_tiles,
            data_dir / config.full_tiles,
        ):
            if candidate.exists():
                result[config.key] = candidate
                break
    return result


def _configure() -> dict[str, Path]:
    """Set environment before ``app.server`` is imported. Returns city->tiles."""
    os.environ["BIKESHARE_SIMPLE_MODE"] = "1"
    data = _data_dir()
    os.environ.setdefault(
        "BIKESHARE_DB_PATH", branding.env_value("DB_PATH") or str(data / "divvy.db")
    )
    os.environ.setdefault(
        "BIKESHARE_GEOCODE_DIR",
        branding.env_value("GEOCODE_DIR") or str(data / "geocode"),
    )
    tiles = _bundle_tiles(_resource_root())
    if tiles:
        # Chicago's archive drives PMTILES_PATH; the server derives the other
        # cities' archives from the same directory (see app.server.city_pmtiles_path).
        chicago_tiles = tiles.get("chicago") or next(iter(tiles.values()))
        os.environ.setdefault("PMTILES_PATH", str(chicago_tiles))
    return tiles


def _seed(server, tiles: dict[str, Path]) -> None:
    """Enable the map for every city that ships bundled tiles.

    Simple mode has no map-backend toggle, so a missing or stale
    ``map_enabled=0`` setting must never hide a bundled map. Repair it on
    startup whenever the city's archive is present.
    """
    from app import db

    for city_key, _path in tiles.items():
        db_path = server.city_db_path(city_key)
        conn = db.connect(db_path)
        db.init_db(conn)
        try:
            if db.get_setting(conn, "map_enabled") != "1":
                db.set_setting(conn, "map_enabled", "1")
                conn.commit()
        finally:
            conn.close()


def _probe_existing(port: int) -> bool:
    """True when a Bikeshare History app already answers on this port."""
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/version", timeout=1.5
        ) as response:
            data = json.loads(response.read().decode("utf-8"))
        return branding.is_app_marker(data.get("app"))
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return False


def _pick_port(preferred: int) -> int:
    """Bind-test the preferred port, then any free ephemeral port."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return sock.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("No free port found on 127.0.0.1.")


def _headless() -> bool:
    """True when the native window is disabled (CI smoke test / debugging)."""
    return branding.env_flag("HEADLESS")


def _browser_enabled() -> bool:
    """False when the smoke test / CI disables browser launching."""
    return branding.env_value("NO_BROWSER") != "1"


def _wait_for_server(url: str, timeout: float = 30.0) -> bool:
    """Poll ``/version`` until the local server answers."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/version", timeout=0.5) as response:
                data = json.loads(response.read().decode("utf-8"))
            if branding.is_app_marker(data.get("app")):
                return True
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            time.sleep(0.25)
    return False


def _open_browser_when_ready(url: str, timeout: float = 15.0) -> None:
    """Poll the port, then open the browser (no 'can't connect' race)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/version", timeout=0.5):
                break
        except (urllib.error.URLError, OSError, TimeoutError):
            time.sleep(0.25)
    if _browser_enabled():
        webbrowser.open(url)


def _run_server(server, port: int) -> None:
    """Run the Flask app (blocking; meant for a worker thread)."""
    server.app.run(
        host="127.0.0.1",
        port=port,
        debug=False,
        threaded=True,
        use_reloader=False,
    )


def _announce(url: str, server) -> None:
    """Banner in console runs; frozen windowed bundles have no console."""
    if sys.stdout is None:
        return
    print("=" * 62)
    print(f"  {branding.APP_NAME} is running.")
    print(f"  Open in a browser:  {url}")
    print(f"  Your data folder:   {Path(server.DB_PATH).parent}")
    print("  Use the Quit button at the bottom of any page to stop.")
    print("=" * 62)


def _run_browser_mode(server, port: int, url: str) -> None:
    """Serve on the main thread and open the browser (headless/CI mode)."""
    threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()
    _announce(url, server)
    try:
        _run_server(server, port)
    except KeyboardInterrupt:
        pass


def _run_windowed(url: str) -> None:
    """Open the native window; returns when the window is closed."""
    import webview

    webview.create_window(
        WINDOW_TITLE,
        url,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=WINDOW_MIN_SIZE,
    )
    webview.start()


def _handle_existing_instance(preferred: int) -> None:
    """Deal with an app that already answers on the preferred port.

    Headless runs point the browser at the running instance. Windowed runs
    open a window on it instead of exiting silently: the user double-clicked
    the app and expects to see something, and this also recovers the case
    where an earlier browser-mode instance is still running without a UI
    (its stdout banner is invisible in a frozen windowed bundle). No server
    is started here, so returning after the window closes exits cleanly.
    """
    url = f"http://127.0.0.1:{preferred}"
    if _headless():
        if sys.stdout is not None:
            print(f"{branding.APP_NAME} is already running at {url}.")
        if _browser_enabled():
            webbrowser.open(url)
        return
    try:
        _run_windowed(url)
    except Exception:  # noqa: BLE001 - degrade to browser mode
        if _browser_enabled():
            webbrowser.open(url)


def _null_streams() -> None:
    """Windowed frozen bundles have no stdout/stderr; give them devnull."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))


def main() -> None:
    _null_streams()
    tiles = _configure()

    import app.server as server  # env must be set before this import
    from app.geocoder import RemoteGeocoder
    from app.open_geocode import OpenGeocodeGeocoder

    # Downloaded open-geocode packs serve cities offline; any city without a
    # pack (or a build without the bundled og binary) falls back to public Photon.
    geocoder = OpenGeocodeGeocoder(fallback=RemoteGeocoder())
    server.set_geocoder(geocoder)
    atexit.register(geocoder.cleanup)
    _seed(server, tiles)

    preferred = int(branding.env_value("PORT", str(DEFAULT_PORT)) or str(DEFAULT_PORT))
    if _probe_existing(preferred):
        # Another instance owns the port; show it rather than exiting
        # silently (a frozen windowed app has no console to print to).
        _handle_existing_instance(preferred)
        return

    port = _pick_port(preferred)
    url = f"http://127.0.0.1:{port}"

    if _headless():
        _run_browser_mode(server, port, url)
        return

    # Windowed mode: serve on a daemon thread, wait until it answers, then
    # open the native window on the main thread (required by the GUI libs).
    threading.Thread(target=_run_server, args=(server, port), daemon=True).start()
    if not _wait_for_server(url):
        if sys.stderr is not None:
            print(f"{branding.APP_NAME} failed to start its local server.", file=sys.stderr)
        raise SystemExit(1)

    try:
        _run_windowed(url)
    except Exception as exc:  # noqa: BLE001 - degrade to browser mode
        if sys.stderr is not None:
            print(
                f"Native window unavailable ({exc}); falling back to your browser.",
                file=sys.stderr,
            )
        threading.Thread(
            target=_open_browser_when_ready, args=(url,), daemon=True
        ).start()
        # The server thread is already running; just keep the process alive.
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return

    # Window closed: stop og serve subprocesses, then stop hard (the Flask
    # server runs on a daemon thread, so atexit handlers would not run).
    try:
        server.get_geocoder().cleanup()
    except Exception:  # noqa: BLE001 - always exit after the window closes
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
