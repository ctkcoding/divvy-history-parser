#!/usr/bin/env bash
# Build open-geocode city packs for the simple app's offline geocoder.
#
# Run from the repo root:
#   scripts/build_geocode_packs.sh [city|all]
#
# Pinned inputs:
#   - open-geocode v1.1.1 (Pack schema 12) fetched by scripts/fetch_og.py
#   - BBBike city extracts (Chicago, NewYork, WashingtonDC)
#
# Output: app/data/geocode/<city>.ogp (gitignored), plus a printed
# size/sha256 manifest. Env overrides: OG_BUILD_BIN, PBF_DIR, PACK_WORK_DIR,
# PACK_OUT_DIR, FORCE=1.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CITY="${1:-all}"
PYTHON="${PYTHON:-python3}"
WORK_DIR="${PACK_WORK_DIR:-$ROOT/build/tmp/og}"
PBF_DIR="${PBF_DIR:-$WORK_DIR/pbf}"
OUT_DIR="${PACK_OUT_DIR:-$ROOT/app/data/geocode}"
FORCE="${FORCE:-0}"

case "$(uname -s)" in
  Darwin) DEFAULT_BUILD_BIN="$ROOT/build/tmp/og-bin/open-geocode" ;;
  *) DEFAULT_BUILD_BIN="$ROOT/build/tmp/og-bin/open-geocode" ;;
esac
BUILD_BIN="${OG_BUILD_BIN:-$DEFAULT_BUILD_BIN}"

if [ ! -x "$BUILD_BIN" ]; then
  echo "[packs] fetching pinned open-geocode v1.1.1 binary"
  "$PYTHON" scripts/fetch_og.py
fi
if [ ! -x "$BUILD_BIN" ]; then
  echo "[packs] build binary not found: $BUILD_BIN" >&2
  exit 1
fi
if ! "$BUILD_BIN" --version | grep -q "1.1.1"; then
  echo "[packs] expected open-geocode 1.1.1, got: $("$BUILD_BIN" --version)" >&2
  exit 1
fi

pbf_url() {
  case "$1" in
    chicago) echo "https://download.bbbike.org/osm/bbbike/Chicago/Chicago.osm.pbf" ;;
    nyc) echo "https://download.bbbike.org/osm/bbbike/NewYork/NewYork.osm.pbf" ;;
    dc) echo "https://download.bbbike.org/osm/bbbike/WashingtonDC/WashingtonDC.osm.pbf" ;;
    *) echo "unknown city: $1" >&2; exit 1 ;;
  esac
}

if [ "$CITY" = "all" ]; then
  CITIES=(chicago nyc dc)
else
  CITIES=("$CITY")
fi

mkdir -p "$PBF_DIR" "$OUT_DIR" "$WORK_DIR/packs"

for city in "${CITIES[@]}"; do
  pbf="$PBF_DIR/$city.osm.pbf"
  if [ ! -s "$pbf" ]; then
    echo "[packs] downloading $city extract"
    curl -fL --retry 3 --retry-delay 2 -m 900 -o "$pbf" "$(pbf_url "$city")"
  fi
  pack_dir="$WORK_DIR/packs/$city"
  pack_file="$(ls -t "$pack_dir"/generations/*/pack.ogp 2>/dev/null | head -n1 || true)"
  if [ "$FORCE" = "1" ] || [ -z "$pack_file" ]; then
    echo "[packs] building $city pack (--tiger)"
    attempt=0
    while true; do
      args=("$BUILD_BIN" pack build --input "$pbf" --pack "$pack_dir" --tiger)
      if [ "$attempt" -gt 0 ]; then
        args+=(--resume)
      fi
      if "${args[@]}" > "$WORK_DIR/build-$city.log" 2>&1; then
        break
      fi
      attempt=$((attempt + 1))
      if [ "$attempt" -ge 3 ]; then
        echo "[packs] $city build failed; see $WORK_DIR/build-$city.log" >&2
        tail -5 "$WORK_DIR/build-$city.log" >&2
        exit 1
      fi
      echo "[packs] $city build attempt failed; retrying with --resume"
      sleep 2
    done
    pack_file="$(ls -t "$pack_dir"/generations/*/pack.ogp 2>/dev/null | head -n1 || true)"
  fi
  if [ -z "$pack_file" ]; then
    echo "[packs] no pack.ogp produced for $city" >&2
    exit 1
  fi
  cp "$pack_file" "$OUT_DIR/$city.ogp"
  "$BUILD_BIN" pack verify --pack "$OUT_DIR/$city.ogp" >/dev/null
  size="$(wc -c < "$OUT_DIR/$city.ogp" | tr -d ' ')"
  sha="$(shasum -a 256 "$OUT_DIR/$city.ogp" | awk '{print $1}')"
  printf '[packs] %s: %s bytes sha256=%s\n' "$city" "$size" "$sha"
done

"$PYTHON" - "$OUT_DIR" "$ROOT/app/data/geocode_manifest.json" <<'PY'
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path

out = Path(sys.argv[1])
manifest_path = Path(sys.argv[2])
sources = {
    "chicago": "https://download.bbbike.org/osm/bbbike/Chicago/Chicago.osm.pbf",
    "nyc": "https://download.bbbike.org/osm/bbbike/NewYork/NewYork.osm.pbf",
    "dc": "https://download.bbbike.org/osm/bbbike/WashingtonDC/WashingtonDC.osm.pbf",
}
repo = "https://github.com/ctkcoding/bikeshare-history-parser"
release = "geocode-data-v1"
packs = {}
for city in ("chicago", "nyc", "dc"):
    path = out / f"{city}.ogp"
    if not path.is_file():
        continue
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    packs[city] = {
        "asset": f"{city}.ogp",
        "url": f"{repo}/releases/download/{release}/{city}.ogp",
        "sha256": digest,
        "size": path.stat().st_size,
        "source": sources[city],
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }
manifest = {
    "release_tag": release,
    "og_version": "1.1.1",
    "schema_version": 12,
    "attribution": {
        "engine": "open-geocode (Apache-2.0)",
        "data": "© OpenStreetMap contributors (ODbL 1.0)",
        "us_ranges": "U.S. Census Bureau TIGER/Line",
    },
    "packs": packs,
}
manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(json.dumps(manifest, indent=2))
PY
