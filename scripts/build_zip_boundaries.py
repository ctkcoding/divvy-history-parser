#!/usr/bin/env python3
"""Build bundled ZIP (ZCTA) boundary GeoJSON files for the supported cities.

Feeds ``app/zips.py``'s Layer-2 zip sanity check and the manual pin-placement
mapper (plans/geocode_errors.md §5 Layer 2 / §6). The input is the Census
cartographic-boundary ZCTA file (1:500k, public domain):

    https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_us_zcta520_500k.zip

The 2020 GENZ file is the smallest published 1:500k ZCTA set (GENZ2024/2025
no longer publish ZCTA cartographic boundaries; the detailed TIGER2025 file is
529 MB). It is fine for a reject/accept sanity gate — not authoritative address
matching (ZCTA ≈ USPS ZIP, with boundary nuances).

For each city in ``app/cities.py`` the script keeps ZCTAs whose bounding box
intersects the city's service-area bbox (plus a small margin), simplifies the
rings with Douglas-Peucker, and writes ``app/data/zips/<city>.geojson`` with
one Feature per ZIP:

    properties: {"zip": "60640", "centroid": [lat, lon], "bbox": [w,s,e,n]}
    geometry:   Polygon / MultiPolygon in GeoJSON [lon, lat] coordinates

Pure standard library (shapefile + DBF parsed directly with ``struct``) so no
geo dependencies are needed. The downloaded archive is deleted after a
successful build unless ``--keep-archive`` is passed.

Usage:
    parser/venv/bin/python scripts/build_zip_boundaries.py
    parser/venv/bin/python scripts/build_zip_boundaries.py --source PATH_OR_URL
"""

from __future__ import annotations

import argparse
import json
import math
import ssl
import struct
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.cities import city_list

DEFAULT_SOURCE = (
    "https://www2.census.gov/geo/tiger/GENZ2020/shp/cb_2020_us_zcta520_500k.zip"
)
DEFAULT_OUTPUT_DIR = REPO_ROOT / "app" / "data" / "zips"
SCRATCH_DIR = REPO_ROOT / "build" / "tmp" / "zcta"
DEFAULT_TOLERANCE = 0.0003  # degrees (~30 m at Chicago latitude)
DEFAULT_MARGIN = 0.05  # degrees of padding around each city's service bbox
COORD_DECIMALS = 5  # ~1 m precision; keeps the committed JSON small


def _ssl_context() -> ssl.SSLContext:
    """Prefer certifi's CA bundle (bundled Python ships without system CAs)."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def download_source(source: str, scratch_dir: Path) -> Path:
    """Resolve a local archive path or download the source zip to scratch."""
    local = Path(source)
    if local.exists():
        return local
    scratch_dir.mkdir(parents=True, exist_ok=True)
    target = scratch_dir / Path(source).name
    if not target.exists():
        print(f"Downloading {source} …")
        request = urllib.request.Request(
            source, headers={"User-Agent": "bikeshare-history-parser zip boundaries"}
        )
        with urllib.request.urlopen(
            request, timeout=300, context=_ssl_context()
        ) as response, target.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
    return target


def extract_shapefile_parts(archive: Path, scratch_dir: Path) -> tuple[Path, Path]:
    """Extract the .shp and .dbf members from the Census zip archive."""
    scratch_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        shp_name = next((n for n in names if n.endswith(".shp")), None)
        dbf_name = next((n for n in names if n.endswith(".dbf")), None)
        if shp_name is None or dbf_name is None:
            raise SystemExit(f"No .shp/.dbf members found in {archive}")
        zf.extract(shp_name, scratch_dir)
        zf.extract(dbf_name, scratch_dir)
    return scratch_dir / shp_name, scratch_dir / dbf_name


def read_dbf_field(dbf_path: Path, field_name: str) -> list[str]:
    """Return one character field's values in record order from a DBF file."""
    with dbf_path.open("rb") as handle:
        header = handle.read(32)
        num_records = struct.unpack("<I", header[4:8])[0]
        header_len = struct.unpack("<H", header[8:10])[0]
        record_len = struct.unpack("<H", header[10:12])[0]
        fields: list[tuple[str, int, int]] = []  # (name, offset, length)
        offset = 1  # records start with a 1-byte deletion flag
        while True:
            descriptor = handle.read(32)
            if not descriptor or descriptor[0] == 0x0D:
                break
            name = descriptor[:11].split(b"\0", 1)[0].decode("ascii")
            length = descriptor[16]
            fields.append((name, offset, length))
            offset += length
        handle.seek(header_len)
        target = next((f for f in fields if f[0] == field_name), None)
        if target is None:
            raise SystemExit(f"Field {field_name!r} not found in {dbf_path}")
        values: list[str] = []
        for _ in range(num_records):
            record = handle.read(record_len)
            if not record:
                break
            _, field_offset, field_len = target
            values.append(
                record[field_offset:field_offset + field_len].decode("ascii").strip()
            )
    return values


