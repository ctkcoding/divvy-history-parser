#!/usr/bin/env bash
# Build the shrunk PMTiles archive bundled with the packaged simple apps.
#
# Scope: exactly the tiles needed to render Chicago + Evanston at zoom 11-13:
#   Zoom 11 (16 tiles):  x = 523-526,  y = 759-762  (Evanston mainly y 759-760, x 524-525)
#   Zoom 12 (42 tiles):  x = 1047-1052, y = 1519-1525 (Evanston mainly y 1519-1520, x 1049-1050)
#   Zoom 13 (154 tiles): x = 2094-2104, y = 3038-3051 (Evanston mainly y 3038-3040, x 2099-2101)
#
# The three ranges form a single tile pyramid: the tile-aligned bbox of the
# zoom 13 range maps back to exactly the zoom 12 and zoom 11 ranges above, so
# one `pmtiles extract --bbox --minzoom=11 --maxzoom=13` yields exactly 212
# tiles. The bbox is inset by 1e-4 degrees so tiles just outside the ranges
# never intersect it (tile width at zoom 13 is ~0.044 degrees).
#
# Source: SOURCE defaults to the pinned Protomaps daily build (same pin as
# scripts/build_pmtiles.sh); point it at a local archive such as
# app/data/chicago.pmtiles to rebuild without network access (identical tiles).
#
# Output: app/data/simple/chicago_simple.pmtiles (~7 MB). Unlike the host
# archive, this artifact IS committed to git because scripts/simple.spec
# bundles it into the macOS and Windows apps when present.
#
# Requires the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles); set
# PMTILES_BIN if it is not on PATH.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PROTOMAPS_BUILD="${PROTOMAPS_BUILD:-https://build.protomaps.com/20261216.pmtiles}"
SOURCE="${SOURCE:-${PROTOMAPS_BUILD}}"
OUTPUT="${OUTPUT:-${PROJECT_ROOT}/app/data/simple/chicago_simple.pmtiles}"
PMTILES_BIN="${PMTILES_BIN:-pmtiles}"
PYTHON="${PYTHON:-python3}"

if ! command -v "${PMTILES_BIN}" >/dev/null 2>&1; then
  echo "pmtiles CLI not found; set PMTILES_BIN or install go-pmtiles." >&2
  exit 1
fi

# Tile-aligned bbox for the zoom 13 range (x 2094-2104, y 3038-3051), inset.
BBOX="$("${PYTHON}" - <<'PY'
import math

def edge(x, y, z):
    n = 2 ** z
    lon = x / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat

west = edge(2094, 0, 13)[0]
east = edge(2105, 0, 13)[0]
north = edge(0, 3038, 13)[1]
south = edge(0, 3052, 13)[1]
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

echo "Verifying all 212 tiles (16 + 42 + 154) are present..."
missing=0
for spec in "11 523 526 759 762" "12 1047 1052 1519 1525" "13 2094 2104 3038 3051"; do
  read -r z x0 x1 y0 y1 <<< "${spec}"
  for ((x = x0; x <= x1; x++)); do
    for ((y = y0; y <= y1; y++)); do
      # `pmtiles tile` prints nothing for a missing tile.
      bytes="$("${PMTILES_BIN}" -q tile "${OUTPUT}" "${z}" "${x}" "${y}" 2>/dev/null | wc -c | tr -d ' ')"
      if [ "${bytes}" -eq 0 ]; then
        echo "missing tile ${z}/${x}/${y}" >&2
        missing=1
      fi
    done
  done
done

echo "Verifying no edge-adjacent tiles leaked in..."
for spec in "11 522 759" "11 527 762" "12 1046 1526" "13 2093 3037" "13 2105 3052" "10 261 380" "14 4188 6076"; do
  read -r z x y <<< "${spec}"
  bytes="$("${PMTILES_BIN}" -q tile "${OUTPUT}" "${z}" "${x}" "${y}" 2>/dev/null | wc -c | tr -d ' ')"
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
