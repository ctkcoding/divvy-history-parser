"""Bundled ZCTA (ZIP) boundary registry for the Layer-2 zip sanity check.

Loads the committed ``app/data/zips/<city>.geojson`` files built by
``scripts/build_zip_boundaries.py`` (Census cartographic-boundary ZCTA 1:500k
polygons filtered to each city's service-area bbox). Pure Python, no network:

- ``zip_at(lat, lon, city)`` — ZIP containing a point (ray casting; holes
  excluded), or ``None`` when the point falls outside every bundled ZIP.
- ``zip_centroid(zip, city)`` / ``zip_bbox(zip, city)`` — framing helpers for
  the manual pin-placement mapper.
- ``zip_geometry(zip, city)`` — GeoJSON Polygon/MultiPolygon for the mapper
  dialog's ``/zips/<zip>.json`` endpoint.
- ``has_zip(zip, city)`` — whether the ZIP is in the city's bundled registry.
- ``extract_zip(text, city)`` — hardened 5-digit ZIP extraction: prefers the
  last candidate that belongs to the city's registry (so a 5-digit house
  number is not misread as a zip), falling back to the last 5-digit group.

ZCTA boundaries approximate USPS ZIP codes (PO-box-only ZIPs, boundary
nuances) — fine for a sanity gate and pin framing, not authoritative address
matching (plans/geocode_errors.md §5).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from app.cities import get_city

ZIPS_DIR = Path(__file__).resolve().parent / "data" / "zips"
ZIP_RE = re.compile(r"\b(\d{5})\b")


def _ring_contains(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    count = len(ring)
    for index in range(count):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % count]
        if (y1 > lat) != (y2 > lat):
            cross_lon = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lon < cross_lon:
                inside = not inside
    return inside


def _polygon_contains(lon: float, lat: float, polygon: list[list[list[float]]]) -> bool:
    """GeoJSON polygon rings: outer first, holes after."""
    if not polygon or not _ring_contains(lon, lat, polygon[0]):
        return False
    return not any(_ring_contains(lon, lat, hole) for hole in polygon[1:])


def _geometry_contains(lon: float, lat: float, geometry: dict[str, object]) -> bool:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates") or []
    if geometry_type == "Polygon":
        return _polygon_contains(lon, lat, coordinates)
    if geometry_type == "MultiPolygon":
        return any(_polygon_contains(lon, lat, polygon) for polygon in coordinates)
    return False


@lru_cache(maxsize=None)
def load_city_zips(city: str | None = None) -> dict[str, dict[str, object]]:
    """Return the city's bundled ZIP index: ``zip -> {bbox, centroid, geometry}``."""
    key = get_city(city).key
    path = ZIPS_DIR / f"{key}.geojson"
    if not path.exists():
        return {}
    try:
        collection = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    index: dict[str, dict[str, object]] = {}
    for feature in collection.get("features") or []:
        properties = feature.get("properties") or {}
        zip_code = properties.get("zip")
        geometry = feature.get("geometry")
        if not zip_code or not geometry:
            continue
        bbox = properties.get("bbox") or [0.0, 0.0, 0.0, 0.0]
        centroid = properties.get("centroid") or [0.0, 0.0]
        index[str(zip_code)] = {
            "zip": str(zip_code),
            "bbox": tuple(bbox),
            "centroid": tuple(centroid),
            "geometry": geometry,
        }
    return index


def city_zips(city: str | None = None) -> set[str]:
    """All bundled ZIP codes for the city."""
    return set(load_city_zips(city).keys())


def has_zip(zip_code: str | None, city: str | None = None) -> bool:
    """True when the ZIP is present in the city's bundled registry."""
    if not zip_code:
        return False
    return str(zip_code) in load_city_zips(city)


def zip_info(zip_code: str | None, city: str | None = None) -> dict[str, object] | None:
    """Lookup entry for one ZIP (bbox, centroid, geometry), or None."""
    if not zip_code:
        return None
    entry = load_city_zips(city).get(str(zip_code))
    if entry is None:
        return None
    return {
        "zip": entry["zip"],
        "bbox": list(entry["bbox"]),
        "centroid": list(entry["centroid"]),
        "geometry": entry["geometry"],
    }


def zip_at(latitude: float, longitude: float, city: str | None = None) -> str | None:
    """ZIP containing ``(latitude, longitude)``, or None outside bundled ZIPs."""
    for zip_code, entry in load_city_zips(city).items():
        min_lon, min_lat, max_lon, max_lat = entry["bbox"]
        if not (min_lon <= longitude <= max_lon and min_lat <= latitude <= max_lat):
            continue
        if _geometry_contains(longitude, latitude, entry["geometry"]):
            return zip_code
    return None


def point_in_zip(
    latitude: float, longitude: float, zip_code: str | None, city: str | None = None
) -> bool:
    """True when the point falls inside the bundled polygon for ``zip_code``."""
    if not zip_code:
        return False
    entry = load_city_zips(city).get(str(zip_code))
    if entry is None:
        return False
    return _geometry_contains(longitude, latitude, entry["geometry"])


def zip_centroid(zip_code: str | None, city: str | None = None) -> tuple[float, float] | None:
    """``(latitude, longitude)`` centroid for a bundled ZIP, or None."""
    info = zip_info(zip_code, city)
    if info is None:
        return None
    return (info["centroid"][0], info["centroid"][1])


def zip_bbox(zip_code: str | None, city: str | None = None) -> tuple[float, float, float, float] | None:
    """``(minLon, minLat, maxLon, maxLat)`` for a bundled ZIP, or None."""
    info = zip_info(zip_code, city)
    if info is None:
        return None
    return tuple(info["bbox"])


def zip_geometry(zip_code: str | None, city: str | None = None) -> dict[str, object] | None:
    """GeoJSON Polygon/MultiPolygon geometry for a bundled ZIP, or None."""
    info = zip_info(zip_code, city)
    return info["geometry"] if info is not None else None


def extract_zip(text: str | None, city: str | None = None) -> str | None:
    """Extract a 5-digit ZIP from an address-style string.

    Prefers the last candidate present in the city's bundled ZIP registry so a
    5-digit house number is not mistaken for a zip (plans/geocode_errors.md
    §6); falls back to the last 5-digit group when none is in the registry or
    no registry data exists.
    """
    if not text:
        return None
    candidates = ZIP_RE.findall(text)
    if not candidates:
        return None
    registry = load_city_zips(city)
    if registry:
        for candidate in reversed(candidates):
            if candidate in registry:
                return candidate
    return candidates[-1]
