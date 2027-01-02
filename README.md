# bikeshare-history-parser

Parse, normalize, and review my bike-share ride history locally. Divvy
(Chicago), Citi Bike (New York City), and Capital Bikeshare (Washington, DC)
are all Lyft-operated portals serving the same ride-history page, so one
extension and parser cover all three; each city gets its own isolated workspace.

## Summary

1. **Browser extension** — a generic page-HTML ripper that expands bike-share ride cards and downloads the full page HTML.
2. **Parser** — `parser/ride_parser.py` extracts structured ride records from the downloaded HTML. The legacy `parser/divvy.py` CLI/CSV workflow has been retired.
3. **Local Flask app** — uploads extension HTML into a per-city SQLite database, manages station aliases, aggregates routes by frequency, supports route review/striking, quarantines import issues, models annual future-ride cost from `pricing.md` (per-city rate profiles for Divvy, Citi Bike, and Capital Bikeshare), and renders an offline map of stations/routes for the active city.

## Extension workflow

The `web-extension/` extension expands bike-share ride cards and downloads the full
ride-history HTML for the parser. Full instructions live in
[`web-extension/README.md`](web-extension/README.md).

Install in developer mode (Chrome 121+ / Firefox 121+ required — the MV3 manifest
declares both `background.service_worker` for Chrome and `background.scripts` for
Firefox):

- **Chrome:** `chrome://extensions` → enable **Developer mode** → **Load unpacked**
  → select the `web-extension/` folder (the folder, not a file inside it).
- **Firefox:** `about:debugging#/runtime/this-firefox` → **Load Temporary Add-on…**
  → pick any file in `web-extension/` (e.g. `manifest.json`). Temporary add-ons are
  removed when the browser restarts, so re-add after each restart.

To rip your data: sign in and open your ride history — the extension popup has
three city buttons (**Chicago** / Divvy, **New York City** / Citi Bike,
**Washington DC** / Capital Bikeshare) that open the matching portal — click the
extension's toolbar icon, and press **Rip All Rides** (Load All Rides → Ride
Details → Rip Page, automatically). The manual **Load All Rides**, **Ride
Details**, and **Rip Page** buttons remain available. Downloads are named
`<sanitized page title>-<timestamp>.html` and land in your Downloads folder.

## App usage

Install dependencies with the venv Python (the venv `pip` script is broken):

```bash
parser/venv/bin/python -m pip install -r requirements.txt
```

Run the local web app:

```bash
parser/venv/bin/python app/server.py
```

The SQLite database lives at `app/data/divvy.db` for Chicago (gitignored); NYC and DC use sibling `app/data/citibike.db` / `app/data/capitalbikeshare.db` files. A compact city switcher near the wizard bar selects the active workspace; uploads always target the active city workspace. The wizard has four steps:

- **Upload** — import HTML, show readiness counts (imports, ride cards needing fixes, station names needing locations) with links to Fix data/Explore, show recent imports, and explain complete/error/collapsed/duplicate handling in one dismissible first-run card.
- **Fix data** — one page with two queues: **Ride cards needing fixes** (preview, raw HTML snippet, Clean into ride/Fix into my ride history, Discard) and **Stations needing locations** (progress, bulk Resolve all remaining, per-row lookup, manual override, manual ZIP queue, and pin mapper; collapsed Adjust a located station list). Simple mode keeps the offline-pack download here; full mode shows local Photon status and a retry action. When neither queue has work, Fix shows one “Nothing to fix” state linking to Explore.
- **Explore** — a unified filter row above the map (route mode, endpoint picker, direction, period, trend, import dropdown), the offline map card, an optional single status strip when Fix still has work, and Rides/Routes/Aliases sub-tabs. Rides shows normalized rides only (raw station names plus alias badges, status/cleaned badges), filtered by upload and paginated at 200 rows. Routes shows unordered location pairs (aliases or unmapped stations) sorted by all-time frequency with endpoint filters, direction-specific ride counts, first/last seen, representative raw station names, and before/after frequency trends; pagination preserves filters. Aliases creates/edits custom names and maps multiple raw stations to one alias; clicking an alias or unmapped station opens a focused offline map dialog. Simple mode adds KML/GeoJSON exports here.
- **Cost** — **Annual ride cost prediction** driven by `pricing.md` with only two tiers (non-member single ride and annual member), using the active city's rate profile from `app/pricing.py`. One annual rate is built from the newest full calendar year, or by averaging up to two annualized years when a newer partial year has at least 45 coverage days (otherwise the newest two full years; with no full year, the newest partial year alone). Routes absent in a selected year contribute zero; struck routes remain excluded. Primary assumptions are membership (tier, editable fee, fee treatment), bike mix (observed mix, all classic, all e-bike), and e-bike parking fees (observed occurrence plus waiver); custom percentage, parking source/share, duration mode/fixed minutes, tax rate, classic free minutes, and reset to city defaults live under **More assumptions**. **Generate cost prediction** saves the assumptions, records a timestamp, and renders the basis summary, low-data alert (<21 selected days), totals, and active routes ranked by modeled annual cost; first visit shows assumptions without totals. The collapsed rate reference sits after the result. Projection basis/multiplier controls are retired and old stored keys are inert.
- **Alias mapping confirmation** — when mapping, reassigning, or unmapping a station would change struck routes, a confirmation dialog asks whether to migrate or discard those strike decisions before committing.

