#!/usr/bin/env python3
"""Stream-filter a Photon JSONL dump to places intersecting any region bbox.

The dump is concatenated JSONL: a NominatimDumpFile header, CountryInfo records,
and Place records whose ``content`` holds place objects with ``centroid``,
``bbox``, and ``geometry`` fields. Header and country records are preserved;
Place records keep only the place objects intersecting one of the configured
region bboxes (Chicago + NYC + DC by default), so a single Photon index can
serve every supported city with query-time biasing.

Region bboxes come from ``app/cities.py`` (minLon, minLat, maxLon, maxLat).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import cities

# Region bboxes (minLon, minLat, maxLon, maxLat) to keep places for.
REGIONS: list[tuple[float, float, float, float]] = [
    cities.CITIES[key].bbox for key in cities.CITY_ORDER
]
# Backwards-compatible alias for the original Chicago-only callers.
CHICAGO_BBOX = cities.CITIES["chicago"].bbox


def _in_any_bbox(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> bool:
    for bbox_min_lon, bbox_min_lat, bbox_max_lon, bbox_max_lat in REGIONS:
        if (
            max_lon >= bbox_min_lon
            and min_lon <= bbox_max_lon
            and max_lat >= bbox_min_lat
            and min_lat <= bbox_max_lat
        ):
            return True
    return False


def intersects(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> bool:
    return _in_any_bbox(min_lon, min_lat, max_lon, max_lat)


def point_in_bbox(longitude: float, latitude: float) -> bool:
    for bbox_min_lon, bbox_min_lat, bbox_max_lon, bbox_max_lat in REGIONS:
        if (
            bbox_min_lon <= longitude <= bbox_max_lon
            and bbox_min_lat <= latitude <= bbox_max_lat
        ):
            return True
    return False


def _numeric_pairs(value) -> list[tuple[float, float]]:
    """Flatten nested coordinate arrays into (lon, lat) pairs."""
    pairs: list[tuple[float, float]] = []
    if isinstance(value, list):
        if (
            len(value) >= 2
            and isinstance(value[0], (int, float))
            and isinstance(value[1], (int, float))
        ):
            pairs.append((float(value[0]), float(value[1])))
        else:
            for item in value:
                pairs.extend(_numeric_pairs(item))
    elif isinstance(value, dict):
        coordinates = value.get("coordinates")
        if coordinates is not None:
            pairs.extend(_numeric_pairs(coordinates))
    return pairs


def geometry_intersects(geometry) -> bool:
    pairs = _numeric_pairs(geometry)
    if not pairs:
        return False
    if len(pairs) == 1:
        return point_in_bbox(pairs[0][0], pairs[0][1])
    longitudes = [pair[0] for pair in pairs]
    latitudes = [pair[1] for pair in pairs]
    return intersects(min(longitudes), min(latitudes), max(longitudes), max(latitudes))


def bbox_intersects(values) -> bool:
    """Accept either [minLon, minLat, maxLon, maxLat] or [minLon, maxLat, maxLon, minLat]."""
    if not isinstance(values, list) or len(values) < 4:
        return False
    try:
        numbers = [float(value) for value in values[:4]]
    except (TypeError, ValueError):
        return False
    lon_lat = intersects(numbers[0], numbers[1], numbers[2], numbers[3])
    lon_lat_swapped = intersects(numbers[0], numbers[3], numbers[2], numbers[1])
    return lon_lat or lon_lat_swapped


def place_intersects(place) -> bool:
    centroid = place.get("centroid")
    if isinstance(centroid, list) and len(centroid) >= 2:
        try:
            if point_in_bbox(float(centroid[0]), float(centroid[1])):
                return True
        except (TypeError, ValueError):
            pass
    if bbox_intersects(place.get("bbox")):
        return True
    return geometry_intersects(place.get("geometry"))


def filtered_place_record(record) -> str | None:
    content = record.get("content")
    if not isinstance(content, list):
        return None
    kept = [place for place in content if isinstance(place, dict) and place_intersects(place)]
    if not kept:
        return None
    return json.dumps({"type": "Place", "content": kept}, separators=(",", ":"))


def main() -> int:
    kept_records = 0
    kept_places = 0
    seen_records = 0
    for line in sys.stdin:
        stripped = line.strip()
        if not stripped:
            continue
        seen_records += 1
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        record_type = record.get("type")
        if record_type == "Place":
            filtered = filtered_place_record(record)
            if filtered is None:
                continue
            sys.stdout.write(filtered + "\n")
            kept_records += 1
            kept_places += len(json.loads(filtered)["content"])
        else:
            sys.stdout.write(stripped + "\n")
            kept_records += 1
    sys.stderr.write(
        f"Read {seen_records} records; kept {kept_records} records with {kept_places} places.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
