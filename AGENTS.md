# AGENTS.md

## Project shape
- `web-extension/` is a standalone Chromium/Firefox page-HTML ripper. It only expands ride cards and downloads full page HTML; it does not parse or extract structured data.
- `parser/ride_parser.py` is the reusable parser module. Legacy `parser/divvy.py` CLI/CSV workflow has been retired; do not reintroduce CSV output.
- `app/` is a local Flask web app: `server.py` (routes/UI), `db.py` (SQLite schema), `ingest.py` (upload → parse → validate → import), `aliases.py`, `routes.py`, `cost.py`, `geo.py` (station coordinates/map JSON), `photon.py` (self-hosted Photon lifecycle/proxy), and Jinja templates under `app/templates/`.
- `app/templates/map.html` renders the offline map tab; `app/static/map.js` loads MapLibre/PMTiles locally, draws markers/routes, and handles address lookup. Vendored pinned assets live under `app/static/vendor/map/`.
- `Containerfile` builds the app for Docker/Podman; `.dockerignore` excludes local captures, the venv, tests, and the DB.
- `tests/` contains pytest tests and committed fixtures. No CI or lint config exists.
- `specs.md` is the requirements roadmap; `implementation.md` is the plan/decision record; `plans/phase_*.md` records phase plans and post-implementation checks.
- The extension downloads the full page `outerHTML`; `parser/ride_parser.py` scans ride cards anywhere in the document, so wrapper-only fragments and full-page downloads both parse.
- `app/data/divvy.db` is the gitignored SQLite database. `app/data/divvy_stations.csv` is the committed City of Chicago Divvy station snapshot. `app/data/chicago.pmtiles` is the gitignored host-mounted PMTiles asset; `photon_data/` holds the gitignored host-mounted Chicago-only Photon database.
- `scripts/build_pmtiles.sh` rebuilds `app/data/chicago.pmtiles` from the pinned Protomaps build; `scripts/build_photon_db.sh` downloads the pinned USA dump, filters Chicago places, and imports them into `photon_data/photon_data`.
- `data/` holds local, gitignored HTML captures. Latest valid capture: `data/2026/Ride history _ Divvy-1735000000000.html` (full-page after Rip All Rides). Point-in-time snapshot: `data/2026/divvy_rip_20240115.html` (first two rides expanded, remaining collapsed, Show More button present). Older parser samples: `data/2025/single.html`, `data/2025/double.html`, `data/2025/24_hist.html`. `data/2025/double.json` is exploratory html-to-json output; the parser reads HTML only.

## Commands
- Install dependencies with the venv Python: `parser/venv/bin/python -m pip install -r requirements.txt`. `parser/venv/bin/pip` is broken (its shebang and `pyvenv.cfg` point to `/Users/example/...`); use `parser/venv/bin/python -m pip`.
- Run tests from the repo root: `parser/venv/bin/python -m pytest tests`.
- Run the web app locally: `parser/venv/bin/python app/server.py`. To use the map backend locally, set `PHOTON_JAR=build/tmp/photon/photon-1.3.0.jar` and `PHOTON_DATA_DIR=photon_data`; the container defaults are `/opt/photon/photon.jar` and `/photon_data`.
- Build the container: `docker build -f Containerfile -t divvy-history-parser .` (Docker requires `-f Containerfile`) or `podman build -t divvy-history-parser .`.
- Run the container with persistent DB/map mounts: `docker run --rm -p 5050:5000 -v "$PWD/app/data:/app/app/data" -v "$PWD/photon_data:/photon_data" divvy-history-parser` (or `podman run`). Host port 5050 avoids macOS Control Center's port 5000 listener; browse `http://localhost:5050/`. The image bundles Java 21 and the pinned Photon jar; `app/data` supplies SQLite/PMTiles and `photon_data` supplies the geocoder database.
- Run through Compose: `podman compose -f compose.yaml up --build -d` and `podman compose -f compose.yaml down` (Docker Compose works identically). `compose.yaml` mounts `app/data` writable, overlays `app/data/chicago.pmtiles` read-only, and mounts `photon_data` writable for Photon logs/locks/state.
- Rebuild host map assets: `scripts/build_pmtiles.sh` (writes `app/data/chicago.pmtiles`, 72 MB) and `scripts/build_photon_db.sh` (needs `zstd`, Java 21+, about 5 GB compressed dump storage; filtered JSONL 1.6 GB, Photon DB 198 MB). The Photon script disables embedded OpenSearch disk watermark blocks via a pre-created node config.
- Verification is automated via pytest plus manual app checks against `data/2026/Ride history _ Divvy-1735000000000.html` and sample captures.
- `parser/venv/bin/python` works; no standalone parser CLI remains.

