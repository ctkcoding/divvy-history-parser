#!/usr/bin/env bash
# Build the macOS simple app artifact (BikeshareHistory.app + zip).
#
# Run from the repo root:
#   scripts/build_simple_macos.sh [--skip-tests] [--version 1.2.3]
#
# Steps: install deps -> fetch pinned og binary -> pytest (unless --skip-tests)
# -> stamp version -> PyInstaller onedir/.app -> ad-hoc codesign -> artifact
# smoke test -> dist-zips/BikeshareHistory-<version>-macOS.zip (app + README + extension).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
SKIP_TESTS=0
VERSION="0.0.0-dev+$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"

while [ $# -gt 0 ]; do
  case "$1" in
    --skip-tests) SKIP_TESTS=1 ;;
    --version) VERSION="${2:?missing version after --version}"; shift ;;
    *) echo "unknown argument: $1" >&2; exit 1 ;;
  esac
  shift
done

"$PYTHON" -m pip install -r requirements.txt -r build-requirements.txt -r simple-requirements.txt

# Pinned open-geocode binary for offline location packs (bundled by simple.spec).
"$PYTHON" scripts/fetch_og.py

if [ "$SKIP_TESTS" -eq 0 ]; then
  "$PYTHON" -m pytest tests
fi

# Stamp the version into app/version.py; restore the file afterwards so the
# checkout stays clean.
VERSION_FILE="$ROOT/app/version.py"
cp "$VERSION_FILE" "$VERSION_FILE.bak"
restore_version() { mv "$VERSION_FILE.bak" "$VERSION_FILE"; }
trap restore_version EXIT
"$PYTHON" - "$VERSION" <<'PY'
import pathlib
import re
import sys

path = pathlib.Path("app/version.py")
path.write_text(
    re.sub(
        r'__version__ = ".*?"',
        f'__version__ = "{sys.argv[1]}"',
        path.read_text(),
        count=1,
    )
)
PY

"$PYTHON" -m PyInstaller --clean --noconfirm scripts/simple.spec

APP="$ROOT/dist/BikeshareHistory.app"
if [ ! -d "$APP" ]; then
  echo "expected macOS bundle at $APP" >&2
  exit 1
fi
# Ad-hoc sign so Gatekeeper right-click-to-open behavior is deterministic.
codesign --force --sign - "$APP" || true

# The committed zoom 11-13 tile archive should ride along in the bundle;
# BIKESHARE_WITH_MAP=0 (or a missing artifact) ships without the offline map.
SMOKE_ARGS=(--exe "$APP/Contents/MacOS/BikeshareHistory" --version "$VERSION" --no-browser)
if [ "${BIKESHARE_WITH_MAP:-${DIVVY_WITH_MAP:-1}}" = "0" ]; then
  echo "BIKESHARE_WITH_MAP=0: building without bundled map tiles."
  SMOKE_ARGS+=(--no-tiles)
elif [ ! -f "$ROOT/app/data/simple/chicago_simple.pmtiles" ]; then
  echo "WARNING: app/data/simple/chicago_simple.pmtiles is missing; rebuild it" \
    "with scripts/build_simple_pmtiles.sh. This zip ships without the offline map." >&2
  SMOKE_ARGS+=(--no-tiles)
fi

"$PYTHON" scripts/smoke_simple.py "${SMOKE_ARGS[@]}"

STAGE="$ROOT/build/tmp/package-macos"
rm -rf "$STAGE"
mkdir -p "$STAGE/BikeshareHistory-macOS"
cp -R "$APP" "$STAGE/BikeshareHistory-macOS/"
cp "$ROOT/README-START-HERE.md" "$STAGE/BikeshareHistory-macOS/"
cp -R "$ROOT/web-extension" "$STAGE/BikeshareHistory-macOS/browser-extension"
mkdir -p "$ROOT/dist-zips"
rm -f "$ROOT/dist-zips/BikeshareHistory-${VERSION}-macOS.zip"
(cd "$STAGE" && zip -qry "$ROOT/dist-zips/BikeshareHistory-${VERSION}-macOS.zip" BikeshareHistory-macOS)

echo "Built dist-zips/BikeshareHistory-${VERSION}-macOS.zip"
