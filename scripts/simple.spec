# PyInstaller spec for the simple Bikeshare History app (macOS + Windows).
#
# Run from the repo root:  pyinstaller --clean --noconfirm scripts/simple.spec
#
# - onedir (folder, then zipped by the build scripts) for faster startup and
#   fewer antivirus false positives.
# - macOS additionally produces a double-clickable .app. Both platforms run
#   windowed: the app opens its own native window (pywebview) and closing
#   that window quits the app.
# - The shrunk PMTiles archive is included when present at
#   app/data/simple/chicago_simple.pmtiles (committed; zoom 11-13 Chicago +
#   Evanston, built by scripts/build_simple_pmtiles.sh). Set BIKESHARE_WITH_MAP=0
#   (legacy DIVVY_WITH_MAP=0 also honored) to exclude it from a map-capable build.
# - The version is stamped into app/version.py by the build scripts before
#   this runs.
# - The pinned open-geocode `og` binary is bundled (fetched by
#   scripts/fetch_og.py) so downloaded city packs serve offline geocoding
#   without Java; the geocode pack manifest rides along as data.

import glob
import os
import sys

from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

# SPECPATH is the directory of this spec file (scripts/); the repo root is its parent.
REPO_ROOT = os.path.dirname(os.path.abspath(SPECPATH))

# Bundle every present station snapshot CSV (Divvy/Citi Bike/Capital Bikeshare)
# and the committed ZIP (ZCTA) boundary GeoJSON files alongside the
# templates/static trees.
station_csvs = sorted(glob.glob(os.path.join(REPO_ROOT, "app", "data", "*_stations.csv")))
zip_geojsons = sorted(
    glob.glob(os.path.join(REPO_ROOT, "app", "data", "zips", "*.geojson"))
)

datas = [
    (os.path.join(REPO_ROOT, "app", "templates"), "app/templates"),
    (os.path.join(REPO_ROOT, "app", "static"), "app/static"),
]
for csv_path in station_csvs:
    datas.append((csv_path, "app/data"))
for zip_path in zip_geojsons:
    datas.append((zip_path, "app/data/zips"))
geocode_manifest = os.path.join(REPO_ROOT, "app", "data", "geocode_manifest.json")
if os.path.isfile(geocode_manifest):
    datas.append((geocode_manifest, "app/data"))

# Bundle the pinned open-geocode binary for the offline geocoder. The build
# scripts fetch it via scripts/fetch_og.py; if missing, the app falls back to
# the public Photon geocoder.
og_dir = os.environ.get("OG_BIN_DIR", os.path.join(REPO_ROOT, "build", "tmp", "og-bin"))
og_name = "og.exe" if sys.platform == "win32" else "og"
og_binary = os.path.join(og_dir, og_name)
binaries = []
if os.path.isfile(og_binary):
    binaries.append((og_binary, "."))
else:
    print(f"WARNING: open-geocode binary not found at {og_binary}; offline geocoding will fall back to public Photon")

# pywebview injects JS bridge assets at runtime; the contrib hook only
# collects webview/lib (Windows DLLs), so gather the js/ payload here.
datas += collect_data_files("webview", subdir="js")

# Bundle every present simple-app tile archive (one per city). Missing files are
# skipped as before; BIKESHARE_WITH_MAP=0 force-excludes all of them.
with_map = (os.environ.get("BIKESHARE_WITH_MAP") or os.environ.get("DIVVY_WITH_MAP") or "1") != "0"
if with_map:
    for tiles in sorted(glob.glob(os.path.join(REPO_ROOT, "app", "data", "simple", "*_simple.pmtiles"))):
        datas.append((tiles, "app/data/simple"))

hiddenimports = [
    "app",
    "app.aliases",
    "app.cities",
    "app.cost",
    "app.db",
    "app.export",
    "app.geocoder",
    "app.geo",
    "app.ingest",
    "app.open_geocode",
    "app.pricing",
    "app.periods",
    "app.photon",
    "app.routes",
    "app.server",
    "app.simple",
    "app.version",
    "app.wizard",
    "app.zips",
    "parser",
    "parser.ride_parser",
    "webview",
]

a = Analysis(
    [os.path.join(REPO_ROOT, "app", "simple.py")],
    pathex=[REPO_ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest"],
    noarchive=False,
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BikeshareHistory",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # Windowed on every platform: the native window (pywebview) is the UI and
    # closing it quits the app, so no console window is needed anywhere.
    console=False,
    # Windows wants an .ico; macOS takes the bundle icon from BUNDLE below.
    icon=(
        os.path.join(REPO_ROOT, "assets", "bikeshare-icon.ico")
        if sys.platform == "win32"
        else None
    ),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BikeshareHistory",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="BikeshareHistory.app",
        # Explicit icon: some PyInstaller installs ship without the default
        # bundled icons, and a windowed BUNDLE requires one. Regenerate with
        # scripts/make_app_icon.py if missing.
        icon=os.path.join(REPO_ROOT, "assets", "bikeshare-icon.icns"),
        bundle_identifier="org.bikesharehistory.simple",
        info_plist={
            "CFBundleName": "BikeshareHistory",
            "CFBundleDisplayName": "Bikeshare History",
            "NSHighResolutionCapable": True,
        },
    )
