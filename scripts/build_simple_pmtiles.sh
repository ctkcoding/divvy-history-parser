#!/usr/bin/env bash
# Build the shrunk PMTiles archive bundled with the packaged simple apps.
#
# Scope: exactly the tiles needed to render a city's system at zoom 11-13.
# Select the city with CITY=chicago|nyc|dc (default chicago). Each city's
# tiles form the tile pyramid of one tile-aligned bbox (the zoom 13 range,
# inset by 1e-4 degrees so edge-adjacent tiles never intersect it), so a single
# `pmtiles extract --bbox --minzoom=11 --maxzoom=13` yields exactly the
# expected tile count:
#
#   chicago: z11 16  + z12 42  + z13 154 = 212  (x 523-526/1047-1052/2094-2104)
#   nyc:     z11 12  + z12 35  + z13 130 = 177  (z13 x 2408-2417, y 3072-3084)
#   dc:      z11 25  + z12 81  + z13 306 = 412  (z13 x 2332-2349, y 3125-3141)
#
# Source: SOURCE defaults to the pinned Protomaps daily build (same pin as
# scripts/build_pmtiles.sh); point it at a local archive such as
# app/data/chicago.pmtiles to rebuild without network access (identical tiles).
#
# Output: app/data/simple/<city>_simple.pmtiles. Unlike the host archive, this
# artifact IS committed to git because scripts/simple.spec bundles it into the
# macOS and Windows apps when present.
#
# Requires the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles); set
# PMTILES_BIN if it is not on PATH.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

CITY="${CITY:-chicago}"

case "${CITY}" in
  chicago)
    Z13_X0=2094; Z13_X1=2104; Z13_Y0=3038; Z13_Y1=3051
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/simple/chicago_simple.pmtiles"
    ;;
  nyc)
    Z13_X0=2408; Z13_X1=2417; Z13_Y0=3072; Z13_Y1=3084
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/simple/nyc_simple.pmtiles"
    ;;
  dc)
    Z13_X0=2332; Z13_X1=2349; Z13_Y0=3125; Z13_Y1=3141
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/simple/dc_simple.pmtiles"
    ;;
  *)
    echo "Unknown CITY '${CITY}' (expected chicago|nyc|dc)." >&2
    exit 1
    ;;
esac

PROTOMAPS_BUILD="${PROTOMAPS_BUILD:-https://build.protomaps.com/20261216.pmtiles}"
SOURCE="${SOURCE:-${PROTOMAPS_BUILD}}"
OUTPUT="${OUTPUT:-${DEFAULT_OUTPUT}}"
PMTILES_BIN="${PMTILES_BIN:-pmtiles}"
PYTHON="${PYTHON:-python3}"

if ! command -v "${PMTILES_BIN}" >/dev/null 2>&1; then
  echo "pmtiles CLI not found; set PMTILES_BIN or install go-pmtiles." >&2
  exit 1
fi

# Tile-aligned bbox for the zoom 13 range, inset by 1e-4 degrees (tile width at
# zoom 13 is ~0.044 degrees), so tiles just outside the ranges never intersect.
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

mkdir -p "$(dirname "${OUTPUT}")"

echo "Extracting ${SOURCE} bbox=${BBOX} minzoom=11 maxzoom=13 -> ${OUTPUT}"
"${PMTILES_BIN}" extract "${SOURCE}" "${OUTPUT}" \
  --bbox="${BBOX}" \
  --minzoom=11 \
  --maxzoom=13

echo "Verifying archive metadata:"
"${PMTILES_BIN}" show "${OUTPUT}" | head -12

# Derived zoom-11/12 ranges from the zoom-13 range (tile pyramid).
Z12_X0=$((Z13_X0 / 2)); Z12_X1=$((Z13_X1 / 2)); Z12_Y0=$((Z13_Y0 / 2)); Z12_Y1=$((Z13_Y1 / 2))
Z11_X0=$((Z13_X0 / 4)); Z11_X1=$((Z13_X1 / 4)); Z11_Y0=$((Z13_Y0 / 4)); Z11_Y1=$((Z13_Y1 / 4))

tile_bytes() {
  "${PMTILES_BIN}" -q tile "${OUTPUT}" "$1" "$2" "$3" 2>/dev/null | wc -c | tr -d ' '
}

echo "Verifying all tiles in the z11/z12/z13 ranges are present..."
missing=0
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

if [ "${missing}" -ne 0 ]; then
  echo "Tile range verification failed." >&2
  exit 1
fi

echo "PMTiles size: $(du -h "${OUTPUT}" | cut -f1)"
echo "Simple-app PMTiles ready at ${OUTPUT}"