## Extension workflow
- Load unpacked from `web-extension/` in Chrome (`chrome://extensions`) or as a temporary add-on in Firefox (`about:debugging`).
- To capture usable data: click **Rip All Rides** (Load All Rides → Ride Details → Rip Page automatically). Manual **Load All Rides**, **Ride Details**, and **Rip Page** buttons remain available. Downloads are named `<sanitized page title>-<timestamp>.html`.
- `manifest.json` is MV3 with both `background.scripts` (Firefox 121+) and `background.service_worker` (Chrome 121+). Chrome ignores scripts; Firefox uses scripts. Chrome downloads HTML through `offscreen.html`/`offscreen.js` because MV3 service workers cannot call `URL.createObjectURL`; Firefox downloads from its background page. Firefox logs a warning for the Chrome-only `offscreen` permission but still loads.
- `background.js` uses `api = browser || chrome` at top level, and injected functions now consistently use `extApi = browser || chrome` rather than calling `chrome.runtime.sendMessage` directly.
- `web-extension/web-ext-artifacts/page-html-ripper-1.0.xpi` is a stale packaged artifact, not source; rebuild it after manifest/background changes if distributing a Firefox package.

## App architecture and behavior
- Uploads are capped at 20 MB with basic HTML validation; same-HTML re-imports are rejected/no-op.
- The Rides tab (`/rides`) shows raw parsed fields in two sections: normalized rides (raw station names plus alias badges, status/cleaned badges) and pending/discarded quarantine cards with status badges and counts. An upload dropdown filters both sections; each section paginates at 200 rows independently (`page`/`issue_page`), and normalized rides sort newest ride date first.
- Complete rides are normalized into SQLite; error, collapsed, missing-start/end, and duplicate cards are quarantined in `import_issues` rather than becoming blank rides.
- Issues can be cleaned into a ride with a `cleaned` flag or discarded while retaining the issue record. Duplicate issues cannot be cleaned.
- Aliases support multiple stations per name; `alias_stations.station_raw` is unique so each station belongs to exactly one alias.
- Routes are canonical unordered endpoint pairs; an endpoint is either an alias or an unmapped raw station. Alias endpoints sort numerically first, mixed pairs put the alias first, and station pairs sort alphabetically. Frequency combines both directions, and endpoint filters use actual ride direction (`start`, `end`, or `both` as the union of routes touching the alias or unmapped station at either endpoint); filtered views show direction-specific counts alongside combined frequency. Route decisions persist strikes/undo and struck routes are excluded from future-needs/cost views only.
- The routes endpoint dropdown combines aliases and unmapped stations, ranked by distinct trip count then route count, and displays trip/route counts. Routes, Review, and Cost paginate at 200 rows per page; endpoint filters reset to page 1.
- Mapping, reassigning, or unmapping a station that would change struck routes shows a pre-commit confirmation dialog; the user chooses to migrate strike decisions to the resulting route(s) or discard them. Multiple affected strikes collapsing into one route combine unique reasons.
- Ride date/time fields remain raw strings under the Chicago/Central US assumption; route first/last seen derive from parsed ride start times as ISO local timestamps (`YYYY-MM-DD HH:MM`) and are displayed as friendly local text. No timezone conversion or daylight-saving handling.
- Cost is a stub (“Under construction”) with no rate inputs, formulas, or assumptions.
- The Map tab is fully offline: vendored MapLibre GL JS `5.0.0`, `pmtiles` `4.5.0`, and Protomaps theme assets; tiles served locally from `app/data/chicago.pmtiles` through `/map/tiles/chicago.pmtiles` (HTTP range support); attribution “Protomaps © OpenStreetMap contributors”.
- Coordinates resolve exact Divvy snapshot → Photon `/structured` for address-style strings → Photon `/api` Chicago-biased free-text fallback → `unlocated`; manual overrides are never overwritten by snapshot sync or geocoding.
- `station_locations.source` is one of `divvy_snapshot`, `photon`, `manual`, or `unlocated` (CHECK constraint). `app_settings` stores `map_enabled` (`0`/`1`).
- Map route JSON (`geo.route_map_data`) includes alias/unmapped endpoint coordinates, alias centroids, ride-level start/end coordinates, direction-specific counts for endpoint filters, struck flags/reasons, and unlocated entries. Map markers/lines use ride-level points; struck routes render grey/dashed. `route_mode` selects alias-endpoint routes (centroid lines, alias/unmapped endpoint options) or raw-station routes (`routes.get_station_routes`, actual station-coordinate lines, raw-station endpoint options); raw-station routes inherit struck/reason from their alias route pair, and ride markers always use actual start/end stations.
- Photon runs only on `127.0.0.1:2322` as a Flask-managed subprocess with a lock guarding duplicate processes. Enabling the Map toggle starts it; disabling stops it; app exit terminates it. Startup verifies `/status` and cleans up unhealthy processes.
- No external map or geocoder requests occur at runtime. Tests mock Photon HTTP/subprocess and use the committed PMTiles fixture.

