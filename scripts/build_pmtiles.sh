#!/usr/bin/env bash
# Build the local Chicago PMTiles archive from a pinned Protomaps daily build.
#
# Scope: tiles within ~20 miles of the Chicago Loop (41.8781, -87.6298), at
# zoom levels 10-15 only. The bbox below is the bounding box of that 20-mile
# circle (rounded outward), so the corner tiles reach ~28 miles from the Loop;
# everything outside the box and outside z10-15 is excluded.
#
# Requires the `pmtiles` CLI (https://github.com/protomaps/go-pmtiles).
# The resulting file is a host-mounted asset at app/data/chicago.pmtiles and is
# deliberately excluded from the container image and git history.
# The original 20261127.pmtiles pin is no longer hosted (HTTP 404); the default
# below is pinned to the available 20261216.pmtiles build.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PROTOMAPS_BUILD="${PROTOMAPS_BUILD:-https://build.protomaps.com/20261216.pmtiles}"
BBOX="${BBOX:--88.019,41.588,-87.241,42.168}"
MINZOOM="${MINZOOM:-10}"
MAXZOOM="${MAXZOOM:-15}"
OUTPUT="${OUTPUT:-${PROJECT_ROOT}/app/data/chicago.pmtiles}"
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