The offline map (inside Explore) shows alias stations, unmapped stations, routes, and ride-level start/end markers. It defaults to actual raw-station routes, with alias-centroid grouping selectable; endpoint filters use actual ride direction (`start`, `end`, `both`) and show direction-specific counts alongside combined frequency. Struck routes render grey/dashed. Map toolbar controls cover full screen, ride-data overlay, frequency-weighted lines, and activity heatmaps. Station locating lives in Fix data, where per-row lookups and manual overrides update every view without a full reload.

Patterns, Review, and the trend pivot date are hidden from the navigation for now — enabling and streamlining them is TBD. `/patterns` and `/review` stay reachable by direct URL.

Date/time values are stored as raw strings under the Chicago/Central US assumption; no timezone conversion or daylight-saving handling is performed. The app is local/single-user with no authentication.

## Offline map

The Explore map card is fully offline. It uses vendored MapLibre GL JS `5.0.0`, `pmtiles` `4.5.0`, and Protomaps theme assets under `app/static/vendor/map/`, with attribution “Protomaps © OpenStreetMap contributors”. Tiles come from the local Flask route `/map/tiles.pmtiles` (HTTP range support), backed by the active city's host-mounted PMTiles archive (Chicago `app/data/chicago.pmtiles`: Protomaps build `20261216.pmtiles`, Chicago bbox `-87.95,41.60,-87.30,42.15`, maxzoom 15, 75 MB; the original `20261127.pmtiles` pin is no longer hosted). The wider archive includes east lakefront tiles beyond `-87.50`: open-lake tile `z10/263/380` renders water, while south-lakefront `z10/263/381` and downtown `z10/262/380` include roads and landuse. Dense route lines use zoom-scaled opacity/width (route opacity 0.25 at zoom 10 rising to 0.65 at zoom 12), and the style background uses beige `#e2dfda` instead of grey. MapLibre error events update the visible map status; no temporary tile/zoom console logs remain. The Aliases sub-view reuses the same assets through `/aliases/map.json` and a focus dialog, loading map assets whenever tiles are available. Focus radii define viewport framing bounds; no radius circle is rendered.

Station coordinates resolve in this order:

1. Exact city station name → bundled station snapshot (`app/data/divvy_stations.csv`, `citibike_stations.csv`, or `capitalbikeshare_stations.csv`; committed).
2. Address-style raw string → local Photon `/structured` search, then `/api` free-text fallback with the active city's bounding box and country bias.
3. Failure → `unlocated` entry with a visible error, correctable through the Fix data lookup/override/pin forms.

Photon `1.3.0` runs as a Flask-managed subprocess bound to `127.0.0.1:2322` with the local database under `photon_data/photon_data`. Lookups start it lazily; Fix data shows its status and a Retry location service action in full mode. App exit also terminates it. No external map or geocoder requests are made at runtime in full mode; the packaged simple app serves downloaded offline packs locally and may call public Photon for free-text names the offline hybrid cannot resolve.

The host assets are gitignored and excluded from the container image. Rebuild them with:

