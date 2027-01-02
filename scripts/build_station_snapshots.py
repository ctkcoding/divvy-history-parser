#!/usr/bin/env python3
"""Build bundled bike-share station snapshot CSVs from live GBFS feeds.

Divvy, Citi Bike, and Capital Bikeshare all publish a GBFS
``station_information.json`` feed whose station ``name`` values match the
ride-history station strings nearly verbatim (same Lyft operating backend).
This script fetches each feed and writes a CSV with the columns
``geo.load_station_snapshot`` reads — ``station_name,latitude,longitude`` —
plus ``id,short_name,capacity`` kept for provenance (extra columns are ignored
by the loader).

Deterministic behavior:
  * rows are sorted by station name;
  * exact-duplicate names are dropped (only when their coordinates agree, so a
    numbered-variant pair like "X 1"/"X 2" is never confused — those have
    distinct names and stay ambiguous by the existing canonical-match rules);
  * counts are printed for review.

The committed ``divvy_stations.csv`` (City of Chicago Socrata snapshot) is
never overwritten; ``--divvy`` writes a refreshed Divvy CSV to a scratch path.

Usage:
    parser/venv/bin/python scripts/build_station_snapshots.py            # nyc + dc
    parser/venv/bin/python scripts/build_station_snapshots.py --divvy    # + scratch Divvy
"""

from __future__ import annotations

import argparse
import csv
import json
import ssl
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import cities  # noqa: E402

DATA_DIR = REPO_ROOT / "app" / "data"

FIELDNAMES = ["station_name", "latitude", "longitude", "id", "short_name", "capacity"]

# Cities written by default; Chicago is opt-in via --divvy (its committed
# Socrata-derived snapshot stays the default and is never overwritten).
DEFAULT_CITIES = ("nyc", "dc")
DIVVY_SCRATCH = DATA_DIR / "divvy_stations_refreshed.csv"


def _ssl_context():
    """Prefer certifi's CA bundle (bundled Python ships without system CAs)."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def fetch_stations(url: str) -> list[dict]:
    request = urllib.request.Request(url, headers={"User-Agent": "bikeshare-history-parser station snapshot"})
    with urllib.request.urlopen(request, timeout=60, context=_ssl_context()) as response:
        payload = json.loads(response.read().decode("utf-8"))
    data = payload.get("data") or {}
    stations = data.get("stations") or []
    if not isinstance(stations, list):
        raise ValueError(f"Unexpected GBFS payload from {url}")
    return stations


def build_rows(stations: list[dict]) -> tuple[list[dict], int]:
    """Normalize GBFS stations to CSV rows, dropping ambiguous duplicates."""
    by_name: dict[str, list[dict]] = {}
    for station in stations:
        name = str(station.get("name") or "").strip()
        latitude = station.get("lat")
        longitude = station.get("lon")
        if not name or latitude is None or longitude is None:
            continue
        by_name.setdefault(name, []).append(station)

    rows: list[dict] = []
    dropped = 0
    for name in sorted(by_name):
        group = by_name[name]
        first = group[0]
        coords = {(float(s["lat"]), float(s["lon"])) for s in group}
        if len(coords) > 1:
            # Same name, different coordinates: ambiguous, drop the name.
            dropped += len(group)
            continue
        rows.append(
            {
                "station_name": name,
                "latitude": first["lat"],
                "longitude": first["lon"],
                "id": first.get("station_id") or first.get("id") or "",
                "short_name": first.get("short_name") or "",
                "capacity": first.get("capacity") if first.get("capacity") is not None else "",
            }
        )
    return rows, dropped


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        # lineterminator="\n" matches the committed divvy_stations.csv (LF) and
        # avoids CRLF churn in git.
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def build_city(city_key: str, out_path: Path | None = None) -> int:
    config = cities.get_city(city_key)
    print(f"Fetching {config.label} ({config.system}) GBFS: {config.gbfs_url}")
    stations = fetch_stations(config.gbfs_url)
    rows, dropped = build_rows(stations)
    target = out_path if out_path is not None else DATA_DIR / config.stations_csv
    write_csv(target, rows)
    lats = [row["latitude"] for row in rows]
    lons = [row["longitude"] for row in rows]
    extent = ""
    if lats and lons:
        extent = f" (lat {min(lats):.4f}..{max(lats):.4f}, lon {min(lons):.4f}..{max(lons):.4f})"
    print(
        f"  wrote {len(rows)} stations -> {target} "
        f"[dropped {dropped} ambiguous duplicate-name rows]{extent}"
    )
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cities",
        nargs="+",
        default=list(DEFAULT_CITIES),
        choices=list(cities.CITY_ORDER),
        help="cities to build (default: nyc dc)",
    )
    parser.add_argument(
        "--divvy",
        action="store_true",
        help="also write a refreshed Divvy CSV to a scratch path (never overwrites divvy_stations.csv)",
    )
    args = parser.parse_args(argv)

    total = 0
    for city_key in args.cities:
        total += build_city(city_key)
    if args.divvy:
        total += build_city("chicago", out_path=DIVVY_SCRATCH)
        print(f"  (Divvy snapshot written to scratch {DIVVY_SCRATCH.name}; committed divvy_stations.csv untouched)")
    print(f"Done. {total} stations written across the requested feeds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
