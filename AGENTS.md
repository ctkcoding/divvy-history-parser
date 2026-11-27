# AGENTS.md

## Project shape
- `web-extension/` is a standalone Chromium/Firefox page-HTML ripper. It only expands ride cards and downloads full page HTML; it does not parse or extract structured data.
- `parser/ride_parser.py` is the reusable parser module. Legacy `parser/divvy.py` CLI/CSV workflow has been retired; do not reintroduce CSV output.
- `app/` is a local Flask web app: `server.py` (routes/UI), `db.py` (SQLite schema), `ingest.py` (upload → parse → validate → import), `aliases.py`, `routes.py`, `cost.py`, and Jinja templates under `app/templates/`.
- `Containerfile` builds the app for Docker/Podman; `.dockerignore` excludes local captures, the venv, tests, and the DB.
- `tests/` contains pytest tests and committed fixtures. No CI or lint config exists.
- `specs.md` is the requirements roadmap; `implementation.md` is the plan/decision record; `plans/phase_*.md` records phase plans and post-implementation checks.
- The extension downloads the full page `outerHTML`; `parser/ride_parser.py` scans ride cards anywhere in the document, so wrapper-only fragments and full-page downloads both parse.
- `app/data/divvy.db` is the gitignored SQLite database.
- `data/` holds local, gitignored HTML captures. Latest valid capture: `data/2026/Ride history _ Divvy-1735000000000.html` (full-page after Rip All Rides). Point-in-time snapshot: `data/2026/divvy_rip_20240115.html` (first two rides expanded, remaining collapsed, Show More button present). Older parser samples: `data/2025/single.html`, `data/2025/double.html`, `data/2025/24_hist.html`. `data/2025/double.json` is exploratory html-to-json output; the parser reads HTML only.

## Commands
- Install dependencies with the venv Python: `parser/venv/bin/python -m pip install -r requirements.txt`. `parser/venv/bin/pip` is broken (its shebang and `pyvenv.cfg` point to `/Users/example/...`); use `parser/venv/bin/python -m pip`.
- Run tests from the repo root: `parser/venv/bin/python -m pytest tests`.
- Run the web app locally: `parser/venv/bin/python app/server.py`.
- Build the container: `docker build -f Containerfile -t divvy-history-parser .` (Docker requires `-f Containerfile`) or `podman build -t divvy-history-parser .`.
- Run the container with a persistent DB mount: `docker run --rm -p 5050:5000 -v "$PWD/app/data:/app/app/data" divvy-history-parser` (or `podman run`). Host port 5050 avoids macOS Control Center's port 5000 listener; browse `http://localhost:5050/`.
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
- Complete rides are normalized into SQLite; error, collapsed, missing-start/end, and duplicate cards are quarantined in `import_issues` rather than becoming blank rides.
- Issues can be cleaned into a ride with a `cleaned` flag or discarded while retaining the issue record. Duplicate issues cannot be cleaned.
- Aliases support multiple stations per name; `alias_stations.station_raw` is unique so each station belongs to exactly one alias.
- Routes are canonical unordered endpoint pairs; an endpoint is either an alias or an unmapped raw station. Alias endpoints sort numerically first, mixed pairs put the alias first, and station pairs sort alphabetically. Frequency combines both directions, and endpoint filters use actual ride direction (`start`, `end`, or `both` as the union of routes touching the alias or unmapped station at either endpoint); filtered views show direction-specific counts alongside combined frequency. Route decisions persist strikes/undo and struck routes are excluded from future-needs/cost views only.
- The routes endpoint dropdown combines aliases and unmapped stations, ranked by distinct trip count then route count, and displays trip/route counts. Routes, Review, and Cost paginate at 200 rows per page; endpoint filters reset to page 1.
- Mapping, reassigning, or unmapping a station that would change struck routes shows a pre-commit confirmation dialog; the user chooses to migrate strike decisions to the resulting route(s) or discard them. Multiple affected strikes collapsing into one route combine unique reasons.
- Ride date/time fields remain raw strings under the Chicago/Central US assumption; route first/last seen derive from parsed ride start times as ISO local timestamps (`YYYY-MM-DD HH:MM`) and are displayed as friendly local text. No timezone conversion or daylight-saving handling.
- Cost is a stub (“Under construction”) with no rate inputs, formulas, or assumptions.

## Fragile parser selectors
- `parser/ride_parser.py` prefers stable `data-testid` anchors (`DATA_TESTID_RIDE_OVERVIEW_CARD`, `DATA_TESTID_RIDE_DETAILS_CONTAINER`, `DATA_TESTID_RIDE_DETAILS_INFO`, `DATA_TESTID_RIDE_DETAILS_ERROR`) with styled-components class fallbacks (`Components__Wrapper`, `Components__Start`, `Components__End`, `Components__TextMuted`, `Components__Price*`). Hashes change when Divvy rebuilds the page; re-check selectors against a fresh download before debugging missing fields.
- Missing structures produce structured parse errors and quarantine issues, not crashes. No ongoing markup-version registry is maintained; `imports.markup_signature` is optional diagnostics only.
- Latest capture parses complete cards (one has a missing end station and is quarantined). `24_hist.html` parses complete, error, and collapsed; the point-in-time snapshot parses complete and collapsed.
