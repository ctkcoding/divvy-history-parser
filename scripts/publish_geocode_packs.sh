#!/usr/bin/env bash
# Stage and optionally publish the offline geocode packs as GitHub Release assets.
#
# Run from the repo root:
#   scripts/publish_geocode_packs.sh            # verify + stage (dry run)
#   scripts/publish_geocode_packs.sh --publish  # create/update the release via gh
#
# Release tag and URLs come from app/data/geocode_manifest.json
# (geocode-data-v1). Pack files are read from app/data/geocode/ (built by
# scripts/build_geocode_packs.sh) and must match the committed manifest's
# SHA-256 and size. Staged assets land in build/tmp/geocode-release/<tag>/.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PUBLISH=0
for arg in "$@"; do
  case "$arg" in
    --publish) PUBLISH=1 ;;
    -h|--help)
      sed -n '2,14p' "$0"
      exit 0
      ;;
    *)
      echo "[publish] unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

PYTHON="${PYTHON:-python3}"
PACK_DIR="${PACK_OUT_DIR:-$ROOT/app/data/geocode}"
MANIFEST="$ROOT/app/data/geocode_manifest.json"
TAG="$("$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("release_tag", "geocode-data-v1"))' "$MANIFEST")"
STAGE="$ROOT/build/tmp/geocode-release/$TAG"

rm -rf "$STAGE"
mkdir -p "$STAGE"

"$PYTHON" - "$PACK_DIR" "$MANIFEST" "$STAGE" <<'PY'
import hashlib
import json
import shutil
import sys
from pathlib import Path

pack_dir, manifest_path, stage = map(Path, sys.argv[1:4])
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
tag = manifest.get("release_tag") or "geocode-data-v1"
packs = manifest.get("packs") or {}
sums = []
for city in ("chicago", "nyc", "dc"):
    entry = packs.get(city)
    if not isinstance(entry, dict):
        raise SystemExit(f"[publish] manifest is missing the {city} pack entry")
    source = pack_dir / entry["asset"]
    if not source.is_file():
        raise SystemExit(
            f"[publish] missing {source}; run scripts/build_geocode_packs.sh all first"
        )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != entry["sha256"]:
        raise SystemExit(
            f"[publish] {source} sha256 {digest} does not match manifest {entry['sha256']}"
        )
    if source.stat().st_size != entry["size"]:
        raise SystemExit(
            f"[publish] {source} size {source.stat().st_size} does not match manifest {entry['size']}"
        )
    destination = stage / entry["asset"]
    shutil.copy2(source, destination)
    sums.append(f"{digest}  {entry['asset']}")
    print(f"[publish] staged {entry['asset']} ({entry['size']} bytes)")

(stage / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
shutil.copy2(manifest_path, stage / "geocode_manifest.json")
notes = f"""# Offline geocode data ({tag})

City packs for Bikeshare History's Java-free offline geocoder, built from BBBike
city extracts (Chicago, NewYork, WashingtonDC) with `--tiger` using
open-geocode v{manifest.get("og_version", "1.1.1")} (Pack schema
{manifest.get("schema_version", 12)}).

| Asset | Size (bytes) | SHA-256 |
| --- | ---: | --- |
"""
for city in ("chicago", "nyc", "dc"):
    entry = packs[city]
    notes += f"| `{entry['asset']}` | {entry['size']} | `{entry['sha256']}` |\n"
notes += """
The app downloads these assets from this release, verifies the SHA-256 hash,
and serves them locally with `og serve` (no Java needed).

Attribution: engine open-geocode (Apache-2.0); map data © OpenStreetMap
contributors (ODbL 1.0); U.S. ranges from U.S. Census Bureau TIGER/Line.
"""
(stage / "RELEASE-NOTES.md").write_text(notes, encoding="utf-8")
PY

if [ "$PUBLISH" -ne 1 ]; then
  echo "[publish] dry run: release assets staged in $STAGE"
  echo "[publish] pass --publish to create/update the GitHub release with gh"
  exit 0
fi

if ! command -v gh >/dev/null 2>&1; then
  echo "[publish] gh CLI is required to publish the release" >&2
  exit 1
fi
if ! gh auth status >/dev/null 2>&1; then
  echo "[publish] gh is not authenticated; run gh auth login first" >&2
  exit 1
fi

ASSETS=(
  "$STAGE/chicago.ogp"
  "$STAGE/nyc.ogp"
  "$STAGE/dc.ogp"
  "$STAGE/SHA256SUMS"
  "$STAGE/geocode_manifest.json"
  "$STAGE/RELEASE-NOTES.md"
)

if gh release view "$TAG" >/dev/null 2>&1; then
  gh release upload "$TAG" "${ASSETS[@]}" --clobber
  echo "[publish] uploaded assets to existing release $TAG"
else
  gh release create "$TAG" "${ASSETS[@]}" \
    --title "Offline geocode data v1" \
    --notes-file "$STAGE/RELEASE-NOTES.md"
  echo "[publish] created release $TAG with offline geocode packs"
fi