def read_shp_polygons(shp_path: Path):
    """Yield ``(bbox, rings)`` for every polygon record in a shapefile.

    ``rings`` is a list of rings, each a list of ``(lon, lat)`` tuples, in
    shapefile part order (outer rings clockwise, holes counter-clockwise).
    """
    with shp_path.open("rb") as handle:
        header = handle.read(100)
        if len(header) < 100:
            return
        while True:
            record_header = handle.read(8)
            if len(record_header) < 8:
                break
            _number, content_len = struct.unpack(">ii", record_header)
            content = handle.read(content_len * 2)
            if len(content) < 4:
                break
            shape_type = struct.unpack("<i", content[:4])[0]
            if shape_type not in (5, 15, 25):  # Polygon, PolygonZ, PolygonM
                continue
            min_lon, min_lat, max_lon, max_lat = struct.unpack("<4d", content[4:36])
            num_parts, num_points = struct.unpack("<2i", content[36:44])
            parts_start = 44
            parts = list(
                struct.unpack(f"<{num_parts}i", content[parts_start:parts_start + 4 * num_parts])
            )
            points_start = parts_start + 4 * num_parts
            points = [
                struct.unpack("<2d", content[points_start + 16 * i:points_start + 16 * (i + 1)])
                for i in range(num_points)
            ]
            rings = []
            for index, start in enumerate(parts):
                end = parts[index + 1] if index + 1 < num_parts else num_points
                ring = [(lon, lat) for lon, lat in points[start:end]]
                if ring:
                    rings.append(ring)
            yield (min_lon, min_lat, max_lon, max_lat), rings


