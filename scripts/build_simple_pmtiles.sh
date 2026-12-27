#!/usr/bin/env bash
# Build the shrunk PMTiles archive bundled with the packaged simple apps.
#
# Scope: the tiles needed to render a city's system at zoom 11-13. Select the
# city with CITY=chicago|nyc|dc (default chicago).
#
# Chicago uses the tile-aligned approach: its tiles form the tile pyramid of
# one tile-aligned bbox (the zoom 13 range, inset by 1e-4 degrees so
# edge-adjacent tiles never intersect it), so a single
# `pmtiles extract --bbox --minzoom=11 --maxzoom=13` yields exactly the
# expected tile count:
#
#   chicago: z11 16  + z12 42  + z13 154 = 212  (x 523-526/1047-1052/2094-2104)
#
# NYC/DC use the same geographic bbox as the full app archives
# (scripts/build_pmtiles.sh, app/cities.py) at zoom 11-13, so the simple
# region matches the full region exactly. Tiles intersecting the bbox:
#
#   nyc: z11 12 (x 602-604, y 768-771)  z12 35 (x 1204-1208, y 1536-1542)
#        z13 117 (x 2408-2416, y 3072-3084)
#   dc:  z11 25 (x 583-587, y 781-785)  z12 81 (x 1166-1174, y 1562-1570)
#        z13 256 (x 2333-2348, y 3125-3140)
#
# The extract skips tiles the source does not carry (empty water tiles), so
# z12/z13 may come up short of the intersecting counts; verification asserts
# the header zoom range and full z11 presence, and reports z12/z13 counts.
#
# Source: for NYC/DC, SOURCE defaults to the local full archive
# (app/data/<city>.pmtiles) so the bundle is a strict z11-13 subset of the
# shipped full region without extra network use, falling back to the pinned
# Protomaps daily build when the local archive is missing. For Chicago,
# SOURCE defaults to the pinned Protomaps build. Point it at a local archive
# to rebuild without network access (identical tiles).
#
# Output: app/data/simple/<city>_simple.pmtiles. Unlike the host archives,
# this artifact IS committed to git because scripts/simple.spec bundles it
# into the macOS and Windows apps when present.
#
# Requires the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles); set
# PMTILES_BIN if it is not on PATH.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

CITY="${CITY:-chicago}"

PROTOMAPS_BUILD="${PROTOMAPS_BUILD:-https://build.protomaps.com/20261227.pmtiles}"
PMTILES_BIN="${PMTILES_BIN:-pmtiles}"
PYTHON="${PYTHON:-python3}"

if ! command -v "${PMTILES_BIN}" >/dev/null 2>&1; then
  echo "pmtiles CLI not found; set PMTILES_BIN or install go-pmtiles." >&2
  exit 1
fi

case "${CITY}" in
  chicago)
    Z13_X0=2094; Z13_X1=2104; Z13_Y0=3038; Z13_Y1=3051
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/simple/chicago_simple.pmtiles"
    SOURCE="${SOURCE:-${PROTOMAPS_BUILD}}"
    # Tile-aligned bbox for the zoom 13 range, inset by 1e-4 degrees (tile
    # width at zoom 13 is ~0.044 degrees), so tiles just outside the ranges
    # never intersect.
    BBOX="$("${PYTHON}" - "${Z13_X0}" "${Z13_X1}" "${Z13_Y0}" "${Z13_Y1}" <<'PY'
import math
import sys

x0, x1, y0, y1 = (int(a) for a in sys.argv[1:5])

def edge(x, y, z):
    n = 2 ** z
    lon = x / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat

west = edge(x0, 0, 13)[0]
east = edge(x1 + 1, 0, 13)[0]
north = edge(0, y0, 13)[1]
south = edge(0, y1 + 1, 13)[1]
eps = 1e-4
print("%.8f,%.8f,%.8f,%.8f" % (west + eps, south + eps, east - eps, north - eps))
PY
)"
    ;;
  nyc)
    # Service-area bbox (matches app/cities.py NYC.bbox and build_pmtiles.sh).
    BBOX="-74.1381,40.5712,-73.7923,40.9524"
    Z11_X0=602; Z11_X1=604; Z11_Y0=768; Z11_Y1=771
    Z12_X0=1204; Z12_X1=1208; Z12_Y0=1536; Z12_Y1=1542
    Z13_X0=2408; Z13_X1=2416; Z13_Y0=3072; Z13_Y1=3084
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/simple/nyc_simple.pmtiles"
    LOCAL_FULL="${PROJECT_ROOT}/app/data/nyc.pmtiles"
    ;;
  dc)
    # Service-area bbox (matches app/cities.py DC.bbox and build_pmtiles.sh).
    BBOX="-77.4594,38.671,-76.7855,39.1658"
    Z11_X0=583; Z11_X1=587; Z11_Y0=781; Z11_Y1=785
    Z12_X0=1166; Z12_X1=1174; Z12_Y0=1562; Z12_Y1=1570
    Z13_X0=2333; Z13_X1=2348; Z13_Y0=3125; Z13_Y1=3140
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/simple/dc_simple.pmtiles"
    LOCAL_FULL="${PROJECT_ROOT}/app/data/dc.pmtiles"
    ;;
  *)
    echo "Unknown CITY '${CITY}' (expected chicago|nyc|dc)." >&2
    exit 1
    ;;
esac

if [ "${CITY}" != "chicago" ] && [ -z "${SOURCE:-}" ]; then
  # Prefer the local full archive; fall back to the pinned build.
  if [ -f "${LOCAL_FULL}" ]; then
    SOURCE="${LOCAL_FULL}"
  else
    SOURCE="${PROTOMAPS_BUILD}"
    echo "note: local full archive ${LOCAL_FULL} not found; using ${SOURCE}" >&2
  fi
