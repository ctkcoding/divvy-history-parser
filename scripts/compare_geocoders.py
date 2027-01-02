"""Compare the offline open-geocode adapter with public Photon (Phase 0 spike).

Queries real bike-share station names from the committed per-city snapshots
(plus any ``unlocated``/``photon`` rows present in the local city databases)
and a small manual-address sample. Reports:

- offline og coverage/precision against snapshot coordinates,
- public Photon accuracy on a deterministic sample (default 10 names per city,
  respecting its fair-use throttle),
- hybrid accuracy (og first, public Photon for names og cannot confidently
  resolve), and
- og-vs-Photon distance for manual addresses.

Usage:
    python scripts/compare_geocoders.py --photon-sample 10 \
        --output tests/fixtures/geocode_spike.json

Needs the locally built packs under app/data/geocode/ (see
scripts/build_geocode_packs.sh). Pass ``--skip-photon`` to compare only
against snapshot coordinates.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import cities, geo  # noqa: E402
from app.geocoder import RemoteGeocoder  # noqa: E402
from app.open_geocode import OpenGeocodeGeocoder, default_bin_path, default_pack_dir  # noqa: E402

THRESHOLD_MILES = 0.25
MANUAL_ADDRESSES = [
    ("chicago", "4637 N Dover St, Chicago, IL 60640, United States"),
    ("chicago", "5534 N Kenmore Ave, Chicago, IL 60640, United States"),
    ("chicago", "1234 N Clark St, Chicago, IL 60610"),
    ("nyc", "350 5th Ave, New York, NY 10118"),
    ("dc", "1600 Pennsylvania Ave NW, Washington, DC 20500"),
]


def haversine_miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(h)))


def top_coordinate(response: dict) -> tuple[float, float] | None:
    features = response.get("features") or []
    if not features:
        return None
    geometry = features[0].get("geometry") or {}
    coordinates = geometry.get("coordinates") or []
    if len(coordinates) < 2:
        return None
    return float(coordinates[1]), float(coordinates[0])


def load_snapshot_names(city_key: str) -> list[tuple[str, float, float]]:
    cfg = cities.get_city(city_key)
    path = REPO_ROOT / "app" / "data" / cfg.stations_csv
    names: list[tuple[str, float, float]] = []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("station_name") or "").strip()
            if not name:
                continue
            names.append((name, float(row["latitude"]), float(row["longitude"])))
    return names


def load_db_names(city_key: str) -> list[tuple[str, tuple[float, float] | None]]:
    cfg = cities.get_city(city_key)
    path = REPO_ROOT / "app" / "data" / cfg.db_filename
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(
            "SELECT station_raw, latitude, longitude, source FROM station_locations "
            "WHERE source IN ('unlocated', 'photon') ORDER BY station_raw"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    result: list[tuple[str, tuple[float, float] | None]] = []
    for raw, lat, lon, _source in rows:
        coord = (float(lat), float(lon)) if lat is not None and lon is not None else None
        result.append((str(raw), coord))
    return result


def query_params(city_key: str, query: str) -> dict[str, str]:
    cfg = cities.get_city(city_key)
    return {
        "q": query,
        "bbox": cfg.bbox_text,
        "lat": str(cfg.center[0]),
        "lon": str(cfg.center[1]),
        "limit": "1",
    }


def collect_hits(
    geocoder,
    city_key: str,
    samples: list[tuple[str, tuple[float, float] | None]],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for name, expected in samples:
        row: dict[str, object] = {
            "name": name,
            "expected": expected,
            "coordinate": None,
            "error": None,
        }
        try:
            response = geocoder.proxy("api", query_params(city_key, name))
        except Exception as exc:  # noqa: BLE001 - report failures in summary
            row["error"] = str(exc)
        else:
            row["coordinate"] = top_coordinate(response)
        rows.append(row)
    return rows


def summarize(rows: list[dict[str, object]]) -> dict[str, object]:
    tested = len(rows)
    found = within = 0
    distances: list[float] = []
    errors: list[str] = []
    for row in rows:
        if row.get("error"):
            errors.append(f"{row['name']}: {row['error']}")
        coordinate = row.get("coordinate")
        if coordinate is None:
            continue
        found += 1
        expected = row.get("expected")
        if expected is not None:
            distance = haversine_miles(coordinate, expected)
            distances.append(distance)
            if distance <= THRESHOLD_MILES:
                within += 1
    distances.sort()
    return {
        "tested": tested,
        "found": found,
        "within_threshold": within,
        "threshold_miles": THRESHOLD_MILES,
        "coverage": round(within / tested, 4) if tested else None,
        "precision_of_found": round(within / found, 4) if found else None,
        "median_miles": round(distances[len(distances) // 2], 4) if distances else None,
        "errors": errors[:10],
    }


def sample_evenly(items: list, limit: int) -> list:
    if limit <= 0 or len(items) <= limit:
        return list(items)
    step = len(items) / limit
    return [items[int(i * step)] for i in range(limit)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cities", default="chicago,nyc,dc")
    parser.add_argument("--pack-dir", default=str(default_pack_dir()))
    parser.add_argument("--og-bin", default=str(default_bin_path() or ""))
    parser.add_argument("--og-port", type=int, default=2340)
    parser.add_argument("--photon-sample", type=int, default=10)
    parser.add_argument("--skip-photon", action="store_true")
    parser.add_argument("--output", default=str(REPO_ROOT / "tests" / "fixtures" / "geocode_spike.json"))
    args = parser.parse_args()

    city_keys = [key.strip() for key in args.cities.split(",") if key.strip()]
    og = OpenGeocodeGeocoder(
        bin_path=args.og_bin or None,
        pack_dir=args.pack_dir,
        port=args.og_port,
        start_timeout=15,
    )
    photon = None if args.skip_photon else RemoteGeocoder(min_interval=1.0)

    summary: dict[str, object] = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "og_version": "1.1.1",
        "pack_schema": 12,
        "threshold_miles": THRESHOLD_MILES,
        "cities": {},
        "manual_addresses": {},
    }
    city_summaries = summary["cities"]
    assert isinstance(city_summaries, dict)

    try:
        for city_key in city_keys:
            cfg = cities.get_city(city_key)
            snapshot = load_snapshot_names(city_key)
            db_rows = load_db_names(city_key)
            snapshot_samples = [(name, (lat, lon)) for name, lat, lon in snapshot]
            og_rows = collect_hits(og, city_key, snapshot_samples)
            og_summary = summarize(og_rows)
            db_summary = summarize(collect_hits(og, city_key, db_rows))
            entry: dict[str, object] = {
                "label": cfg.label,
                "snapshot_names": len(snapshot_samples),
                "db_unlocated_or_photon": len(db_rows),
                "og_offline": og_summary,
                "og_db_rows": db_summary,
            }
            if photon is not None:
                photon_sample = sample_evenly(snapshot_samples, args.photon_sample)
                og_sample_rows = collect_hits(og, city_key, photon_sample)
                photon_rows = collect_hits(photon, city_key, photon_sample)
                hybrid_rows = []
                og_handled = photon_handled = 0
                for og_row, photon_row in zip(og_sample_rows, photon_rows):
                    if og_row["coordinate"] is not None:
                        coordinate = og_row["coordinate"]
                        og_handled += 1
                    elif photon_row["coordinate"] is not None:
                        coordinate = photon_row["coordinate"]
                        photon_handled += 1
                    else:
                        coordinate = None
                    hybrid_rows.append(
                        {
                            "name": og_row["name"],
                            "expected": og_row["expected"],
                            "coordinate": coordinate,
                            "error": None,
                        }
                    )
                hybrid_summary = summarize(hybrid_rows)
                hybrid_summary["offline_handled"] = og_handled
                hybrid_summary["online_handled"] = photon_handled
                entry["photon_sample"] = summarize(photon_rows)
                entry["hybrid_sample"] = hybrid_summary
            city_summaries[city_key] = entry
            print(
                f"[spike] {city_key}: og offline coverage "
                f"{og_summary['coverage']} (precision {og_summary['precision_of_found']})"
                + (
                    f", photon sample {entry['photon_sample']['coverage']}"
                    f", hybrid sample {entry['hybrid_sample']['coverage']}"
                    if photon is not None
                    else ""
                )
            )

        manual_results = []
        og_manual_found = photon_manual_found = both_close = 0
        for city_key, raw in MANUAL_ADDRESSES:
            address = geo.parse_address(raw, city_key)
            params = query_params(city_key, address["query"])
            og_coord = photon_coord = None
            try:
                og_coord = top_coordinate(og.proxy("api", params))
            except Exception as exc:  # noqa: BLE001
                manual_results.append({"city": city_key, "address": raw, "og_error": str(exc)})
                continue
            if og_coord is not None:
                og_manual_found += 1
            if photon is not None:
                try:
                    photon_coord = top_coordinate(photon.proxy("api", params))
                except Exception as exc:  # noqa: BLE001
                    manual_results.append(
                        {"city": city_key, "address": raw, "photon_error": str(exc)}
                    )
                    continue
                if photon_coord is not None:
                    photon_manual_found += 1
            distance = (
                haversine_miles(og_coord, photon_coord)
                if og_coord is not None and photon_coord is not None
                else None
            )
            if distance is not None and distance <= 0.5:
                both_close += 1
            manual_results.append(
                {
                    "city": city_key,
                    "address": raw,
                    "og": list(og_coord) if og_coord else None,
                    "photon": list(photon_coord) if photon_coord else None,
                    "distance_miles": round(distance, 4) if distance is not None else None,
                }
            )
        summary["manual_addresses"] = {
            "tested": len(MANUAL_ADDRESSES),
            "og_found": og_manual_found,
            "photon_found": photon_manual_found if photon is not None else None,
            "within_half_mile_of_each_other": both_close if photon is not None else None,
            "rows": manual_results,
        }
    finally:
        og.stop()

    def mean_field(field: str, key: str) -> float | None:
        values = []
        for entry in city_summaries.values():
            section = entry.get(key)
            if section and section.get(field) is not None:
                values.append(float(section[field]))
        return sum(values) / len(values) if values else None

    og_precision = mean_field("precision_of_found", "og_offline")
    og_coverage = mean_field("coverage", "og_offline")
    photon_coverage = mean_field("coverage", "photon_sample")
    hybrid_coverage = mean_field("coverage", "hybrid_sample")
    manual = summary["manual_addresses"]
    assert isinstance(manual, dict)

    full_offline_ok = bool(
        og_precision is not None
        and og_precision >= 0.95
        and photon_coverage is not None
        and og_coverage is not None
        and og_coverage >= photon_coverage - 0.10
        and manual["og_found"] >= len(MANUAL_ADDRESSES) - 1
    )
    hybrid_ok = bool(
        og_precision is not None
        and og_precision >= 0.90
        and manual["og_found"] >= len(MANUAL_ADDRESSES) - 1
        and (
            hybrid_coverage is None
            or photon_coverage is None
            or hybrid_coverage >= photon_coverage - 0.05
        )
    )
    if full_offline_ok:
        decision = "full_offline"
    elif hybrid_ok:
        decision = "hybrid"
    else:
        decision = "reject"
    summary["gate"] = {
        "passed": decision != "reject",
        "decision": decision,
        "og_mean_precision": round(og_precision, 4) if og_precision is not None else None,
        "og_mean_coverage": round(og_coverage, 4) if og_coverage is not None else None,
        "photon_mean_coverage": round(photon_coverage, 4) if photon_coverage is not None else None,
        "hybrid_mean_coverage": round(hybrid_coverage, 4) if hybrid_coverage is not None else None,
        "manual_og_found": manual["og_found"],
        "manual_tested": manual["tested"],
    }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"[spike] wrote {output}")
    print(json.dumps(summary["gate"], indent=2))
    return 0 if decision != "reject" else 1


if __name__ == "__main__":
    sys.exit(main())