def ring_signed_area(ring: list[tuple[float, float]]) -> float:
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def point_in_ring(lon: float, lat: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        if (y1 > lat) != (y2 > lat):
            cross_lon = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lon < cross_lon:
                inside = not inside
    return inside


def point_in_polygon_rings(
    lon: float, lat: float, polygon: list[list[tuple[float, float]]]
) -> bool:
    """GeoJSON polygon: first ring is the outer boundary, rest are holes."""
    if not polygon or not point_in_ring(lon, lat, polygon[0]):
        return False
    return not any(point_in_ring(lon, lat, hole) for hole in polygon[1:])


def simplify_ring(
    ring: list[tuple[float, float]], tolerance: float
) -> list[tuple[float, float]]:
    """Douglas-Peucker simplification for a closed ring."""
    if len(ring) <= 4 or tolerance <= 0:
        return ring

    def point_line_distance(point, start, end):
        px, py = point
        sx, sy = start
        ex, ey = end
        dx, dy = ex - sx, ey - sy
        if dx == 0 and dy == 0:
            return math.hypot(px - sx, py - sy)
        t = ((px - sx) * dx + (py - sy) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        return math.hypot(px - (sx + t * dx), py - (sy + t * dy))

    def simplify(points):
        if len(points) <= 2:
            return points
        start, end = points[0], points[-1]
        max_distance = -1.0
        index = 0
        for i in range(1, len(points) - 1):
            distance = point_line_distance(points[i], start, end)
            if distance > max_distance:
                max_distance = distance
                index = i
        if max_distance > tolerance:
            left = simplify(points[: index + 1])
            right = simplify(points[index:])
            return left[:-1] + right
        return [start, end]

    # Split the closed ring in half so the shared start/end vertex does not
    # anchor a degenerate simplification; re-close at the end.
    midpoint = len(ring) // 2
    first = simplify(ring[: midpoint + 1])
    second = simplify(ring[midpoint:])
    simplified = first[:-1] + second
    if simplified[0] != simplified[-1]:
        simplified.append(simplified[0])
    return simplified if len(simplified) >= 4 else ring


def round_ring(ring: list[tuple[float, float]]) -> list[list[float]]:
    return [[round(lon, COORD_DECIMALS), round(lat, COORD_DECIMALS)] for lon, lat in ring]


def rings_to_geometry(
    rings: list[list[tuple[float, float]]], tolerance: float
) -> tuple[dict[str, object] | None, float, float]:
    """Group shapefile rings into GeoJSON polygons and compute a centroid.

    Shapefile outer rings are clockwise (negative signed area) and holes are
    counter-clockwise. Returns ``(geometry, centroid_lat, centroid_lon)``.
    """
    polygons: list[list[list[tuple[float, float]]]] = []
    for ring in rings:
        closed = list(ring)
        if closed and closed[0] != closed[-1]:
            closed.append(closed[0])
        if len(closed) < 4:
            continue
        area = ring_signed_area(closed)
        if area < 0:  # outer ring (clockwise)
            polygons.append([closed])
        elif polygons:
            polygons[-1].append(closed)  # hole belonging to the last outer ring
    if not polygons:
        return None, 0.0, 0.0

    # Area-weighted centroid across the outer rings. Outer rings are clockwise
    # (negative signed area), so divide the shoelace sums by the signed area to
    # keep the signs right, then weight each polygon by its absolute area.
    total_area = 0.0
    centroid_x = 0.0
    centroid_y = 0.0
    for polygon in polygons:
        outer = polygon[0]
        signed_area = ring_signed_area(outer)
        if signed_area == 0:
            continue
        cx = 0.0
        cy = 0.0
        for i in range(len(outer) - 1):
            x1, y1 = outer[i]
            x2, y2 = outer[i + 1]
            cross = x1 * y2 - x2 * y1
            cx += (x1 + x2) * cross
            cy += (y1 + y2) * cross
        cx /= 6.0 * signed_area
        cy /= 6.0 * signed_area
        weight = abs(signed_area)
        centroid_x += cx * weight
        centroid_y += cy * weight
        total_area += weight
    if total_area <= 0:
        return None, 0.0, 0.0
    centroid_lon = centroid_x / total_area
    centroid_lat = centroid_y / total_area

    simplified_polygons = [
        [simplify_ring(ring, tolerance) for ring in polygon] for polygon in polygons
    ]
    if len(simplified_polygons) == 1:
        geometry = {
            "type": "Polygon",
            "coordinates": [
                round_ring(ring) for ring in simplified_polygons[0]
            ],
        }
    else:
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [
                [round_ring(ring) for ring in polygon]
                for polygon in simplified_polygons
            ],
        }
    return geometry, round(centroid_lat, 6), round(centroid_lon, 6)


def build_city_feature_collection(
    city_bbox: tuple[float, float, float, float],
    zips: list[str],
    polygons: list[tuple[tuple[float, float, float, float], list[list[tuple[float, float]]]]],
    tolerance: float,
    margin: float,
) -> dict[str, object]:
    min_lon, min_lat, max_lon, max_lat = city_bbox
    padded = (min_lon - margin, min_lat - margin, max_lon + margin, max_lat + margin)
    features: list[dict[str, object]] = []
    seen: set[str] = set()
    for zip_code, (bbox, rings) in zip(zips, polygons):
        if not zip_code or zip_code in seen:
            continue
        z_min_lon, z_min_lat, z_max_lon, z_max_lat = bbox
        if (
            z_max_lon < padded[0]
            or z_min_lon > padded[2]
            or z_max_lat < padded[1]
            or z_min_lat > padded[3]
        ):
            continue
        geometry, centroid_lat, centroid_lon = rings_to_geometry(rings, tolerance)
        if geometry is None:
            continue
        seen.add(zip_code)
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "zip": zip_code,
                    "centroid": [centroid_lat, centroid_lon],
                    "bbox": [
                        round(z_min_lon, COORD_DECIMALS),
                        round(z_min_lat, COORD_DECIMALS),
                        round(z_max_lon, COORD_DECIMALS),
                        round(z_max_lat, COORD_DECIMALS),
                    ],
                },
                "geometry": geometry,
            }
        )
    features.sort(key=lambda feature: feature["properties"]["zip"])
    return {"type": "FeatureCollection", "features": features}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="ZCTA zip URL or local path")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    parser.add_argument("--keep-archive", action="store_true")
    args = parser.parse_args()

    scratch_dir = SCRATCH_DIR
    archive = download_source(args.source, scratch_dir)
    shp_path, dbf_path = extract_shapefile_parts(archive, scratch_dir)
    zips = read_dbf_field(dbf_path, "ZCTA5CE20")
    polygons = list(read_shp_polygons(shp_path))
    if len(zips) != len(polygons):
        raise SystemExit(
            f"Shapefile/DBF record count mismatch: {len(polygons)} polygons, {len(zips)} zips"
        )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    for city in city_list():
        collection = build_city_feature_collection(
            city.bbox, zips, polygons, args.tolerance, args.margin
        )
        target = output_dir / f"{city.key}.geojson"
        target.write_text(
            json.dumps(collection, separators=(",", ":")) + "\n", encoding="utf-8"
        )
        print(f"{city.key}: {len(collection['features'])} zips -> {target} ({target.stat().st_size} bytes)")

    if not args.keep_archive:
        for path in (archive, shp_path, dbf_path):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            scratch_dir.rmdir()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
