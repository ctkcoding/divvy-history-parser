#!/usr/bin/env bash
# Build a local per-city PMTiles archive from a pinned Protomaps daily build.
#
# Scope: zoom levels 10-15 only. Chicago's bbox is the bounding box of a
# ~20-mile circle around the center (corner tiles reach ~28 miles). NYC/DC
# bboxes are service-area derived: the GBFS station extent plus 0.04 degrees
# of margin (the same values as the Photon bboxes in app/cities.py), so every
# station - including DC's Fairfax-edge station at lon -77.4194 - is inside.
# Everything outside the box and outside z10-15 is excluded.
#
# Select the city with CITY=chicago|nyc|dc (default chicago). Chicago's
# defaults are unchanged.
#
# Requires the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles).
# The resulting file is a host-mounted asset (app/data/<city>.pmtiles) and is
# deliberately excluded from the container image and git history.
# Protomaps rotates daily builds after about a week (the 20261127 and
# 20261216 pins have both died with HTTP 404); when the pin 404s, list recent
# dates and re-pin PROTOMAPS_BUILD to a live one.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

CITY="${CITY:-chicago}"

case "${CITY}" in
  chicago)
    DEFAULT_BBOX="-88.019,41.588,-87.241,42.168"
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/chicago.pmtiles"
    ;;
  nyc)
    # Service-area bbox: GBFS station extent + 0.04 margin (matches
    # app/cities.py NYC.bbox). z10-15 intersecting tiles: 2127.
    DEFAULT_BBOX="-74.1381,40.5712,-73.7923,40.9524"
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/nyc.pmtiles"
    ;;
  dc)
    # Service-area bbox: GBFS station extent + 0.04 margin (matches
    # app/cities.py DC.bbox); west edge covers the Fairfax-edge station.
    # z10-15 intersecting tiles: 4989.
    DEFAULT_BBOX="-77.4594,38.671,-76.7855,39.1658"
    DEFAULT_OUTPUT="${PROJECT_ROOT}/app/data/dc.pmtiles"
    ;;
  *)
    echo "Unknown CITY '${CITY}' (expected chicago|nyc|dc)." >&2
    exit 1
    ;;
esac

PROTOMAPS_BUILD="${PROTOMAPS_BUILD:-https://build.protomaps.com/20261227.pmtiles}"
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