```bash
scripts/build_pmtiles.sh   # writes app/data/chicago.pmtiles (75 MB)
scripts/build_photon_db.sh # downloads the pinned USA dump, filters Chicago places, imports Photon
parser/venv/bin/python scripts/backfill_price_items.py \
  --html "<local capture file>" # backfills price items/flags
```

`scripts/build_pmtiles.sh` needs the `pmtiles` CLI (go-pmtiles); set `PMTILES_BIN` if it is not on `PATH`. The CLI binary and source archive were removed during build-input cleanup, so reinstall `pmtiles` or restore it before a future PMTiles rebuild. `scripts/build_photon_db.sh` needs `zstd`, Java 21+, and roughly 5 GB of compressed dump storage plus scratch space for the filtered JSONL (1.6 GB) and Photon database (198 MB). Photon's embedded OpenSearch blocks indexing at the default flood-stage disk watermark; the script pre-creates `photon_data/photon_data/node_1/config/opensearch.yml` with disk thresholds disabled so the import can finish on a nearly full host disk.

For a local run, point Photon at the downloaded jar and host database:

```bash
PHOTON_JAR=build/tmp/photon/photon-1.3.0.jar \
PHOTON_DATA_DIR=photon_data \
parser/venv/bin/python app/server.py
```

## Containerized app

Build the image from the repo root. Docker needs `-f Containerfile`; Podman picks up `Containerfile` directly.

Docker:

```bash
docker build -f Containerfile -t bikeshare-history-parser .
docker run --rm -p 5050:5000 \
  -v "$PWD/app/data:/app/app/data" \
  -v "$PWD/photon_data:/photon_data" \
  bikeshare-history-parser
```

Podman:

```bash
podman build -t bikeshare-history-parser .
podman run --rm -p 5050:5000 \
  -v "$PWD/app/data:/app/app/data" \
  -v "$PWD/photon_data:/photon_data" \
  bikeshare-history-parser
```

Open `http://localhost:5050/`. The host port is 5050 because macOS Control Center already listens on port 5000. Mounting `app/data` persists `divvy.db` and `chicago.pmtiles`; mounting `photon_data` supplies the Chicago Photon database at `/photon_data`. Without these mounts the database is ephemeral inside the container and the map/Photon assets are unavailable. The image bundles Java 21 (`eclipse-temurin:21-jre`) and downloads the pinned `photon-1.3.0.jar` into `/opt/photon/photon.jar` at build time; runtime never fetches external assets. The container runs the Flask CLI on `0.0.0.0:5000` without debug/reloader.

### Compose

`compose.yaml` builds the same image and keeps `chicago.pmtiles` read-only while leaving `app/data` writable for SQLite and `photon_data` writable for Photon logs/locks/state:

```bash
podman compose -f compose.yaml up --build -d
podman compose -f compose.yaml down
```

Docker Compose works identically with `docker compose -f compose.yaml up --build -d`. The compose file mounts:

- `./app/data:/app/app/data` — writable app data (SQLite, uploads, aliases, settings, manual overrides)
- `./app/data/chicago.pmtiles:/app/app/data/chicago.pmtiles:ro` — read-only PMTiles file overlay
- `./photon_data:/photon_data` — writable Photon database/logs

The read-only PMTiles overlay is verified inside the container: `chicago.pmtiles` is not writable, `divvy.db` remains writable, and Photon logs stay writable.

## Tests

```bash
parser/venv/bin/python -m pytest tests
```

Committed fixtures cover complete, error, collapsed, missing-start, duplicate, route-frequency, endpoint-filter, strike, quarantine, price-breakdown parking/tax extraction, and pricing-model/cost-prediction-basis cases, using synthetic ride data only. Tests also cover route period trends against the configurable pivot, date-period trimming, representative raw station examples, and Poisson-scan frequency patterns (`tests/test_periods.py`). Mapping tests mock Photon subprocess/HTTP, use the committed `tests/fixtures/chicago_test.pmtiles` range fixture, and never contact external services.

## Sample data

Local, gitignored captures live under `data/`:

- The latest full-page capture after Rip All Rides — use for current parser/app verification.
- A point-in-time snapshot with the first rides expanded and the rest collapsed — exercises quarantine handling.
- Older single-card, double-card, and larger historical samples — parser regression inputs.
- `data/2025/double.json` is exploratory html-to-json output and is not consumed by the parser.
