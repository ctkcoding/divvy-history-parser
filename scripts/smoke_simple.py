"""Artifact smoke test for the simple Bikeshare History app.

Launches a built binary (macOS: ``.app/Contents/MacOS/BikeshareHistory``,
Windows: ``.exe``) — or ``app/simple.py`` directly with ``--exe`` omitted —
and verifies the packaged artifact end to end: version endpoint, wizard
pages, the offline-geocoder pack card, a committed fixture upload, the
KML/GeoJSON exports, that Patterns/Review are absent in simple mode, and
(for ``--exe`` builds) that the pinned open-geocode ``og`` binary is bundled.
Cross-platform, stdlib only.

Used by the per-OS build scripts and the GitHub Actions pipeline.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8971
DEFAULT_TIMEOUT = 60.0
# Committed shrunk PMTiles bundle (zoom 11-13) that simple.spec ships.
SIMPLE_TILES = REPO_ROOT / "app" / "data" / "simple" / "chicago_simple.pmtiles"
PMV3_HEADER_SIZE = 127


def _get(url: str, timeout: float = 10.0) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.status, response.read()


def _get_range(url: str, first: int, last: int, timeout: float = 15.0) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"Range": f"bytes={first}-{last}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def _wait_for_version(base: str, expected_version: str | None, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _, payload = _get(f"{base}/version", timeout=2)
            data = json.loads(payload.decode("utf-8"))
            if data.get("app") == "bikeshare-history" and data.get("mode") == "simple":
                if expected_version is None or data.get("version") == expected_version:
                    return data
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Version endpoint never matched {expected_version!r} at {base}")


def _post(url: str, body: bytes, content_type: str, timeout: float = 10.0) -> tuple[int, bytes]:
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": content_type}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def _post_multipart(url: str, field: str, filename: str, data: bytes) -> tuple[int, bytes]:
    boundary = f"----bikeshare-smoke-{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        "Content-Type: text/html\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return _post(url, body, f"multipart/form-data; boundary={boundary}")


def _expect_status(url: str, expected: int) -> None:
    try:
        status, _ = _get(url)
    except urllib.error.HTTPError as exc:
        if exc.code == expected:
            return
        raise RuntimeError(f"{url} returned {exc.code}, expected {expected}") from exc
    if status != expected:
        raise RuntimeError(f"{url} returned {status}, expected {expected}")


def _find_bundled_og(exe: str) -> Path | None:
    """Locate the bundled og binary beside a PyInstaller artifact."""
    exe_path = Path(exe).resolve()
    for base in (exe_path.parent, exe_path.parent.parent):
        if not base.is_dir():
            continue
        for name in ("og", "og.exe"):
            for candidate in base.rglob(name):
                if candidate.is_file():
                    return candidate
    return None


def _check_bundled_og(exe: str) -> None:
    og_path = _find_bundled_og(exe)
    if og_path is None:
        raise RuntimeError("bundled open-geocode `og` binary is missing from the artifact")
    result = subprocess.run(
        [str(og_path), "--version"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if "1.1.1" not in (result.stdout or ""):
        raise RuntimeError(
            f"bundled og binary reported unexpected version: {result.stdout!r}"
        )
    print(f"[smoke] bundled og binary reports 1.1.1 ({og_path.name})")


def _wait_for_exit(base: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _get(base, timeout=1)
        except (urllib.error.URLError, OSError, TimeoutError):
            return
        time.sleep(0.5)
    raise RuntimeError("App did not stop after /quit")


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test a built simple app.")
    parser.add_argument(
        "--exe",
        help="Built binary to launch (omit to run app/simple.py with this Python)",
    )
    parser.add_argument("--version", default=None, help="Expected version from /version")
    parser.add_argument(
        "--fixture", default=str(REPO_ROOT / "tests" / "fixtures" / "complete.html")
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--data-dir", default=str(REPO_ROOT / "build" / "tmp" / "ci-smoke")
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="Do not auto-open a browser"
    )
    parser.add_argument(
        "--no-tiles",
        action="store_true",
        help="Skip bundled tile archive checks (map-less BIKESHARE_WITH_MAP=0 builds)",
    )
    args = parser.parse_args()

    base = f"http://127.0.0.1:{args.port}"
    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "divvy.db"
    if db_path.exists():
        db_path.unlink()

    # Fail fast when a Bikeshare History app already holds the port.
    try:
        _, payload = _get(f"{base}/version", timeout=1)
        if json.loads(payload.decode("utf-8")).get("app") in ("bikeshare-history", "divvy-history"):
            raise RuntimeError(f"Port {args.port} is already used by a Bikeshare History app.")
    except urllib.error.URLError:
        pass
    except ValueError:
        pass

    command = (
        [args.exe]
        if args.exe
        else [sys.executable, str(REPO_ROOT / "app" / "simple.py")]
    )
    env = os.environ.copy()
    # Never inherit a developer's PMTILES_PATH; exercise the bundled artifact.
    env.pop("PMTILES_PATH", None)
    env["BIKESHARE_DATA_DIR"] = str(data_dir)
    env["BIKESHARE_DB_PATH"] = str(db_path)
    env["BIKESHARE_PORT"] = str(args.port)
    env["BIKESHARE_SIMPLE_MODE"] = "1"
    # CI/headless: serve loopback HTTP only; no native window, no browser.
    env["BIKESHARE_HEADLESS"] = "1"
    if args.no_browser:
        env["BIKESHARE_NO_BROWSER"] = "1"

    if args.exe:
        _check_bundled_og(args.exe)

    process = subprocess.Popen(
        command,
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_version(base, args.version, DEFAULT_TIMEOUT)
        print(f"[smoke] app up at {base}")

        status, body = _get(base)
        assert status == 200, f"GET / returned {status}"
        assert b"Bikeshare History" in body, "Upload page missing app title"
        status, fix_page = _get(f"{base}/fix")
        assert status == 200, f"GET fix view returned {status}"
        assert b'id="stations"' in fix_page, "Fix data station queue missing"
        assert b'id="offline-pack-card"' in fix_page, "offline location pack card missing"
        assert b"OpenStreetMap contributors" in fix_page, "pack attribution missing"

        status, explore_page = _get(f"{base}/explore")
        assert status == 200, f"GET explore view returned {status}"
        assert b"explore-filter-form" in explore_page, "Explore filter row missing"
        assert b'href="/explore?view=stations"' not in explore_page, "legacy Stations tab returned"

        status, cost_page = _get(f"{base}/cost")
        assert status == 200, f"GET cost view returned {status}"
        assert b"Generate cost prediction" in cost_page, "cost generation action missing"
        assert b"More assumptions" in cost_page, "advanced cost assumptions missing"
        print("[smoke] wizard pages respond")

        fixture_path = Path(args.fixture)
        status, body = _post_multipart(
            f"{base}/upload", "file", fixture_path.name, fixture_path.read_bytes()
        )
        assert status == 200 and b"Imported" in body, "Fixture upload did not import"
        print("[smoke] fixture upload imported")

        status, prediction = _post(
            f"{base}/cost",
            b"action=generate",
            "application/x-www-form-urlencoded",
        )
        assert status == 200, f"POST cost generate returned {status}"
        assert b"Your annual prediction" in prediction, "cost prediction missing after generate"
        assert b"Prediction basis:" in prediction, "cost prediction basis missing"
        assert b"Low data:" in prediction, "low-data alert missing for the short fixture"
        print("[smoke] cost prediction generated")

        # Fixture stations are synthetic names absent from the Divvy
        # snapshot; seed coordinates so the exports have something to place.
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO station_locations "
                "(station_raw, latitude, longitude, source) "
                "VALUES ('Example Ave & Sample St', 41.9, -87.6, 'manual')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO station_locations "
                "(station_raw, latitude, longitude, source) "
                "VALUES ('Test Rd & Demo Blvd', 41.8, -87.7, 'manual')"
            )
            conn.commit()
        finally:
            conn.close()

        status, kml = _get(f"{base}/export.kml")
        assert status == 200 and b"<kml" in kml and b"Placemark" in kml, "KML export missing placemarks"
        status, geojson = _get(f"{base}/export.geojson")
        assert status == 200, "GeoJSON export failed"
        features = json.loads(geojson.decode("utf-8"))["features"]
        assert features, "GeoJSON export has no features"
        print("[smoke] KML/GeoJSON exports look good")

        # The bundled PMTiles archives must be served with range support and be
        # the committed zoom 11-13 artifacts (headers compared byte-for-byte,
        # plus per-city header zoom assertions). Chicago also keeps its
        # /map/tiles/chicago.pmtiles compatibility path and the active-city
        # /map/tiles.pmtiles route.
        if not args.no_tiles:
            simple_dir = REPO_ROOT / "app" / "data" / "simple"
            checked_any = False
            for bundle in sorted(simple_dir.glob("*_simple.pmtiles")):
                city_key = bundle.name[: -len("_simple.pmtiles")]
                if not bundle.exists():
                    continue
                checked_any = True
                expected_header = bundle.read_bytes()[:PMV3_HEADER_SIZE]
                status, header = _get_range(
                    f"{base}/map/tiles/{city_key}.pmtiles", 0, PMV3_HEADER_SIZE - 1
                )
                assert status == 206, f"{city_key} tile archive range request returned {status}"
                assert header == expected_header, (
                    f"served {city_key} tile archive differs from the bundled artifact"
                )
                # Simple bundles are zoom 11-13; assert the served header clamps.
                assert header[100] == 11 and header[101] == 13, (
                    f"{city_key} bundle is not zoom 11-13 (min {header[100]}, max {header[101]})"
                )
                print(f"[smoke] {city_key} tile archive serves its PMTiles header (z11-13)")

            # The active-city route serves Chicago by default (byte-compare).
            if SIMPLE_TILES.exists():
                expected_header = SIMPLE_TILES.read_bytes()[:PMV3_HEADER_SIZE]
                status, header = _get_range(
                    f"{base}/map/tiles.pmtiles", 0, PMV3_HEADER_SIZE - 1
                )
                assert status == 206, f"active tile archive range request returned {status}"
                assert header == expected_header, (
                    "served active tile archive differs from the bundled Chicago artifact"
                )
                print("[smoke] active-city tile route serves the Chicago PMTiles header")

            if not checked_any:
                print("[smoke] committed tile artifacts absent; skipping tile check")

        _expect_status(f"{base}/patterns", 404)
        _expect_status(f"{base}/review", 404)
        print("[smoke] Patterns/Review absent in simple mode")

        _post(f"{base}/quit", b"", "text/plain")
        _wait_for_exit(base)
        print("[smoke] quit endpoint stopped the app")
        print("SMOKE PASS")
        return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    sys.exit(main())
