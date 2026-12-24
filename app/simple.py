"""Entry point for the packaged simple Divvy History app.

Runs the same Flask wizard as the containerized app but with the public
Photon geocoder, a user-writable data folder, and no Java/Photon backend.
Designed to run frozen under PyInstaller (double-clickable bundle) or
directly from the repository for development.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

APP_MARKER = "divvy-history"
DEFAULT_PORT = 8765

# Running from source: make the repository root importable (frozen bundles
# already carry their resource root on sys.path, and this is a no-op then).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _resource_root() -> Path:
    """Bundle resource root (PyInstaller ``_MEIPASS``) or the repository root."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _data_dir() -> Path:
    """``~/DivvyHistory`` (or ``%USERPROFILE%\\DivvyHistory``); env-overridable."""
    override = os.environ.get("DIVVY_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    elif os.name == "nt":
        path = Path(os.environ.get("USERPROFILE") or str(Path.home())) / "DivvyHistory"
    else:
        path = Path.home() / "DivvyHistory"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _bundle_tiles(resource_root: Path) -> Path | None:
    """Bundled shrunk PMTiles archive when one ships (v1.1); else None."""
    override = os.environ.get("PMTILES_PATH")
    if override:
        path = Path(override).expanduser()
        return path if path.exists() else None
    for candidate in (
        resource_root / "app" / "data" / "simple" / "chicago_simple.pmtiles",
        resource_root / "app" / "data" / "simple" / "chicago.pmtiles",
    ):
        if candidate.exists():
            return candidate
    return None


def _configure() -> Path | None:
    """Set environment before ``app.server`` is imported. Returns tile path."""
    os.environ["DIVVY_SIMPLE_MODE"] = "1"
    data = _data_dir()
    os.environ.setdefault("DIVVY_DB_PATH", str(data / "divvy.db"))
    tiles = _bundle_tiles(_resource_root())
    if tiles is not None:
        os.environ.setdefault("PMTILES_PATH", str(tiles))
    return tiles


def _probe_existing(port: int) -> bool:
    """True when a Divvy History app already answers on this port."""
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/version", timeout=1.5
        ) as response:
            data = json.loads(response.read().decode("utf-8"))
        return data.get("app") == APP_MARKER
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


def _browser_enabled() -> bool:
    """False when the smoke test / CI disables browser launching."""
    return os.environ.get("DIVVY_NO_BROWSER") != "1"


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


def _seed(server, tiles: Path | None) -> None:
    """Seed ``map_enabled=1`` on first init when tiles ship (v1.1)."""
    if tiles is None:
        return
    from app import db

    conn = server.db_conn()
    try:
        if db.get_setting(conn, "map_enabled") is None:
            db.set_setting(conn, "map_enabled", "1")
            conn.commit()
    finally:
        conn.close()


def _announce(url: str, server) -> None:
    """Banner in dev console runs; frozen windowed bundles have no console."""
    if sys.stdout is None:
        return
    print("=" * 62)
    print("  Divvy History is running.")
    print(f"  Open in a browser:  {url}")
    print(f"  Your data folder:   {Path(server.DB_PATH).parent}")
    print("  Use the Quit button at the bottom of any page to stop.")
    print("=" * 62)


def main() -> None:
    tiles = _configure()

    import app.server as server  # env must be set before this import
    from app.geocoder import RemoteGeocoder

    server.set_geocoder(RemoteGeocoder())
    _seed(server, tiles)

    preferred = int(os.environ.get("DIVVY_PORT", str(DEFAULT_PORT)))
    if _probe_existing(preferred):
        url = f"http://127.0.0.1:{preferred}"
        if sys.stdout is not None:
            print(f"Divvy History is already running at {url} — opening your browser.")
        if _browser_enabled():
            webbrowser.open(url)
        return

    port = _pick_port(preferred)
    url = f"http://127.0.0.1:{port}"
    threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()
    _announce(url, server)
    try:
        server.app.run(
            host="127.0.0.1",
            port=port,
            debug=False,
            threaded=True,
            use_reloader=False,
        )
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
