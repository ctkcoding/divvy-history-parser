# divvy-history-parser

Parse, normalize, and review my bike-share ride history locally. Divvy
(Chicago), Citi Bike (New York City), and Capital Bikeshare (Washington, DC)
are all Lyft-operated portals serving the same ride-history page, so one
extension and parser cover all three; each city gets its own isolated workspace.

## Summary

1. **Browser extension** — a generic page-HTML ripper that expands bike-share ride cards and downloads the full page HTML.
2. **Parser** — `parser/ride_parser.py` extracts structured ride records from the downloaded HTML. The legacy `parser/divvy.py` CLI/CSV workflow has been retired.
3. **Local Flask app** — uploads extension HTML into a per-city SQLite database, manages station aliases, aggregates routes by frequency, supports route review/striking, quarantines import issues, models annual future-ride cost from `pricing.md` (per-city rate profiles for Divvy, Citi Bike, and Capital Bikeshare), and renders an offline map of stations/routes for the active city.

## Extension workflow

The `web-extension/` extension expands Divvy ride cards and downloads the full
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

The SQLite database lives at `app/data/divvy.db` for Chicago (gitignored); NYC and DC use sibling `app/data/citibike.db` / `app/data/capitalbikeshare.db` files. The Upload page carries a city-system picker (default = the active city) and a compact city switcher near the wizard bar changes the active workspace. Upload the latest extension capture through the web UI and choose the matching system. The pages are:

- **Upload** — import HTML, show import counts, and explain complete/error/collapsed/duplicate handling.
- **Rides** — raw parsed ride data in two sections: normalized rides (raw station names plus alias badges, status/cleaned badges) and pending/discarded quarantine cards with status badges and counts. An upload dropdown filters both sections, and each section paginates at 200 rows independently.
- **Aliases** — create/edit custom names and map multiple raw stations to one alias; each station belongs to exactly one alias. Clicking an alias name or an unmapped station name opens a focused offline map dialog framed to include a 1-mile radius around an unmapped station, a 1/2-mile radius around an alias centroid, plus an extra 1/4-mile radius past the outlier station when a member is more than 1/2 mile from the centroid. The radii frame the viewport only; no literal circle is drawn.
- **Routes** — unordered location pairs (aliases or unmapped stations) sorted by all-time frequency, with endpoint filters for either endpoint type, direction-specific ride counts, first/last seen derived from ride start times in Chicago local time, and pagination at 200 routes per page. Route rows show frequency, first/last-seen metadata, and representative raw station names alongside alias names (capped at 3, ordered by frequency then name across both directions); unmapped endpoints keep their raw station name. Frequency trends compare normalized rides/year before vs after a configurable pivot date (set on the Routes page) using red shades for more before, green for more after, and grey/black for about even, ranked across distinct frequency levels. Date-period filters trim rides/seen dates to strictly before or on/after the pivot date while trend counts remain full before/after; trend filters select more before, more after, or about even, and pagination preserves all filters. The endpoint dropdown combines aliases and unmapped stations, ranked by trip count and showing trip/route counts.
- **Patterns** — statistical detection of unusually frequent route windows independent of the routes pivot date. Daily candidate windows (3, 7, 14, 30, 60, 90, 180, 365 days) are compared with each route’s long-term baseline rate using a Poisson scan statistic, with Benjamini-Hochberg FDR control across all candidates, minimum 5 rides per window, and an effect ratio of at least 1.5×. Adjacent significant windows of the same length are merged, the top 3 non-overlapping windows are ranked by Poisson log-likelihood, and global all-ride windows are shown alongside per-route results. Routes with fewer than 5 rides are skipped and counted; eligible routes paginate at 200 rows.
- **Review** — strike routes with reasons (undoable); unmapped-involved routes are included, and historical frequency remains visible. Paginated at 200 routes per page. Clicking a route’s location pair opens a focused offline map dialog showing alias centroid/member stations or unmapped station coordinates plus the route line (blue active, grey/dashed struck). Strike/undo actions preserve the current page and scroll back to the affected route row.
- **Issues** — review quarantined error/collapsed/missing/duplicate cards against parsed previews and raw HTML snippets; clean or discard them.
- **Cost** — annual future-ride cost model driven by `pricing.md` with only two tiers (non-member single ride and annual member), using the active city's rate profile from `app/pricing.py` (Divvy, Citi Bike, and Capital Bikeshare each carry their published per-minute rates, unlock fees, included ride time, member free window, e-bike fare caps, parking fees, and tax rules). The page renders a “How {city} prices rides” rate card alongside the settings. Settings cover membership fee (per-city default — $143.90 Chicago, $239 NYC, $120 DC — with include/exclude toggle), bike assumption (historical route mix, all classic, all e-bike, custom percentage), duration mode (historical average, fixed minutes, per-vehicle average), parking share source (per-city default — 18.75% observed for Chicago, 0% for NYC/DC — or the observed active-route rate), optional parking waiver, tax (Chicago's 15% e-bike-only transaction tax, DC's 6% sales tax on all rides, NYC's 0% default — all configurable), projection basis (all-time non-struck rides or on/after the configurable pivot date), projection multiplier, and the annual-member classic free window (60 minutes Chicago, 45 NYC/DC). Each city workspace keeps its own saved settings. Annual totals render directly after Settings. Active routes show projected rides/year, basis-aware bike mix and duration from active routes only, modeled per-ride cost, and modeled annual cost, ranked by modeled annual cost highest-first; totals cover upfront fee, ride fees, parking, tax, and annual total. Struck routes remain excluded, and the table paginates at 200 routes per page.
- **Map** — an offline Chicago map of alias stations, unmapped stations, routes, and ride-level start/end markers. It defaults to actual raw-station routes, with alias-centroid grouping selectable; endpoint filters use actual ride direction (`start`, `end`, `both`) and show direction-specific counts alongside combined frequency. Struck routes render grey/dashed. A Full screen control expands the canvas to fill the screen. Unlocated raw strings are listed with per-row Photon lookup and manual latitude/longitude override forms; a successful Photon lookup commits the coordinate immediately, removes the row, and refreshes the map in place without reloading the page.
- **Alias mapping confirmation** — when mapping, reassigning, or unmapping a station would change struck routes, a confirmation dialog asks whether to migrate or discard those strike decisions before committing.