fi

OUTPUT="${OUTPUT:-${DEFAULT_OUTPUT}}"

mkdir -p "$(dirname "${OUTPUT}")"

echo "Extracting ${SOURCE} bbox=${BBOX} minzoom=11 maxzoom=13 -> ${OUTPUT}"
"${PMTILES_BIN}" extract "${SOURCE}" "${OUTPUT}" \
  --bbox="${BBOX}" \
  --minzoom=11 \
  --maxzoom=13

echo "Verifying archive metadata:"
"${PMTILES_BIN}" show "${OUTPUT}" | head -12

tile_bytes() {
  "${PMTILES_BIN}" -q tile "${OUTPUT}" "$1" "$2" "$3" 2>/dev/null | wc -c | tr -d ' '
}

count_range() {
  # count_range <z> <x0> <x1> <y0> <y1> -> prints "present total"
  local z="$1" x0="$2" x1="$3" y0="$4" y1="$5"
  local present=0 total=0 bytes x y
  for ((x = x0; x <= x1; x++)); do
    for ((y = y0; y <= y1; y++)); do
      total=$((total + 1))
      bytes="$(tile_bytes "${z}" "${x}" "${y}")"
      if [ "${bytes}" -gt 0 ]; then
        present=$((present + 1))
      fi
    done
  done
  echo "${present} ${total}"
}

missing=0

if [ "${CITY}" = "chicago" ]; then
  # Derived zoom-11/12 ranges from the zoom-13 range (tile pyramid).
  Z12_X0=$((Z13_X0 / 2)); Z12_X1=$((Z13_X1 / 2)); Z12_Y0=$((Z13_Y0 / 2)); Z12_Y1=$((Z13_Y1 / 2))
  Z11_X0=$((Z13_X0 / 4)); Z11_X1=$((Z13_X1 / 4)); Z11_Y0=$((Z13_Y0 / 4)); Z11_Y1=$((Z13_Y1 / 4))

  echo "Verifying all tiles in the z11/z12/z13 ranges are present..."
  for spec in "11 ${Z11_X0} ${Z11_X1} ${Z11_Y0} ${Z11_Y1}" \
              "12 ${Z12_X0} ${Z12_X1} ${Z12_Y0} ${Z12_Y1}" \
              "13 ${Z13_X0} ${Z13_X1} ${Z13_Y0} ${Z13_Y1}"; do
    read -r z x0 x1 y0 y1 <<< "${spec}"
    for ((x = x0; x <= x1; x++)); do
      for ((y = y0; y <= y1; y++)); do
        bytes="$(tile_bytes "${z}" "${x}" "${y}")"
        if [ "${bytes}" -eq 0 ]; then
          echo "missing tile ${z}/${x}/${y}" >&2
          missing=1
        fi
      done
    done
  done

  echo "Verifying no edge-adjacent or out-of-range tiles leaked in..."
  for spec in \
    "13 $((Z13_X0 - 1)) ${Z13_Y0}" "13 $((Z13_X1 + 1)) ${Z13_Y1}" \
    "13 ${Z13_X0} $((Z13_Y0 - 1))" "13 ${Z13_X1} $((Z13_Y1 + 1))" \
    "13 $((Z13_X0 - 1)) $((Z13_Y0 - 1))" "13 $((Z13_X1 + 1)) $((Z13_Y1 + 1))" \
    "10 $((Z13_X0 / 8)) $((Z13_Y0 / 8))" "14 $((Z13_X0 * 2)) $((Z13_Y0 * 2))"; do
    read -r z x y <<< "${spec}"
    bytes="$(tile_bytes "${z}" "${x}" "${y}")"
    if [ "${bytes}" -ne 0 ]; then
      echo "unexpected tile ${z}/${x}/${y} present" >&2
      missing=1
    fi
  done
else
  # Geographic-bbox cities: assert the header zoom range and full z11
  # presence. z12/z13 counts are reported, not asserted (empty source tiles
  # are skipped by the extract).
  header="$("${PMTILES_BIN}" show "${OUTPUT}")"
  if ! grep -q "^min zoom: 11$" <<< "${header}" || ! grep -q "^max zoom: 13$" <<< "${header}"; then
    echo "header zoom range is not 11-13:" >&2
    grep -E "^(min|max) zoom" >&2 || true
    exit 1
  fi

  echo "Verifying z11 range tiles are present..."
  for ((x = Z11_X0; x <= Z11_X1; x++)); do
    for ((y = Z11_Y0; y <= Z11_Y1; y++)); do
      bytes="$(tile_bytes 11 "${x}" "${y}")"
      if [ "${bytes}" -eq 0 ]; then
        echo "missing tile 11/${x}/${y}" >&2
        missing=1
      fi
    done
  done

  echo "Tile presence by zoom (z12/z13 may skip empty source tiles):"
  for spec in "12 ${Z12_X0} ${Z12_X1} ${Z12_Y0} ${Z12_Y1}" \
              "13 ${Z13_X0} ${Z13_X1} ${Z13_Y0} ${Z13_Y1}"; do
    read -r z x0 x1 y0 y1 <<< "${spec}"
    read -r present total <<< "$(count_range "${z}" "${x0}" "${x1}" "${y0}" "${y1}")"
    echo "  z${z}: ${present}/${total} intersecting tiles present"
  done
fi

if [ "${missing}" -ne 0 ]; then
  echo "Tile range verification failed." >&2
  exit 1
fi

echo "PMTiles size: $(du -h "${OUTPUT}" | cut -f1)"
echo "Simple-app PMTiles ready at ${OUTPUT}"