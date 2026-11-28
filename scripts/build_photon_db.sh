#!/usr/bin/env bash
# Build the Chicago-only Photon database from the pinned GraphHopper USA dump.
#
# The dump is downloaded once into build/tmp/photon, stream-filtered to places
# intersecting the Chicago bbox, then imported by Photon 1.3.0. The resulting
# database lives under photon_data/photon_data and is host-mounted, gitignored,
# and excluded from the container image.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PHOTON_VERSION="${PHOTON_VERSION:-1.3.0}"
DUMP_URL="${DUMP_URL:-https://download1.graphhopper.com/public/north-america/usa/photon-dump-usa-1.0-latest.jsonl.zst}"
DUMP_PATH="${DUMP_PATH:-${PROJECT_ROOT}/build/tmp/photon/photon-dump-usa.jsonl.zst}"
FILTERED_PATH="${FILTERED_PATH:-${PROJECT_ROOT}/build/tmp/photon/chicago.jsonl}"
PHOTON_JAR="${PHOTON_JAR:-${PROJECT_ROOT}/build/tmp/photon/photon-${PHOTON_VERSION}.jar}"
DATA_DIR="${DATA_DIR:-${PROJECT_ROOT}/photon_data}"
JAVA_BIN="${JAVA_BIN:-java}"
ZSTD_BIN="${ZSTD_BIN:-zstd}"

mkdir -p "$(dirname "${DUMP_PATH}")" "${DATA_DIR}" "${PROJECT_ROOT}/build/tmp/photon"

if [ ! -f "${DUMP_PATH}" ]; then
  echo "Downloading USA dump ${DUMP_URL} -> ${DUMP_PATH}"
  curl -L --fail --retry 3 -o "${DUMP_PATH}" "${DUMP_URL}"
fi

if [ ! -f "${PHOTON_JAR}" ]; then
  echo "Downloading Photon ${PHOTON_VERSION} jar"
  curl -L --fail --retry 3 -o "${PHOTON_JAR}" \
    "https://github.com/komoot/photon/releases/download/${PHOTON_VERSION}/photon-${PHOTON_VERSION}.jar"
fi

if ! command -v "${ZSTD_BIN}" >/dev/null 2>&1; then
  echo "zstd not found; set ZSTD_BIN or install zstd." >&2
  exit 1
fi

echo "Filtering USA dump to Chicago bbox -> ${FILTERED_PATH}"
"${ZSTD_BIN}" -dc "${DUMP_PATH}" \
  | python3 "${PROJECT_ROOT}/scripts/filter_photon_dump.py" \
  > "${FILTERED_PATH}"

echo "Filtered JSONL size: $(du -h "${FILTERED_PATH}" | cut -f1)"

# Photon's embedded OpenSearch blocks indexing at the default flood-stage disk
# watermark. Pre-create the node config with disk thresholds disabled so the
# Chicago-only import can finish on a nearly full host disk.
rm -rf "${DATA_DIR}/photon_data"
mkdir -p "${DATA_DIR}/photon_data/node_1/config"
cat > "${DATA_DIR}/photon_data/node_1/config/opensearch.yml" <<'EOF'
# Chicago-only Photon embedded OpenSearch settings.
# Disable disk watermark blocks so the import can finish on a nearly full host disk.
cluster.routing.allocation.disk.threshold_enabled: false
cluster.routing.allocation.disk.watermark.low: 99%
cluster.routing.allocation.disk.watermark.high: 99%
cluster.routing.allocation.disk.watermark.flood_stage: 99%
EOF

echo "Importing filtered dump into ${DATA_DIR}/photon_data"
"${JAVA_BIN}" -jar "${PHOTON_JAR}" import \
  -import-file "${FILTERED_PATH}" \
  -data-dir "${DATA_DIR}" \
  -languages en

echo "Photon database size: $(du -sh "${DATA_DIR}/photon_data" | cut -f1)"
