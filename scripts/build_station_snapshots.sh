#!/usr/bin/env bash
# Wrapper for scripts/build_station_snapshots.py using the project venv.
#
# Builds the NYC + DC station snapshot CSVs from live GBFS feeds and writes
# them to app/data (committed). Pass --divvy to also refresh a scratch Divvy
# CSV; the committed divvy_stations.csv is never overwritten.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-${PROJECT_ROOT}/parser/venv/bin/python}"

exec "${PYTHON}" "${PROJECT_ROOT}/scripts/build_station_snapshots.py" "$@"
