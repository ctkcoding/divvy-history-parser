#!/usr/bin/env bash
# Build a local per-city PMTiles archive from a pinned Protomaps daily build.
#
# Scope: tiles within ~20 miles of each city's center, at zoom levels 10-15
# only. Each bbox is the bounding box of that 20-mile circle (rounded outward),
# so corner tiles reach ~28 miles from the center; everything outside the box
# and outside z10-15 is excluded. DC's west edge is widened to -77.420 so the
# -77.4194 Fairfax-edge station is inside.
#
# Select the city with CITY=chicago|nyc|dc (default chicago). Chicago's
# defaults are unchanged.
#
# Requires the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles).
# The resulting file is a host-mounted asset (app/data/<city>.pmtiles) and is
# deliberately excluded from the container image and git history.
# The original 20261127.pmtiles pin is no longer hosted (HTTP 404); the default
# below is pinned to the available 20261216.pmtiles build.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

CITY="${CITY:-chicago}"

case "${CITY}" in
  chicago)
    DEFAULT_BBOX="-88.019,41.588,-87.241,42.168"
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/chicago.pmtiles"
    ;;
  nyc)
    # 20 mi around midtown (40.7549, -73.9840) -> (-74.366,40.465,-73.603,41.044)
    DEFAULT_BBOX="-74.366,40.465,-73.603,41.044"
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/nyc.pmtiles"
    ;;
  dc)
    # 20 mi around the White House (38.8977, -77.0365), widened west to -77.420.
    DEFAULT_BBOX="-77.420,38.608,-76.666,39.187"
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/dc.pmtiles"
    ;;
  *)
    echo "Unknown CITY '${CITY}' (expected chicago|nyc|dc)." >&2
    exit 1
    ;;
esac

PROTOMAPS_BUILD="${PROTOMAPS_BUILD:-https://build.protomaps.com/20261216.pmtiles}"
BBOX="${BBOX:-${DEFAULT_BBOX}}"
MINZOOM="${MINZOOM:-10}"
MAXZOOM="${MAXZOOM:-15}"
OUTPUT="${OUTPUT:-${DEFAULT_OUTPUT}}"
PMTILES_BIN="${PMTILES_BIN:-pmtiles}"

if ! command -v "${PMTILES_BIN}" >/dev/null 2>&1; then
  echo "pmtiles CLI not found; set PMTILES_BIN or install go-pmtiles." >&2
  exit 1
fi

mkdir -p "$(dirname "${OUTPUT}")"

echo "Extracting ${PROTOMAPS_BUILD} bbox=${BBOX} minzoom=${MINZOOM} maxzoom=${MAXZOOM} -> ${OUTPUT}"
"${PMTILES_BIN}" extract "${PROTOMAPS_BUILD}" "${OUTPUT}" \
  --bbox="${BBOX}" \
  --minzoom="${MINZOOM}" \
  --maxzoom="${MAXZOOM}"

echo "Verifying archive metadata:"
"${PMTILES_BIN}" show "${OUTPUT}"

echo "PMTiles size: $(du -h "${OUTPUT}" | cut -f1)"