Patterns, Review, and the trend pivot date are hidden from the navigation for now — enabling and streamlining them is TBD. `/patterns` and `/review` stay reachable by direct URL.

Date/time values are stored as raw strings under the Chicago/Central US assumption; no timezone conversion or daylight-saving handling is performed. The app is local/single-user with no authentication.

## Offline map

The map tab is fully offline. It uses vendored MapLibre GL JS `5.0.0`, `pmtiles` `4.5.0`, and Protomaps theme assets under `app/static/vendor/map/`, with attribution “Protomaps © OpenStreetMap contributors”. Tiles come from the local Flask route `/map/tiles/chicago.pmtiles` (HTTP range support), backed by the host-mounted `app/data/chicago.pmtiles` (Protomaps build `20261216.pmtiles`, Chicago bbox `-87.95,41.60,-87.30,42.15`, maxzoom 15, 75 MB; the original `20261127.pmtiles` pin is no longer hosted). The wider archive includes east lakefront tiles beyond `-87.50`: open-lake tile `z10/263/380` renders water, while south-lakefront `z10/263/381` and downtown `z10/262/380` include roads and landuse. Dense route lines use zoom-scaled opacity/width (route opacity 0.25 at zoom 10 rising to 0.65 at zoom 12), and the style background uses beige `#e2dfda` instead of grey. MapLibre error events update the visible map status; no temporary tile/zoom console logs remain. The Aliases tab reuses the same assets through `/aliases/map.json` and a focus dialog, loading map assets only when the Map backend toggle is enabled. Focus radii define viewport framing bounds; no radius circle is rendered.

Station coordinates resolve in this order:

1. Exact Divvy station name → bundled City of Chicago snapshot `app/data/divvy_stations.csv` (committed).
2. Address-style raw string → local Photon `/structured` search, then `/api` free-text fallback with a Chicago bounding box and country bias.
3. Failure → `unlocated` entry with a visible error, correctable through the manual override form.

Photon `1.3.0` runs as a Flask-managed subprocess bound to `127.0.0.1:2322` with a Chicago-only database under `photon_data/photon_data` (198 MB after the pinned USA dump import). Enable the backend through the Map tab toggle; disabling stops Photon. App exit also terminates it. No external map or geocoder requests are made at runtime.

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
docker build -f Containerfile -t divvy-history-parser .
docker run --rm -p 5050:5000 \
  -v "$PWD/app/data:/app/app/data" \
  -v "$PWD/photon_data:/photon_data" \
  divvy-history-parser
```

Podman:

```bash
podman build -t divvy-history-parser .
podman run --rm -p 5050:5000 \
  -v "$PWD/app/data:/app/app/data" \
  -v "$PWD/photon_data:/photon_data" \
  divvy-history-parser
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

Committed fixtures cover complete, error, collapsed, missing-start, duplicate, route-frequency, endpoint-filter, strike, quarantine, price-breakdown parking/tax extraction, and pricing-model/cost-projection cases, using synthetic ride data only. Tests also cover route period trends against the configurable pivot, date-period trimming, representative raw station examples, and Poisson-scan frequency patterns (`tests/test_periods.py`). Mapping tests mock Photon subprocess/HTTP, use the committed `tests/fixtures/chicago_test.pmtiles` range fixture, and never contact external services.

## Sample data

Local, gitignored captures live under `data/`:

- The latest full-page capture after Rip All Rides — use for current parser/app verification.
- A point-in-time snapshot with the first rides expanded and the rest collapsed — exercises quarantine handling.
- Older single-card, double-card, and larger historical samples — parser regression inputs.
- `data/2025/double.json` is exploratory html-to-json output and is not consumed by the parser.