## Fragile parser selectors
- `parser/ride_parser.py` prefers stable `data-testid` anchors (`DATA_TESTID_RIDE_OVERVIEW_CARD`, `DATA_TESTID_RIDE_DETAILS_CONTAINER`, `DATA_TESTID_RIDE_DETAILS_INFO`, `DATA_TESTID_RIDE_DETAILS_ERROR`) with styled-components class fallbacks (`Components__Wrapper`, `Components__Start`, `Components__End`, `Components__TextMuted`, `Components__Price*`). Hashes change when Divvy rebuilds the page; re-check selectors against a fresh download before debugging missing fields.
- Missing structures produce structured parse errors and quarantine issues, not crashes. No ongoing markup-version registry is maintained; `imports.markup_signature` is optional diagnostics only.
- Latest capture parses complete cards (one has a missing end station and is quarantined). `24_hist.html` parses complete, error, and collapsed; the point-in-time snapshot parses complete and collapsed.

## Fragile map assets
- Vendored versions are pinned: MapLibre GL JS `5.0.0`, `pmtiles` `4.5.0`, Protomaps themes `4.5.0`, PMTiles build `20261127.pmtiles`, Photon `1.3.0`, USA dump `photon-dump-usa-1.0-latest.jsonl.zst`.
- `app/static/vendor/map/style.json` is rewritten for local assets: glyphs at `/static/vendor/map/fonts/{fontstack}/{range}.pbf`, sprite at `/static/vendor/map/sprites/light`, and source URL replaced client-side with `pmtiles://<origin>/map/tiles/chicago.pmtiles`. Font ranges `0-255`/`256-511` exist only for `Noto Sans Regular`/`Italic`.
- `app/data/chicago.pmtiles` and `photon_data/` are host-mounted and gitignored; `.dockerignore` excludes them and `build/`. The committed `app/data/divvy_stations.csv` is copied into the image.
- The Photon dump is concatenated JSONL (`NominatimDumpFile`, `CountryInfo`, `Place` records whose `content` holds place objects with `centroid`, `bbox`, `geometry`). `scripts/filter_photon_dump.py` preserves header/country records and keeps only intersecting place objects.
- Photon `-data-dir` is the parent directory; the embedded database must exist at `<data-dir>/photon_data`. Actual sizes: Chicago PMTiles 72 MB; filtered Chicago JSONL 1.6 GB (685,679 records / 685,844 places); imported Photon DB 198 MB (685,677 documents).
- Photon's embedded OpenSearch defaults block indexing at the flood-stage disk watermark. `scripts/build_photon_db.sh` pre-creates `photon_data/photon_data/node_1/config/opensearch.yml` with `cluster.routing.allocation.disk.threshold_enabled: false` (watermarks at 99%) before import; without it the import fails on a nearly full disk.
