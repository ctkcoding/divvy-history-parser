# Implementation Plan

## Scope and authority

`specs.md` describes two parts: a Divvy-specific browser extension and a local app with a web UI. Where `specs.md` conflicts with `README.md` or the current code, **`specs.md` wins**, with one user-directed exception: the extension remains the existing full-HTML ripper with card expansion, and all extraction/normalization happens in the app. The existing CLI parser and CSV workflow are legacy; per user decision they are dropped once the web UI exists and are not part of the target architecture.

## Sources reviewed

- `specs.md` — requirements/roadmap.
- `README.md` — current usage and commands.
- `parser/ride_parser.py` — reusable parser module (legacy `parser/divvy.py` CLI/CSV retired).
- `web-extension/manifest.json`, `background.js`, `content.js`, `popup.html`, `popup.js`, `offscreen.html`, `offscreen.js`, `README.md`.
- The latest full-page capture from the extension after Rip All Rides (gitignored).
- A point-in-time snapshot of the Divvy page when the extension was built: first rides expanded, remaining collapsed, Show More button present (gitignored).
- Older local single-card, double-card, and multi-card sample captures (gitignored).
- `.gitignore`, `parser/venv/pyvenv.cfg`.

## What exists today

### Browser extension
- Generic "Page-HTML-Ripper". **This remains the intended extension design** per user direction: it expands ride cards and downloads full HTML; it does not parse or extract ride data.
- Popup actions:
  - **Rip All Rides** runs Load All Rides → Ride Details → Rip Page automatically.
  - **Load All Rides** repeatedly clicks `button[data-testid="DATA_TESTID_SHOW_MORE"]` until it disappears or is disabled.
  - **Ride Details** clicks every `button[data-testid="core-ui-icon-button"]` to expand ride cards, then cleans up overlays/scroll locks.
  - **Rip Page** injects `content.js`, which sends the page HTML to the background script; the background downloads `<sanitized-title>-<timestamp>.html`.
- Manifest is MV3 with both `background.scripts` (Firefox 121+) and `background.service_worker` (Chrome 121+); Chrome ignores scripts, Firefox uses scripts. Chrome downloads through `offscreen.html`/`offscreen.js` because MV3 service workers cannot call `URL.createObjectURL`; Firefox downloads from its background page.
- `background.js` uses `api = browser || chrome` for extension APIs, and injected functions use `extApi = browser || chrome`.

### Parser and app
- `parser/ride_parser.py` scans ride cards anywhere in the document, preferring `data-testid` anchors with styled-components class fallbacks; returns structured records with raw date/times/stations, duration, price total and price-breakdown line items (`price_items`, `has_parking_fee`, `free_ebike_program`), bike ID/type, details status, and raw card snippets for quarantine.
- The legacy `parser/divvy.py` CLI/CSV path is retired; no standalone parser CLI remains.
- `app/` is a Flask web app: `server.py` (routes/UI), `db.py` (SQLite schema), `ingest.py` (upload → parse → validate → import), `aliases.py`, `routes.py`, `periods.py` (Poisson-scan frequency windows), `cost.py`, `pricing.py`, `geo.py`, `photon.py`, Jinja templates (`upload.html`, `aliases.html`, `routes.html`, `review.html`, `issues.html`, `cost.html`, `map.html`, `rides.html`, `patterns.html`), and `app/static/` (including offline `map.js`, `style.css`).
- `README.md` describes the web app workflow and commands; legacy CLI/CSV instructions are removed.

### Sample data (local, gitignored)
- Latest full-page capture from the extension after Rip All Rides: the primary current input. Parses its complete cards (one missing end station quarantined).
- Point-in-time snapshot of the Divvy page when the extension was built; first rides expanded, remaining collapsed, Show More button present. Mostly collapsed cards.
- Single-card sample: one complete, expanded ride.
- Double-card sample: two complete, expanded rides.
- Larger historical sample with a mix of card states:
  - Complete cards with expanded details (`DATA_TESTID_RIDE_DETAILS_INFO`).
  - Cards showing `DATA_TESTID_RIDE_DETAILS_ERROR` ("Something went wrong, please try again later.").
  - Cards with no details container (collapsed / not expanded).
- Parsed fields include:
  - Price summary (`Price: $0.00`) and price breakdown line items/total.
  - Duration (`Duration: 7 min`).
  - Bike ID and bike type from image `src` (`divvy_bike_classic_v2`, `divvy_bike_cosmo`).
  - `DATA_TESTID_RIDE_DETAILS_ERROR` and collapsed state (`aria-label="Expand for more details"` / chevron-right).
- `data/2025/double.json` is exploratory `html-to-json` output; it is not consumed by the parser.

### Environment
- `parser/venv` exists; dependencies are listed in `requirements.txt` and installed with `parser/venv/bin/python -m pip install -r requirements.txt`.
- The venv's `pip` wrapper is broken (shebang and `pyvenv.cfg` point at a stale absolute path); `parser/venv/bin/python` works, and `parser/venv/bin/python -m pip` can install packages.
- `tests/` contains pytest tests and committed fixtures; no CI or lint config exists.
- `data/`, `output.csv`, `parser/venv/`, `/web-extension/web-ext-artifacts/*`, `app/data/divvy.db`, `app/data/chicago.pmtiles`, `photon_data/`, and `build/` are gitignored.

## Requirements from `specs.md`

1. **Browser extension**: extract ride-history data from the Divvy website. **User decision:** the existing full-HTML ripper fulfills this by expanding cards and capturing the page HTML; no structured extraction happens in the extension. The app performs all parsing/normalization.
2. **App with web UI**:
   - Upload the file output by the extension.
   - Clean and normalize uploaded ride data into a **db file**.
   - Define custom names for start/stop locations (home, work, beach, etc.).
   - Each custom name may contain multiple stations near one real-world landmark.
   - Auto-collect routes into a list by shared start and/or end point using custom names or unmapped raw locations, ordered by frequency.
   - Provide a review page to strike routes from future needs, with reasons such as no longer needed or preferring to walk.
   - Provide an annual future-ride cost calculation; `pricing.md` supplies the rate rules.

## Differences and specs overrides

| # | Existing code / README | `specs.md` requirement | Resolution |
|---|---|---|---|
| 1 | Extension is a generic any-page HTML ripper. | Extension extracts Divvy ride-history data. | **User decision overrides specs item 1.** Keep the existing HTML ripper (Load All Rides → Ride Details → Rip Page); do not add Divvy-specific parsing, page detection, or structured extraction. The app owns all processing after the full HTML is ripped. |
| 2 | Extension downloads full-page HTML; README says parser input must be a stripped wrapper fragment. | App uploads "the file output by the extension". | **Specs overrides README.** Accept full-page extension HTML. The parser scans wrapper cards anywhere in the document; wrapper-only fragments remain supported as legacy input. |
| 3 | Manual CLI invocation with a file path. | Web UI upload of extension output. | **Specs overrides.** Upload becomes the only ingestion path; legacy CLI is dropped per user decision. |
| 4 | Output is CSV (`output.csv`) in the current directory. | Normalize into a db file. | **Specs overrides.** DB becomes canonical storage; CSV is dropped per user decision. |
| 5 | No web UI, app, or persistence layer. | App or scripts with a web UI. | **Specs overrides.** Build a local web app around the parser and DB. |
| 6 | README TODO: "tool for mapping meaning of stations"; parser stores raw station strings only. | Custom location names with multiple stations per name. | **Specs overrides the TODO.** Build alias + station mapping; one station belongs to exactly one alias, and an alias may contain many stations. |
| 7 | No route concept. | Auto-collect routes by shared start/end custom names, by frequency. | **Specs adds.** User decision: a route is an unordered endpoint pair (alias or unmapped raw station) regardless of direction; frequency is all-time; endpoint-filter views work for aliases and unmapped stations; the dropdown ranks endpoints by trip count and shows trip/route counts. |
| 8 | No review/decision state. | Review page to strike routes from future needs. | **Specs adds.** User decision: striking is undoable and only excludes the route from future-needs/cost views; it does not delete or hide historical data. |
| 9 | No cost calculation. | Annual future-ride cost placeholder; rates supplied later. | **Specs adds.** `pricing.md` supplies the rate rules; the Cost tab now implements the two-tier pricing model, projections, parking/tax assumptions, and totals. |
| 10 | Parser extracts only date/start/end fields. | "Clean up ... normalize ride history data" (broader than current fields). | **Specs overrides scope.** User decision: store expanded normalized fields (price, duration, bike ID/type, detail status); store raw card snippets only in `import_issues`, not per-ride raw HTML. |
| 11 | Invalid/missing start produces blank CSV rows. | Clean/normalized data. | **Specs overrides.** User decision: quarantine incomplete/error/collapsed cards in `import_issues`; provide UI review with raw snippet/parsed preview; allow cleaning into a ride with a `cleaned` flag or discarding while retaining the issue. |
| 12 | Script exits 1 when no cards found. | Web upload workflow. | **Specs overrides.** User decision: legacy CLI/CSV removed; app returns validation feedback and quarantine records in the UI. |
| 13 | README TODO: "date-version this" parser. | Specs does not specify parsing format/versioning. | **Resolved by user decision:** data arrives in a one-time load, so no ongoing markup-version registry is needed. Use data-testid-first parsing with class fallbacks, validate once against the uploaded HTML, and quarantine parse failures with structured errors. Optional markup signature diagnostics only. |

## Confirmed decisions

All previously open questions are resolved; no unresolved questions remain.

1. **Web stack**: Python Flask + Jinja templates.
2. **DB format/path**: gitignored SQLite file at `app/data/divvy.db`.
3. **Fields**: expanded normalized fields plus source metadata; raw card snippets only in `import_issues`; no per-ride raw HTML.
4. **Incomplete/error/collapsed rides**: quarantine in `import_issues`; exclude from routes/cost; UI tab/page to review parsed preview and raw HTML, then clean into a regular ride with a `cleaned` flag or discard while retaining the issue record.
5. **Alias uniqueness**: one station belongs to exactly one alias; reassignment is allowed.
6. **Routes**: unordered endpoint pair (alias or unmapped raw station) regardless of direction; all-time frequency; endpoint-filter views for routes touching either endpoint type; dropdown ranked by trip count with trip/route counts; routes/review/cost paginate at 200 rows. Mapping/reassigning/unmapping stations with affected strikes prompts for strike migration or discard.
7. **Striking**: undoable; only excludes the route from future-needs/cost views.
8. **Cost calculation**: `pricing.md` supplies the rate rules; the Cost tab supports the non-member single ride and annual member tiers, configurable membership fee, bike/duration assumptions, e-bike parking/tax assumptions, manual or observed parking source (`cost_parking_source`), projection basis/multiplier, and annual totals rendered directly after Settings. Active routes are ranked by modeled annual cost and bike mix/duration follow the selected basis; struck routes remain excluded.
9. **Duplicates**: flag duplicates and place them in `import_issues`; they do not become rides or inflate route frequency.
10. **Date/time storage**: store raw strings; assume Chicago/Central US time; no other timezone or daylight-saving handling.
11. **Route trends/period filters**: routes compare normalized before/after frequency trends against a configurable pivot date (stored in `app_settings` as `routes_pivot_date`, neutral default January 1, 2024, saved via `POST /routes/pivot`): rates are rides/year over archive-span period lengths, tiers are ranked over distinct active frequency levels, and trend classes use red shades for more before, green for more after, and grey/black for about even. `/routes` supports `period` (`all`, `before`, `after` trimming rides/seen dates while trend counts stay full), `trend` filtering, and endpoint filters; pagination preserves filters. `trim_routes_for_period` drops routes with no rides in the selected period and re-sorts by trimmed count.
12. **Patterns tab**: `/patterns` (`app/periods.py`) detects unusually frequent windows via a Poisson scan over daily windows of 3/7/14/30/60/90/180/365 days, baseline per-route long-term rates, minimum 5 rides per window, minimum 1.5× effect ratio, Benjamini-Hochberg FDR at alpha 0.05 across all candidates, merging adjacent significant windows of the same length, and selecting up to 3 non-overlapping windows ranked by Poisson log-likelihood; it also computes global all-ride windows. Routes with fewer than 5 rides are skipped and counted; eligible routes paginate at 200 rows; patterns are independent of the routes pivot date.
13. **Auth/multi-user**: personal computer only; no authentication; local single-user app.
14. **CSV/legacy CLI**: drop CSV import and legacy CLI once the web UI exists.
15. **Parser selector versioning**: no ongoing version registry for a one-time load; data-testid-first with class fallbacks; validate once against uploaded HTML; quarantine parse failures with structured errors; optional markup signature diagnostics.
16. **Upload limits/validation**: cap uploads around 10–20 MB and add a basic HTML sanity check with clear errors.
17. **Release versioning**: the repo-root `VERSION` file (plain `x.y.z`, seeded `0.0.1`) is the canonical semver. A `resolve-version` CI job (after pytest, before the OS builds) cuts a release on pushes to `main`: no tag history → release the committed `VERSION`; otherwise patch + 1 over the latest `v*` tag with the bump committed (`chore(release): vX.Y.Z [skip ci]`) and an annotated tag on the release commit; a `VERSION` above the latest tag ships as-is (major/minor are raised only by manual edits); HEAD already tagged → reuse; a newer tag already covering HEAD → no-op. Builds and the GitHub Release use the release commit. PRs and `workflow_dispatch` are build-only (`0.0.0-dev+<sha>` or the dispatch input; no tag, no publish), and tags no longer trigger the workflow. `scripts/next_version.py` holds the decision logic (tested in `tests/test_versioning.py`); `app/version.py` reads `VERSION` when unstamped. Partial re-runs ("Re-run failed jobs") replay only failed jobs and can drop the already-succeeded `resolve-version` outputs; the build and release jobs then recover via `scripts/ci_build_version.sh` (lowest `v*` tag covering the run's commit; publish only when that tag points at the commit itself or its VERSION-bump child; build-only events rebuild the dev stamp) and checkout refs fall back to `github.sha`.

## Confirmed target architecture

- **Web framework**: Flask + Jinja templates (confirmed).
- **Database**: SQLite file at `app/data/divvy.db`, gitignored.
- **Parser**: reusable `parser/ride_parser.py` module. Legacy `parser/divvy.py` CLI/CSV path is retired and not maintained.
- **Extension**: existing generic Page-HTML-Ripper; Load All Rides/Ride Details/Rip Page flow; full HTML output only. No Divvy-specific parsing, page detection, or structured export.
- **Single-user, local app**: no authentication.

Proposed layout:

```text
app/
  server.py          # Flask routes/UI
  ingest.py          # upload -> parse -> validate -> DB import
  db.py              # SQLite schema and queries
  aliases.py         # station alias management
  routes.py          # route aggregation, endpoint/period/trend filters, example stations
  periods.py         # Poisson-scan frequency windows (Patterns tab)
  cost.py            # annual cost model and settings
  pricing.py         # two-tier pricing formulas and vehicle mapping
  geo.py             # station coordinate resolution and map JSON
  photon.py          # self-hosted Photon lifecycle/proxy
  templates/
    upload.html
    aliases.html
    routes.html
    review.html
    issues.html
    cost.html
    map.html
    rides.html
    patterns.html
  static/
    map.js           # offline MapLibre/PMTiles rendering
    style.css
    vendor/map/      # pinned MapLibre, pmtiles, Protomaps style/fonts/sprites
scripts/
  build_pmtiles.sh   # Protomaps Chicago extract (20261216 build, wider bbox)
  build_photon_db.sh # pinned USA dump -> Chicago Photon database
  filter_photon_dump.py
  backfill_price_items.py
parser/
  ride_parser.py     # reusable HTML parser
tests/
  fixtures/
  test_parser.py
  test_ingest.py
  test_routes.py
  test_periods.py
requirements.txt
```

## Data model

SQLite tables (names illustrative):

- `imports`: upload metadata — filename, imported_at, HTML hash, counts of complete/error/collapsed cards, optional markup signature for diagnostics.
- `rides`: normalized rides — import_id, raw date text, raw start station/time, raw end station/time, duration_minutes, price_total, price-breakdown line items (`price_items` JSON), `has_parking_fee`, `free_ebike_program`, bike_id, bike_type, details_status, cleaned flag, deduplication key. Date/time remain raw strings; no ISO/timezone conversion.
- `station_aliases`: custom name (home, work, beach, etc.).
- `alias_stations`: alias_id + raw station string; unique station mapping (one alias per station); supports multiple stations per alias.
- `routes`: canonical unordered endpoint pair (`endpoint_a_key`, `endpoint_b_key`); an endpoint is either an alias (`alias:<alias_id>`) or an unmapped raw station (`station:<station_raw>`). Ride count is all-time; first/last seen metadata derives from ride start times as ISO local timestamps; recomputed after imports/alias changes. Legacy alias-pair routes migrate in place preserving route IDs so strike decisions survive. Endpoint filters are query-based views (`start`, `end`, or `both` as the union touching the alias or unmapped station at either endpoint) with direction-specific ride counts alongside the combined frequency. Route rows expose `endpoint_a_example_stations`/`endpoint_b_example_stations` (raw station counts per endpoint across both directions, sorted frequency descending then name ascending, capped at 3 via `MAX_EXAMPLE_STATIONS`; unmapped endpoints keep their raw station name). Trend/period views are computed in `app/routes.py` against the configurable routes pivot date without adding tables; `trim_routes_for_period` drops routes with no rides in the selected period and re-sorts by trimmed count.
- `route_decisions`: route_id, struck flag, reason, decided_at; undoable; struck routes excluded from future-needs/cost views but retain historical frequency.
- `import_issues`: import_id, raw card HTML snippet, parsed preview before failure, error reason, status (`pending`, `cleaned`, `discarded`), cleaned ride link; used for error/collapsed/missing/duplicate cards.
- `station_locations`: `station_raw` primary key, nullable `latitude`/`longitude`, `source` (`divvy_snapshot`, `photon`, `manual`, `unlocated`; CHECK constraint), `confidence`, `geocode_error`, `geocoded_at`, `updated_at`; manual overrides are never overwritten by snapshot sync or geocoding.
- `app_settings`: `key` primary key, `value`, `updated_at`; stores `map_enabled` (`0`/`1`) and cost settings (`cost_membership_tier`, `cost_membership_fee`, `cost_include_membership_fee`, `cost_bike_assumption`, `cost_custom_ebike_percent`, `cost_duration_mode`, `cost_fixed_minutes`, `cost_parking_share` default 18.75%, `cost_parking_source` manual/observed, `cost_parking_waiver`, `cost_tax_rate` default 15%, `cost_projection_basis`, `cost_projection_multiplier`, `annual_classic_free_minutes`).
- Cost settings live in `app_settings`; no separate cost-input table is needed. Patterns are computed on demand from rides in `app/periods.py`; no patterns table is stored.

## Step-by-step implementation plan

### Phase 0 — Completed: decisions confirmed
All open questions were resolved during planning (see Confirmed decisions). This phase requires no implementation work; proceed to Phase 1.

### Phase 1 — Completed: extension capture (Chrome/Firefox compatible)
- Keep the extension as the existing generic full-HTML ripper. Do not add Divvy-specific parsing, page detection, structured export, or post-processing logic.
- Keep the Load All Rides and Ride Details buttons to expand cards and maximize captured data; Rip Page downloads the full HTML without expanding first. Add a **Rip All Rides** action that runs Load All Rides → Ride Details → Rip Page automatically so capture cannot skip expansion.
- Extension output remains HTML. The app handles all extraction, validation, normalization, quarantine, and DB import after the file is ripped.
- Chrome MV3 reconciliation is complete: the manifest declares both background keys (`scripts` for Firefox 121+, `service_worker` for Chrome 121+). Chrome downloads HTML through an offscreen document because MV3 service workers cannot create blob URLs; Firefox keeps its tested background-page blob download.
- Keep injected-function browser API usage consistent when editing `background.js`.
- Use the point-in-time snapshot as the collapsed-card reference: first rides expanded, remaining rides collapsed, Show More button present. It will exercise app-side quarantine handling. For current valid data, use the latest full-page capture.

**Verification**: Capture a Divvy history page in Firefox and Chrome; confirm Rip All Rides runs Load All Rides → Ride Details → Rip Page automatically, expandable cards are expanded before download, and the manual buttons still work. In Chrome confirm the offscreen document creates the blob URL and the download starts; in Firefox confirm the background-page blob download still works. Upload the resulting HTML into the app and confirm app-side handling of complete/error/collapsed cards.

### Phase 2 — Completed: app skeleton and dependencies
- Create the `app/` package and templates.
- Add `requirements.txt` with Flask and pytest (plus parser dependencies if they are not already in the venv).
- Install with `parser/venv/bin/python -m pip install flask pytest` (do **not** use the broken `parser/venv/bin/pip`).
- Add a gitignore entry for the app DB (e.g. `app/data/*.db`).
- Keep `parser/venv` as the working environment; document commands.

**Verification**: import Flask, start a minimal server, confirm DB path is gitignored.

### Phase 3 — Completed: refactor parser into a reusable module
- Move parsing logic from `parser/divvy.py` into `parser/ride_parser.py`; retire the legacy CLI/CSV wrapper.
- Return structured records instead of printing/writing CSV directly.
- Prefer stable `data-testid` attributes (`DATA_TESTID_RIDE_OVERVIEW_CARD`, `DATA_TESTID_RIDE_DETAILS_CONTAINER`, `DATA_TESTID_RIDE_DETAILS_INFO`, `DATA_TESTID_RIDE_DETAILS_ERROR`) over hashed classes; keep class-based fallbacks for legacy markup.
- Do not build an ongoing markup-version registry. Validate selectors once against the uploaded HTML; optionally record a markup signature for diagnostics.
- Extract:
  - Date and start/end times as raw strings
  - Start/end station raw names
  - Duration (`7 min` → minutes)
  - Price summary and total from price breakdown
  - Bike ID and bike type
  - Details status: complete, error, collapsed/no-details
  - Raw card HTML snippet for quarantine
- Missing expected structures produce a structured parse error, not a crash.

**Verification**:
- Latest full-page capture → current valid, up-to-date full-page capture; validate parser selectors and normalized fields against this markup.
- Single-card sample → 1 complete ride.
- Double-card sample → 2 complete rides.
- Larger historical sample → a mix of complete, error, and collapsed/no-details cards.
- Point-in-time snapshot with the first rides expanded and the rest collapsed; confirm collapsed cards are classified/quarantined rather than parsed as complete rides.
- Confirm the legacy CLI/CSV path is retired and parser tests target the module.

### Phase 4 — Completed: cleaning, normalization, and quarantine workflow
- Keep date/time as raw strings. Assume Chicago/Central US time for display; no timezone conversion or daylight-saving handling.
- Parse duration and price into typed values; retain raw source strings for provenance.
- Define validation rules:
  - Complete ride: required start/end station and times.
  - Error card: quarantine in `import_issues`.
  - Collapsed/no-details card: quarantine in `import_issues`; user can re-expand/re-rip before cleaning.
  - Missing start/end: quarantine with a reason.
  - Duplicate ride: flag in `import_issues`; do not insert as a ride.
- Build the review workflow:
  - Show parsed preview before failure plus raw card HTML snippet.
  - Allow cleaning an issue into a regular ride with a `cleaned` flag.
  - Allow discarding an issue while retaining it in `import_issues` with status `discarded`.
- Record import counts and issues so the UI can explain partial captures.

**Verification**: Re-importing the same file flags duplicates rather than creating rides; error/collapsed counts match the parser report; cleaned/discarded issue statuses persist.

### Phase 5 — Completed: SQLite schema and import pipeline
- Create schema initialization in `app/db.py` (auto-create on first run; optional CLI init command).
- Build `app/ingest.py`: upload HTML → parse with `ride_parser.py` → validate/normalize → insert `imports`, `rides`, `import_issues` transactionally.
- Store raw station strings separately from alias assignments so aliases can change later without corrupting source data.
- Do not implement CSV export; DB is canonical storage.

**Verification**: Upload the latest full-page capture, the larger historical sample, and the point-in-time snapshot through the app; confirm complete rides imported, error/collapsed cards recorded as issues, duplicates flagged in `import_issues`, and duplicate re-import is rejected/no-op.

### Phase 6 — Completed: station alias management
- Build alias CRUD UI: create/edit custom names.
- Allow multiple raw stations per alias (e.g. home includes several nearby stations).
- Enforce one alias per raw station; allow reassignment.
- Show unmapped stations and let the user map them.
- Show mapped stations with reassign/unmap controls; reassignment and unmapping recompute routes.
- Store alias assignments in DB; recompute route data when aliases change.

**Verification**: Create "home" with multiple stations; import a ride whose start station maps to "home"; confirm normalized ride links to the alias. Confirm a station cannot belong to multiple aliases.

### Phase 7 — Completed: route collection by frequency
- Define routes as unordered alias pairs regardless of direction; canonicalize the pair (e.g., smaller alias ID first).
- Aggregate all-time ride counts by route; combine both directions.
- Sort descending by frequency.
- Provide endpoint-filter views for routes that start or end at one location.
- Show route frequency, example raw stations, and first/last-seen metadata.
- Recompute after imports or alias edits.

**Verification**: With sample rides and aliases, route counts combine both directions, match expected all-time frequencies, and endpoint filters return correct routes.

**Post-implementation extension**: routes were generalized to include unmapped raw station endpoints. The routes endpoint dropdown combines aliases and unmapped stations ranked by distinct trip count then route count, with counts displayed. Routes, Review, and Cost paginate at 200 rows; endpoint filters reset to page 1. Mapping/reassigning/unmapping a station that changes struck routes shows a pre-commit confirmation dialog offering strike migration or discard; multiple affected strikes collapsing into one route combine unique reasons.

**Example raw stations completion**: `app/routes.py` collects raw station counts per endpoint key across both directions of the canonical route, sorts frequency descending then name ascending, caps at 3 (`MAX_EXAMPLE_STATIONS`), and exposes `endpoint_a_example_stations`/`endpoint_b_example_stations`; unmapped endpoints contain their raw station name. `app/templates/routes.html` renders representative raw station names under alias names with `.example-stations` styling in `app/static/style.css`. `tests/test_routes.py` covers multiple member stations, deterministic ordering/capping, unmapped endpoints, and no regression to frequency/canonicalization/endpoint filters/duplicates. Detailed notes: `plans/phase_7.md`.

**Trend/period/Patterns extensions**: `/routes` adds normalized before/after frequency trends against the configurable routes pivot date (rates as rides/year over archive-span period lengths, tiers ranked over distinct active frequency levels, red shades for more before, green for more after, grey/black for about even), plus `period` (`all`/`before`/`after` trimming rides and seen dates while trend counts stay full), `trend`, and endpoint filters with pagination preserving filters; `trim_routes_for_period` drops routes with no rides in the selected period and re-sorts by trimmed count. The **Patterns** tab (`/patterns`, `app/periods.py`, `app/templates/patterns.html`) runs a Poisson scan over daily windows of 3/7/14/30/60/90/180/365 days with per-route long-term baseline rates, minimum 5 rides per window, minimum 1.5× effect ratio, Benjamini-Hochberg FDR at alpha 0.05 across all candidates, merging adjacent significant windows of the same length, selecting up to 3 non-overlapping windows ranked by Poisson log-likelihood, plus global all-ride windows; routes with fewer than 5 rides are skipped and counted, eligible routes paginate at 200 rows, and patterns are independent of the pivot. Tests: `tests/test_routes.py` and `tests/test_periods.py`.

### Phase 8 — Completed: review and strike routes
- Build a review page listing routes with strike controls and reason text.
- Persist strike decisions (`route_decisions`) rather than deleting routes.
- Striking is undoable and excludes the route only from future-needs/cost views; historical frequency remains visible.
- Show struck vs active routes clearly.

**Verification**: Strike a route with a reason; confirm it persists, is excluded from future/cost views, and can be restored. Confirm historical frequency remains available.

**Post-implementation extension**: route location pairs on `/review` open a modal MapLibre dialog backed by `/review/map.json` (`geo.route_map_focus`). Alias endpoints show centroid coordinates plus member stations; unmapped station endpoints show actual station coordinates; the route line connects located endpoints, is blue for active routes, and grey/dashed for struck routes. The dialog loads assets only when `map_enabled` is `1` and links unlocated endpoints to the Map tab. Strike and undo forms submit the current pagination page, and redirects return to that page anchored at the affected route row (`#route-<id>`) instead of jumping to the top of page 1.

### Phase 9 — Completed: annual cost model
- Implement `app/pricing.py` with the two supported tiers (non-member single ride and annual member), vehicle mapping (`classic_v2 → classic`, `cosmo`/`electric_v2 → e-bike`, unknown → unknown), classic free windows, the annual-member e-bike cap, unlock/parking fees, and e-bike-only tax.
- Extend `/cost` to GET/POST settings in `app_settings`: membership tier/fee/include toggle, bike assumption, duration mode, parking share/source/waiver, tax rate, projection basis/multiplier, and annual-member classic free minutes. Numeric inputs are validated and invalid submissions flash errors.
- Enrich active routes with projected rides/year, basis-aware bike mix and duration from active routes only, modeled per-ride cost, and modeled annual cost; routes are ranked by modeled annual cost highest-first before pagination. Totals are computed across all active routes before pagination, and struck routes remain excluded.
- Replace the stub template with tier/projection selectors, settings form, Annual totals directly after Settings, route table (200 rows per page, ranked by modeled annual cost), and hints explaining `pricing.md`, the 60-minute classic perk, the e-bike cap, parking source/prevalence, tax/parking caveats, and projection assumptions.
- Extend the parser to capture price-breakdown line items (`price_items` JSON and `has_parking_fee`) during ingest so the historical parking-use rate can be derived from captured data. Add `free_ebike_program` for $0.00 “Ebike ride with low assist” e-bike rides and `scripts/backfill_price_items.py` to backfill price items/flags for already imported captures.

**Verification**: Confirm two tiers only, classic/e-bike duration boundaries, 50 min e-bike annual-member cost $7.00, tax/parking only on e-bikes, basis-aware parking prevalence and active-route bike/duration stats, all-time vs post-May-18 projections, annual-cost ranking before pagination, struck-route exclusion, parser price-item extraction, free-program flag/backfill, and `/cost` GET/POST validation.

### Phase 10 — Completed: web UI integration
- Flask routes/pages:
  - Upload/import
  - Alias management
  - Routes list with endpoint filters
  - Review/strike
  - Import issues/quarantine review with clean/discard actions
  - Cost model with settings, projections, and totals
- Show import summaries and validation issues.
- Keep the app local/single-user; no auth.
- Use Jinja templates and minimal client-side JS.

**Verification**: Walk through upload → alias mapping → routes → review/strike → issues review → cost model in one session.

### Phase 11 — Completed: tests, docs, and verification
- Add pytest tests for parser, normalization, DB import, aliases, routes, endpoint filters, strikes, quarantine cleaning/discarding, duplicates, price-breakdown extraction, pricing-model boundaries, cost projections, and struck-route exclusion.
- Add small committed fixtures for error/collapsed/missing-start/duplicate cases (do not rely only on gitignored `data/`).
- Update README with the web app workflow and commands; remove legacy CLI/CSV instructions.
- Keep `implementation.md` as the plan/decision record.
- No CI exists; add a simple test command and optional CI later if requested.

**Verification**:
```bash
parser/venv/bin/python -m pytest tests
parser/venv/bin/python app/server.py   # local web UI
```

### Phase 12 — Completed: station coordinates and offline map
- Add `station_locations` (nullable latitude/longitude, `source` CHECK over `divvy_snapshot`/`photon`/`manual`/`unlocated`, `confidence`, `geocode_error`, timestamps) and `app_settings` (key/value) with `get_setting`/`set_setting` helpers in `app/db.py`; `map_enabled` stores `0`/`1`.
- Commit the City of Chicago Socrata snapshot `bbyy-e7gq` as `app/data/divvy_stations.csv` (1,234 rows); normalize station names with the routes/aliases whitespace normalization.
- Implement `app/geo.py`: snapshot loading, exact-match `sync_station_locations`, address parsing hooks, manual override/unlocated helpers, and `route_map_data` JSON with aliases, unmapped stations, routes, ride-level start/end points, endpoint options, bbox, attribution, and unlocated entries.
- Vendor offline map assets under `app/static/vendor/map/`: MapLibre GL JS `5.0.0` UMD, `pmtiles` `4.5.0`, Protomaps themes `4.5.0` light style with local glyph/sprite paths, and font ranges `0-255`/`256-511` for `Noto Sans Regular`/`Italic`.
- Pin Protomaps build `https://build.protomaps.com/20261127.pmtiles`, extract Chicago bbox `-87.95,41.60,-87.50,42.15` at maxzoom 15 into host-mounted `app/data/chicago.pmtiles`; add `scripts/build_pmtiles.sh` and verify with `pmtiles show`. **Superseded by Phase 16**: the `20261127` build URL now returns HTTP 404; the archive was rebuilt from `20261216.pmtiles` with bbox `-87.95,41.60,-87.30,42.15` (75 MB). The geocoder `CHICAGO_BBOX` in `app/geo.py` and `scripts/filter_photon_dump.py` remains `-87.95,41.60,-87.50,42.15`; do not confuse archive bounds with geocoder bbox.
- Add Flask routes `/map`, `/map/toggle`, `/map/tiles/chicago.pmtiles` (range-capable `send_file`), `/map/data.json`, `/stations/<station_raw>/location`, and `/stations/<station_raw>/location/lookup`; add a **Map** tab to `base.html` and `map.html` with toggle, backend status, endpoint filter, map canvas, unlocated Photon-lookup and override forms, and attribution “Protomaps © OpenStreetMap contributors”.
- Write `app/static/map.js`: register the PMTiles protocol, load the local style with the `pmtiles://` source URL, draw alias/unmapped markers, route lines, ride-level points, grey/dashed struck routes, and popups with combined/direction counts; handle unlocated-row Photon lookups via AJAX, remove successful rows, and refresh map data in place without reloading. No external requests.
- Tests cover schema, snapshot exact matches, manual/unlocated handling, PMTiles range `206`, endpoint-filter direction counts, struck flags, template attribution/assets, and no external services.

**Verification**: Upload the current capture; confirm snapshot coordinates populate, the map tab loads offline assets only when enabled, route/ride markers render, endpoint filters return direction-specific counts, struck routes are grey/dashed, range requests return `206`, and unlocated strings are manually correctable.

**Post-implementation extension**: the map gained a `route_mode` filter. `alias` keeps alias-endpoint aggregation and centroid/unmapped endpoint lines with the existing alias/unmapped endpoint dropdown. `station` aggregates routes by raw station pairs (`routes.get_station_routes`) independent of aliases, draws lines between actual station coordinates, and switches the endpoint dropdown to all raw stations appearing in rides (`routes.station_endpoint_options`). Raw-station endpoint filters use actual ride direction; station routes inherit struck/reason from their alias route pair; ride markers always use actual start/end stations. Switching modes clears endpoint selections that do not exist in the new mode's options. The Map tab and `/map/data.json` now default to `station`; alias-centroid mode remains selectable. A Full screen control expands the canvas through browser fullscreen, falling back to a fixed CSS overlay when the API is unavailable, and resizes the MapLibre map on state changes.

**Aliases-tab focus map extension**: alias names and unmapped station names on `/aliases` are clickable and open a modal MapLibre dialog backed by `/aliases/map.json` (`geo.alias_map_focus`). Focus radii define viewport framing bounds, not drawn circles: unmapped stations frame at least a 1-mile radius around the station. Aliases show all located members and the centroid and frame at least a 1/2-mile radius around the centroid; if the farthest member exceeds 1/2 mile from the centroid, the viewport adds an extra 1/4-mile radius past that outlier station while all member markers remain visible. The map assets load only when `map_enabled` is `1`, and unlocated locations link to the Map tab for geocoding or manual overrides.

### Phase 13 — Completed: Photon backend and address lookup
- Pin Photon `1.3.0` and GraphHopper USA dump `photon-dump-usa-1.0-latest.jsonl.zst` (5,160,246,423 bytes compressed); stream-filter concatenated JSONL place objects intersecting Chicago bbox while preserving dump header/country records; import the filtered JSONL into `photon_data/photon_data` with `java -jar photon.jar import -import-file <filtered> -data-dir photon_data -languages en`.
- Add `scripts/build_photon_db.sh` (download → `zstd` stream → filter → import → size check) and `scripts/filter_photon_dump.py`. The script pre-creates `photon_data/photon_data/node_1/config/opensearch.yml` with embedded OpenSearch disk thresholds disabled (`cluster.routing.allocation.disk.threshold_enabled: false`, watermarks at 99%), because Photon's default flood-stage watermark blocks indexing on a nearly full host disk.
- Implement `app/photon.py` `PhotonManager`: environment config (`PHOTON_JAR`, `PHOTON_DATA_DIR`, `PHOTON_HOST=127.0.0.1`, `PHOTON_PORT=2322`), `threading.Lock` duplicate guard, `start` with `/status` health polling and failed-process cleanup, `stop` terminate→kill, `status`, `proxy` for `/structured`, `/api`, `/reverse`, `/status`, and `cleanup`; register `atexit` cleanup in `app/server.py`.
- Address resolution order in `geo.resolve_station`: exact snapshot → Photon `/structured` (house number, street, Chicago/IL/US, postcode, Chicago bias) → `/api` free-text fallback (Chicago bbox, center bias, countrycode US) → `unlocated` with visible error; cache successes as `photon`, preserve `manual` overrides.
- Wire `/map/toggle` start/stop, `/map/backend/start|stop|status`, `/map/geocode` proxy/caching, `/stations/<station_raw>/location/lookup` (per-row Photon lookup with immediate commit; `ajax=1` returns JSON for in-place row updates), and map data with Photon-resolved coordinates.
- Tests mock subprocess lifecycle and HTTP proxy/caching, cover duplicate guard, health failure cleanup, structured-first/API fallback, unlocated failures, manual override, toggle start/stop, and no external services.

**Verification**: Build/serve the Chicago-only Photon DB on `127.0.0.1:2322`; resolve random Chicago addresses; confirm failures become `unlocated` and manually correctable; confirm toggle lifecycle and app-exit cleanup; run full pytest suite.

### Phase 14 — Completed: container, tests, docs, and verification
- Update `Containerfile` to copy Java 21 from `eclipse-temurin:21-jre`, install curl, download pinned `photon-1.3.0.jar` to `/opt/photon/photon.jar`, and set `PHOTON_JAR`/`PHOTON_DATA_DIR=/photon_data`/`PHOTON_HOST=127.0.0.1`/`PHOTON_PORT=2322`; keep PMTiles and Photon DB out of image layers.
- Update `.dockerignore` to exclude `app/data/chicago.pmtiles`, `photon_data/`, and `build/`; update `.gitignore` for host-mounted PMTiles and Photon DB.
- Run container with `-v "$PWD/app/data:/app/app/data" -v "$PWD/photon_data:/photon_data"`.
- Update `README.md`, `AGENTS.md`, `specs.md`, `implementation.md`; append post-implementation checks to `plans/mapping_1.md`–`plans/mapping_3.md`.
- Verify PMTiles/Photon sizes, offline map behavior, range serving, container startup, and full pytest suite.
- Measured sizes (Phase 14; PMTiles later superseded by Phase 16): PMTiles 72 MB (bounds `-87.95,41.60`–`-87.50,42.15`, maxzoom 15); filtered Chicago JSONL 1.6 GB (685,679 records, 685,844 places); Photon DB 198 MB (685,677 documents); container image 457 MB; vendored map assets 1.5 MB. Current PMTiles after Phase 16: 75 MB (bounds `-87.95,41.60`–`-87.30,42.15`).
- Added `compose.yaml` and verified with `podman compose -f compose.yaml up --build -d`: `/` and `/map` returned 200, PMTiles range returned `206`, `chicago.pmtiles` was read-only inside the container while `divvy.db` and Photon logs were writable, map toggle started healthy Photon, geocoding cached a Photon coordinate, toggle disable stopped Photon, and `podman compose down` removed the container/network.
- Photon serve verified on `127.0.0.1:2322` (`/status` healthy); `/structured` resolved an address-style snapshot row and `/api` resolved an intersection-style station; container-mounted Photon resolved `1234 N Clark St` as `photon`, failures became `unlocated`, and toggle enable/disable started/stopped the backend.

**Verification**:
```bash
parser/venv/bin/python -m pytest tests
scripts/build_pmtiles.sh && pmtiles show app/data/chicago.pmtiles
scripts/build_photon_db.sh
docker build -f Containerfile -t divvy-history-parser .
docker run --rm -p 5050:5000 -v "$PWD/app/data:/app/app/data" -v "$PWD/photon_data:/photon_data" divvy-history-parser
```

### Phase 15 — Completed: raw ride-data tab
- Add a **Rides** tab (`/rides`) to `base.html` that shows raw fields parsed from the uploaded HTML.
- Split the page into two sections with counts at each heading:
  - Normalized rides: raw date, start/end station text plus alias badges, raw start/end times, duration raw + parsed minutes, price raw + parsed total + stored price-breakdown items/parking flag, bike ID/type, status badges (`complete`, plus `cleaned`), and source upload filename.
  - Non-normalized cards: pending and discarded quarantine records only, with status badges, reason text, parsed preview fields, and source upload filename. Cleaned issue records become rides and appear in the normalized section with a `cleaned` badge.
- Add an upload dropdown (`import_id`) that filters both sections, defaulting to all imports; invalid upload IDs fall back to all imports.
- Sort normalized rides newest ride date first using `parse_ride_start_datetime`, falling back to insertion order for unparseable dates; quarantine records sort newest-first.
- Paginate each section independently at 200 rows (`page` for rides, `issue_page` for quarantined cards). Extend `_pagination.html` with `label`, `import_id`, and `page_param` options so links preserve the upload filter and label the section correctly.
- Add `db.import_options`, `db.rides_table` (alias joins and upload filter), and `db.ride_issues` (pending/discarded only and upload filter).
- Tests cover alias labels, upload filtering, counts/status badges, cleaned issue behavior, empty sections, and independent pagination.

**Verification**:
```bash
parser/venv/bin/python -m pytest tests
parser/venv/bin/python app/server.py   # open /rides
```
Upload the current capture, confirm raw fields/counts, filter by upload, assign aliases and confirm raw station text plus alias badges, and confirm pagination for both sections.

### Phase 16 — Completed: map grey-area fixes and diagnostic logging cleanup
- Research is recorded in `plans/map_fix.md`; the grey rectangle visible at zoom ~10.02 came from three factors: the PMTiles archive east bbox ended at `-87.50`, cutting off east Chicago/lakefront tiles; dense route lines obscured downtown detail at low zoom; and the style background `#cccccc` showed through as grey where tiles were empty or obscured.
- Rebuilt `app/data/chicago.pmtiles` with wider east bbox `-87.95,41.60,-87.30,42.15`, maxzoom 15, from `https://build.protomaps.com/20261216.pmtiles` because pinned `20261127.pmtiles` now returns HTTP 404. `scripts/build_pmtiles.sh` defaults were updated accordingly. `pmtiles show` confirms bounds `(-87.95, 41.60)`–`(-87.30, 42.15)`, 5538 addressed tiles / 3549 entries / 3422 contents, 75 MB. Verified tile facts truthfully: open-lake tile `z10/263/380` still contains only boundaries/earth/places/water (1419 uncompressed bytes; no roads/landuse because it is lake), while `z10/263/381` (south lakefront, 107030 bytes) and `z10/262/380` (downtown, 138152 bytes) include roads/landuse. The wider archive covers east lakefront tiles beyond `-87.50`.
- `app/static/map.js` uses zoom-scaled `route-lines`/`route-lines-struck` paint (active opacity 0.25 at zoom 10 to 0.65 at zoom 12), preserves struck grey/dashed styling and route popups/clicks, and updates `#map-status` on MapLibre error events. No stale temporary tile/zoom console logs remain.
- `app/static/vendor/map/style.json` background is beige `#e2dfda`; local glyph/sprite/source paths and attribution are unchanged.
- Docs bounds/sizes updated in `README.md`, `AGENTS.md`, `implementation.md`, and phase plans; geocoder `CHICAGO_BBOX` remains `-87.95,41.60,-87.50,42.15` and is documented distinctly from archive bounds.
- Verification: rebuilt archive bounds/tiles confirmed; offline assets and HTTP range serving unchanged; full `parser/venv/bin/python -m pytest tests` passes. Detailed notes: `plans/phase_16.md`.

### Phase 17 — Completed: build-input cleanup
- Executed after Phase 16 rebuild and verification. Removed safe build scratch artifacts: `build/tmp/pmtiles/pmtiles.zip`, `build/tmp/pmtiles/pmtiles`, temporary tile inspection files, and the empty `build/tmp/pmtiles/` directory; no USA Photon dump or filtered Chicago JSONL files remained.
- Kept host assets and required runtime/build inputs: `app/data/chicago.pmtiles` (75 MB), `photon_data/photon_data` (198 MB), `app/data/divvy_stations.csv`, local Photon jar `build/tmp/photon/photon-1.3.0.jar` (94 MB; container uses `/opt/photon/photon.jar`), build scripts (`scripts/build_pmtiles.sh`, `scripts/build_photon_db.sh`, `scripts/filter_photon_dump.py`), vendored assets, and committed files.
- Future PMTiles rebuilds require reinstalling the `pmtiles` CLI or restoring the binary via `PMTILES_BIN`; `scripts/build_pmtiles.sh` checks for the CLI. Documentation notes this requirement.
- Verification: kept assets exist with expected sizes, rebuild scripts intact, no committed files deleted, and `parser/venv/bin/python -m pytest tests` passes. Detailed notes: `plans/phase_17.md`.

### Phase 18 — Completed: wizard navigation
- Replaced the flat nine-tab navigation with a session-tracked wizard (plan and confirmed decisions: `plans/wizard.md`): steps run Upload → Issues → Rides → Aliases → Routes → Patterns → Review → Cost (final), with a Back/Next wizard bar on every step page.
- `app/wizard.py` owns the ordered step registry (each step owns one or more Flask endpoints, including `routes_pivot` and `alias_mapping_confirm`), session-based visited tracking (`wizard_visited` in the Flask signed-cookie session), and the `wizard` template context injected via `@app.context_processor`. Gating is lenient: unvisited future steps render as disabled spans in the stepper, but their URLs still work and mark the step visited.
- The Map page is auxiliary: an always-available dashed pill outside the stepper; `/map` shows the stepper but no wizard bar. `POST /wizard/reset` ("Start over" on Cost) clears progress and returns to Upload.
- `base.html` renders the stepper and wizard bar; `style.css` replaces the `.tabs`/`.tab` styles with `.stepper`/`.step` (current/visited/locked) and `.wizard-bar` styles. No route, DB schema, POST-handler, or pagination changes.
- Verification: full `parser/venv/bin/python -m pytest tests` passes, including new wizard tests in `tests/test_server.py` (stepper states, visited marking, Back/Next links, lenient gating, last-step reset) and a `/map` stepper test in `tests/test_map_server.py`; a manual smoke walk of Upload → Cost confirmed stepper states, Back/Next links, and reset.

### Phase 19 — Completed: wizard simplification (Upload → Explore → Cost)
- Collapsed the eight-step wizard into three steps (plan and approved decisions: `plans/wizard_fix.md`): **Upload** (with a Data Cleanup section replacing the Issues step) → **Explore** (map card plus Rides/Routes/Aliases sub-views) → **Cost** (final). This supersedes Phase 18's eight-step flow and its auxiliary Map pill (removed).
- `app/wizard.py` now registers three steps; the Explore step owns `explore_page` plus the old standalone endpoints and their POST handlers. A first-visit intro modal on Upload is tracked by session key `wizard_intro_seen` (`intro_seen()`/`mark_intro_seen()`) and dismissed via `POST /wizard/intro/dismiss` (server-rendered `<dialog open>`, no JS); "Start over" clears step progress but keeps the intro flag.
- New `GET /explore` (`explore_page`) merges the old Rides/Routes/Aliases/Map pages: intro paragraph card, map card (`_map_card.html`), a unified filter row below the map (hidden `view` input; route mode, endpoint picker, direction, period, trend, import dropdown), and server-rendered sub-tabs (`view` param, default `rides`). The endpoint picker always offers aliases + unmapped stations; the Routes view validates `endpoint_key` by parsing only, while the map canvas data attributes gate `endpoint_key`/`endpoint` by route-mode validity so invalid combinations render the unfiltered map instead of erroring. `map.js`/vendored assets load only when `map_enabled`.
- Redirect shims: `/rides`, `/routes`, `/aliases` → `/explore?view=...`; `/map` → `/explore#map-card`; `/issues` → `/#data-cleanup`. All POST handlers redirect directly to their new targets (alias handlers → `explore?view=aliases`, `routes_pivot` → `explore?view=routes`, issue clean/discard → `index#data-cleanup`, map toggle/station location → `explore#map-card`). `/patterns` and `/review` stay alive but unlinked (hidden features); the routes pivot-date form is hidden (endpoint/helpers stay). Templates `rides.html`, `routes.html`, `aliases.html`, `map.html`, `issues.html` retired in favor of `explore.html` + four partials.
- Back/Next now render at the top (inside the stepper row, Back left / Next right-aligned) as well as the bottom bar. The Data Cleanup section on Upload lists all pending issues across imports with preview tables, raw HTML snippets, and Clean/Discard forms; the Cost page gained a TBD note about hidden features.
- Verification: full `parser/venv/bin/python -m pytest tests` passes (203 tests) with migrated tests (`/explore?view=...` content assertions, `/map`/`/patterns` stepper tests rewritten) and new coverage (intro modal lifecycle, legacy URL redirects, Explore intro paragraph/sub-tabs/filter row, Data Cleanup clean/discard flow, Cost TBD note, top Back/Next).

## Revisit/decide (not required; revisit if desired)

- **Address lookup preview/accept flow** — Superseded and not implemented. The original plan to move the standalone Address lookup section above Unlocated locations, show a suggested Photon point on an inline mini map, and offer an Accept button was replaced by the simpler per-row **Look up with Photon** immediate-commit flow; the standalone address lookup form was removed entirely. Revisit if a preview-before-commit suggestion workflow is desired.
- **In-place manual overrides and endpoint picker refresh** — Manual override forms still submit as native POSTs and redirect to `/map`, causing a full page reload. After an in-place AJAX Photon lookup, endpoint picker dropdown labels are not refreshed; only the row and `/map/data.json` map data update. Revisit for AJAX parity if desired.

## Optional extensions (not required; defer unless requested)

- **Per-ride pricing mode** — Price each historical ride from its own bike type and duration, or simulate projected rides from the observed mix/duration distribution, instead of using route-level expected/average pricing.
- **Observed tax source/prevalence** — Derive tax prevalence or an observed tax source from post-pivot active-route e-bike rides; tax currently remains the manual 15% setting.
- **Exact dock-no-classic program detection** — Verify the free e-bike program condition (no classic bike available at the dock) beyond the `$0.00` “Ebike ride with low assist” price label; this would need dock inventory data or another signal.
- **UI display of the free-program flag** — Surface `rides.free_ebike_program` in the Rides tab; the flag is currently stored in SQLite but not displayed.
- **Optional DB CLI init command** — Phase 5 says an optional CLI init command for `app/db.py`; none exists. Schema initialization is automatic via `ensure_db`/`init_db` on first run.
- **Collapsed-card re-expand/re-rip note** — `issues.html` does not mention that collapsed cards can be re-expanded/re-ripped before cleaning; add a UI hint if desired.
- **Legacy `output.csv` artifact** — The gitignored legacy CSV artifact still exists in the repo root; optional cleanup only, since the CLI/CSV workflow is already retired.

## Build and run commands

- Install dependencies (venv pip script is broken):
  ```bash
  parser/venv/bin/python -m pip install -r requirements.txt
  ```
- Run tests:
  ```bash
  parser/venv/bin/python -m pytest tests
  ```
- Run the web app:
  ```bash
  parser/venv/bin/python app/server.py
  ```
- Run the web app locally with the map backend:
  ```bash
  PHOTON_JAR=build/tmp/photon/photon-1.3.0.jar \
  PHOTON_DATA_DIR=photon_data \
  parser/venv/bin/python app/server.py
  ```
- Rebuild host map assets:
  ```bash
  scripts/build_pmtiles.sh   # app/data/chicago.pmtiles (75 MB; needs pmtiles CLI or PMTILES_BIN)
  scripts/build_photon_db.sh # photon_data/photon_data
  ```
  The PMTiles CLI binary and source archive were removed during Phase 17 cleanup; reinstall `pmtiles` or restore it before rebuilding. `scripts/build_pmtiles.sh` defaults to `PROTOMAPS_BUILD=https://build.protomaps.com/20261216.pmtiles` and `BBOX=-87.95,41.60,-87.30,42.15` (the original `20261127.pmtiles` pin now returns HTTP 404).
- Run the container with map/geocoder mounts:
  ```bash
  docker run --rm -p 5050:5000 \
    -v "$PWD/app/data:/app/app/data" \
    -v "$PWD/photon_data:/photon_data" \
    divvy-history-parser
  ```
- Run through Compose (Podman or Docker):
  ```bash
  podman compose -f compose.yaml up --build -d
  podman compose -f compose.yaml down
  ```
  `compose.yaml` mounts `app/data` writable, overlays `chicago.pmtiles` read-only, and mounts `photon_data` writable for Photon logs/locks/state.
- Load extension unpacked:
  - Chrome: `chrome://extensions` → Developer mode → Load unpacked → `web-extension/`.
  - Firefox: `about:debugging#/runtime/this-firefox` → Load Temporary Add-on → pick a file in `web-extension/`.

## Risks and gotchas

- **Divvy markup drift**: data arrives in a one-time load, so no ongoing version registry is needed. Selectors still must match the uploaded HTML; prefer `data-testid` anchors with class fallbacks and quarantine structured parse failures.
- **Incomplete captures**: the larger historical sample contains error cards and collapsed/no-details cards. A raw Rip Page without Ride Details leaves collapsed cards unusable; the app quarantines and exposes them for review.
- **Chrome MV3 download path**: Chrome MV3 service workers cannot use `URL.createObjectURL`, so Chrome downloads via an offscreen document (`offscreen.html`/`offscreen.js`) with the `offscreen` permission. Firefox ignores that permission (warning) and downloads from its background page. Chrome 121+ and Firefox 121+ are required for the dual background keys.
- **Broken venv pip script**: use `parser/venv/bin/python -m pip`.
- **Raw date/time strings**: Chicago/Central US assumption only; no other timezone or daylight-saving handling.
- **Duplicates**: flagged in `import_issues`; route frequency must not count them.
- **Upload safeguards**: cap uploads around 10–20 MB and validate HTML basics even though the app runs locally.
- **Extension vs app responsibilities**: the extension only expands cards and rips full HTML; all parsing/normalization/DB logic lives in the app. Do not add extraction logic to the extension.
- **Cost assumptions**: `pricing.md` supplies tier rates, but parking/tax are observed approximations (18.75% e-bike parking occurrence, 15% Chicago transaction tax on e-bikes). Keep them configurable and do not apply them to classic rides. Parking source can be `manual` (configured share) or `observed` (basis-aware active-route e-bike prevalence with manual fallback); bike mix/duration stats also follow the selected projection basis and exclude struck routes.
- **Map archive bounds vs geocoder bbox**: current PMTiles archive bounds are `(-87.95, 41.60)`–`(-87.30, 42.15)` (75 MB, `20261216.pmtiles`); geocoder `CHICAGO_BBOX` in `app/geo.py` and `scripts/filter_photon_dump.py` remains `-87.95,41.60,-87.50,42.15` and tests assert that geocoder bbox. Open-lake tile `z10/263/380` legitimately renders water/earth without roads/landuse; south-lakefront `z10/263/381` and downtown `z10/262/380` include roads/landuse. Route paint scales opacity/width by zoom and the style background is beige `#e2dfda`.
- **Simple-app tile bundle**: the packaged macOS/Windows apps ship a committed shrunk archive `app/data/simple/chicago_simple.pmtiles` (~7 MB) containing exactly the Evanston-scoped Chicago tiles — zoom 11 (16: x 523–526, y 759–762), zoom 12 (42: x 1047–1052, y 1519–1525), zoom 13 (154: x 2094–2104, y 3038–3051). The three ranges are the tile pyramid of one tile-aligned bbox (the zoom 13 range inset 1e-4°), so a single `pmtiles extract --bbox --minzoom=11 --maxzoom=13` (via `scripts/build_simple_pmtiles.sh`, source = pinned Protomaps build or local `chicago.pmtiles`) yields exactly those 212 tiles; the script verifies every tile plus edge-adjacent absence. Map zoom clamps follow the archive, not a hard-coded range: `server.py`'s `pmtiles_zoom_bounds` reads the PMTiles v3 header (min zoom byte 100, max zoom byte 101 — matching the vendored `pmtiles.js` reader) and passes `data-min-zoom`/`data-max-zoom` to the `#map`, `#alias-map-canvas`, and `#review-map-canvas` templates; `map.js`/`aliases-map.js`/`review-map.js` clamp `minZoom`/`maxZoom`/`fitBounds` from them (fallback 10–15). `scripts/simple.spec` bundles the archive when present (`DIVVY_WITH_MAP=0` excludes); the build scripts warn and pass `--no-tiles` when it is missing, and the smoke test range-requests `/map/tiles/chicago.pmtiles` and asserts the served header is byte-identical to the committed bundle.
- **CI map bundling fix (2026-12-26)**: v0.0.2 and v0.0.3 shipped map-less by accident — the workflow's `DIVVY_WITH_MAP: ${{ github.event.inputs.with_map == 'true' && '1' || '0' }}` evaluates to `'0'` on every push-to-main run because `github.event.inputs` only exists for `workflow_dispatch` (whose `with_map` default was also `false`), so the spec excluded the committed tiles from every CI build (v0.0.3 macOS zip 16.96 MB vs 27 MB for a local with-tiles build; the binary was in the tag the whole time). Fix: remove the env gate and the `with_map` dispatch input from both build jobs — the build scripts default to including tiles and the spec skips them gracefully when the artifact is missing. The next release cut on main (v0.0.4) is the first CI build that actually bundles the map.
- **Stations to map tab (2026-12-26)**: the unlocated-stations UI (raw station names with ride counts, lookup buttons, manual-override forms) moved out of the Explore map card and the deleted `_locations_card.html` into a dedicated `_stations_view.html` sub-view (`view=stations`, tab label "Stations to map" in both modes) — single source of truth, no duplicated UI on the same page. The map card keeps canvas/toolbar/status plus a count hint linking to the tab; `map.js` already null-guards the table/forms, so the AJAX lookup flow works whenever the tab view is active. Simple builds without bundled tiles now show a short no-tiles hint card in the map slot instead of the old locations-card fallback.
- **Scroll preservation (2026-12-26)**: full-page navigations (Explore sub-tabs, Filter/Clear, wizard Back/Next) used to bounce the reader to the top. `app/static/scroll-restore.js` (loaded from `base.html`, every page) saves the scroll percentage to `sessionStorage` on same-origin link clicks and form submits (capture phase, skipping modifier/`#`/`_blank`/download/non-http hrefs) and restores that percentage on `DOMContentLoaded`/`load`, clamped to the new page's scroll range. Hash-anchored navigations (`#data-cleanup` redirects, review strike row anchors) keep their native anchor jumps; bfcache back/forward keeps the browser's own restoration because the script only restores on `DOMContentLoaded`/`load`.
- **Pivot vs Patterns**: route trends and period filters use the configurable routes pivot date, while the Patterns Poisson scan is independent of that pivot and uses per-route long-term baseline rates.

## Acceptance criteria

- Extension remains the existing full-HTML ripper; Load All Rides/Ride Details expand cards before Rip Page, and the app handles all parsing/normalization. It works in Firefox 121+ and Chrome 121+.
- Upload an extension HTML file through the web UI.
- The Rides tab shows raw parsed fields in two sections with counts and status badges: normalized rides (raw stations plus alias badges) and pending/discarded quarantine cards, filterable by upload and paginated independently at 200 rows.
- Complete rides are normalized into SQLite; error/collapsed/missing/duplicate cards are quarantined in `import_issues` rather than becoming blank rides.
- The UI supports reviewing quarantined issues against raw card HTML, cleaning them into rides with a `cleaned` flag, or discarding them while retaining the issue record.
- Custom aliases support multiple stations per name; each station belongs to exactly one alias.
- Routes are unordered endpoint pairs (alias or unmapped station) regardless of direction, sorted by all-time frequency, with endpoint-filter views for either endpoint type, pagination at 200 rows, and unmapped routes included in Review/Cost. Route rows show frequency, first/last-seen metadata, and example raw station names for alias and unmapped endpoints (representative raw stations sorted frequency descending then name ascending, capped at 3). Routes compare before/after frequency trends against the configurable routes pivot date and support `period` (`all`/`before`/`after` trimming rides/seen dates while trend counts stay full) and `trend` filters with pagination preserving filters.
- The Patterns tab detects unusually frequent windows per route and globally via a Poisson scan over daily windows of 3/7/14/30/60/90/180/365 days with per-route long-term baseline rates, minimum 5 rides per window, minimum 1.5× effect ratio, Benjamini-Hochberg FDR at alpha 0.05, adjacent-window merging, up to 3 non-overlapping windows ranked by Poisson log-likelihood, skipped routes with fewer than 5 rides counted, eligible routes paginated at 200 rows, and independence from the pivot.
- Review page persists strike decisions/reasons, supports undo, and excludes struck routes from future-needs/cost views while retaining historical frequency.
- Cost page implements the `pricing.md` two-tier model with configurable membership fee, bike/duration assumptions, parking source (manual or observed basis-aware prevalence), tax assumptions, projection basis/multiplier, and annual totals; Annual totals render after Settings, active routes are ranked by modeled annual cost, struck routes are excluded, and price-breakdown line items feed historical parking-rate derivation plus free-program flags.
- Date/time raw strings are stored under the Chicago/Central US assumption; no other timezone handling.
- Legacy CSV/CLI workflow is removed from the target scope.
- The Map tab is fully offline: vendored MapLibre/PMTiles/Protomaps assets, host-mounted local PMTiles served with HTTP range support, and a self-hosted Photon geocoder on `127.0.0.1:2322`.
- Exact Divvy station names resolve from the bundled City snapshot; address-style strings resolve through Photon structured/free-text search; failures become `unlocated` with per-row Photon lookup and manual override forms. A successful lookup commits the coordinate immediately, removes the row, and refreshes map data in place via AJAX without reloading the page; failures update `geocode_error` inline.
- Map JSON shows alias/unmapped stations, route endpoints, ride-level start/end markers, direction-specific counts for endpoint filters, struck routes grey/dashed, and attribution “Protomaps © OpenStreetMap contributors”.
- Map route grouping offers alias-endpoint routes (centroid lines) or raw-station routes (actual station-coordinate lines); endpoint filters and options follow the selected grouping, ride markers always use actual stations, and raw-station routes inherit struck/reason from their alias route pair.
- Map toggle starts/stops Photon; app exit terminates it; duplicate processes are guarded.
- PMTiles and Photon DB are host-mounted and excluded from the image; the container bundles Java 21 and the pinned Photon jar. The PMTiles archive is 75 MB with bounds `(-87.95, 41.60)`–`(-87.30, 42.15)`, zoom-scaled route opacity/width, beige `#e2dfda` background, MapLibre error status updates, and no stale temporary tile/zoom logs. Build scratch artifacts are cleaned up; future PMTiles rebuilds require reinstalling the `pmtiles` CLI or setting `PMTILES_BIN`.
- Tests mock Photon HTTP/subprocess, use the committed PMTiles fixture, and do not hit external services.
- Parser and app tests pass with `parser/venv/bin/python -m pytest tests`.

## Multi-city support (Chicago + NYC + Washington DC)

All three supported systems — Divvy (Chicago), Citi Bike (New York City), and
Capital Bikeshare (Washington, DC) — are Lyft-operated portals that serve the
same ride-history SPA, so the extension and parser are host-agnostic and one
capture flow covers every city. Everything that differs per city lives in a
single registry, `app/cities.py` (`CityConfig` dataclass + `CHICAGO`/`NYC`/`DC`
configs, `CITIES`, `CITY_ORDER`, `DEFAULT_CITY="chicago"`, `get_city`,
`is_valid_city`, `city_list`, `SNAPSHOT_SOURCE`).

### Phase 0 — parser validation findings

The plan called for signing into `account.citibikenyc.com/ride-history` and
`account.capitalbikeshare.com/ride-history` with the current extension and
parsing real captures. **We cannot sign into those portals** (no accounts
available in this environment), so real NYC/DC captures were not taken. Instead:

- The parser is confirmed host-agnostic by construction: `parser/ride_parser.py`
  keys off stable `data-testid` anchors (`DATA_TESTID_RIDE_OVERVIEW_CARD`,
  `DATA_TESTID_RIDE_DETAILS_CONTAINER`, `DATA_TESTID_RIDE_DETAILS_INFO`,
  `DATA_TESTID_RIDE_DETAILS_ERROR`) with styled-components class fallbacks.
  All three portals are the same Lyft frontend, so the testids are shared.
  `ingest.validate_html` only looks for `<html`/`<body`/`CARD_TESTID`/
  `WRAPPER_CLASS`, none of which are city-specific.
- Synthetic per-city fixtures were committed — `tests/fixtures/nyc_complete.html`
  and `tests/fixtures/dc_complete.html` — patterned exactly on the existing
  `complete.html` and using real station names from the generated GBFS snapshots
  (`1 Ave & E 110 St`/`1 Ave & E 118 St` for NYC; `10th & E St NW`/`10th & G St
  NW` for DC) so CI covers all three markup paths and the snapshot resolvers.
- The only city-specific parser-adjacent copy was the "No ride cards were found"
  / "does not look like HTML with ride cards" wording in `app/ingest.py`
  ("Divvy ride cards" → "ride cards"), a copy-only change.

**Update — completed with real captures:** portal access became available and real
rips were taken and validated end to end (see "Asset builds completed" below). The
NYC rip (10 rides, 15 distinct stations) and the DC rip (3 rides, 6 distinct
stations) both ingest with **zero** `import_issues` rows — no `parse_error`,
collapsed, missing-start/end, or duplicate cards — and every station name resolves
offline against the bundled GBFS snapshots: NYC 15/15 (14 exact + `Central Park
North & Adam Clayton Powell Blvd` via the canonical `_DIRECTIONAL_ABBREV` path) and
DC 6/6, none left `unlocated`. The synthetic fixtures remain as CI cover; this
real-rip result supersedes the old action item.

### City registry and workspaces

- Cities are keyed `chicago|nyc|dc`; the default active city is `chicago`, so
  existing archives, databases, and behavior are unchanged for current users.
  Every existing Chicago test passes without edits to Chicago fixtures/paths.
- Each city has an isolated workspace: its own SQLite database
  (`divvy.db` / `citibike.db` / `capitalbikeshare.db`), its own full and
  simple-app PMTiles archives, and its own bundled station-snapshot CSV.
  Databases are per-city (never blended); `Country = US` for all three.
- `app/db.py` adds a denormalized `imports.city TEXT NOT NULL DEFAULT 'chicago'`
  column (schema + `migrate_imports_city()` for legacy DBs); `import_options()`
  selects `city`. The `station_locations.source` CHECK keeps the legacy
  `divvy_snapshot` value, reinterpreted as "bundled system snapshot" for every
  city (no table rebuild).
- `app/server.py` keeps `DB_PATH`/`PMTILES_PATH` module globals as the *Chicago*
  base (env + test-overridable). `city_db_path(city)` returns `DB_PATH` verbatim
  for Chicago and `Path(DB_PATH).parent / <db_filename>` for others;
  `city_pmtiles_path(city)` returns `PMTILES_PATH` for Chicago and resolves a
  sibling beside it, picking `simple_tiles` when the base name ends
  `_simple.pmtiles` else `full_tiles`. `active_city()` reads the session
  (`CITY_SESSION_KEY="city"`), defaulting to Chicago outside a request. The
  active city drives `db_conn()`, `map_tiles_available()`, `map_zoom_bounds()`,
  and every per-city `geo.*` call.
- Upload: `upload_page` reads+validates `city`, sets the session city, and
  ingests via `city_db_path(city)`/`city=city`. A new `/city/select` route
  (GET/POST, same-origin-referrer-guarded redirect) switches the workspace
  without touching `wizard_visited`. A Jinja context processor injects
  `active_city_key`/`city`/`city_config`/`cities`/`city_labels`/`city_systems`
  into every template.
- Templates: `upload.html` gains a city-system `<select>` (default = active
  city) and a City column in the imports table; `_city_switcher.html` (a compact
  GET form of three buttons) is included from `base.html` near the wizard bar;
  `explore.html` labels the import dropdown with the city; `_map_card.html` and
  the simple-app checklist copy are per-city; `cost.html` shows a per-city TBD
  banner for NYC/DC. The footer references the active city's DB file.
- Tile serving: `_serve_pmtiles` + three routes — `/map/tiles/chicago.pmtiles`
  (compatibility, always the configured Chicago archive), `/map/tiles.pmtiles`
  (the *active* city's archive), and `/map/tiles/<city_key>.pmtiles` (per-city,
  404 for unknown cities). `map.js`/`aliases-map.js`/`review-map.js` point at
  `/map/tiles.pmtiles`.

### Station snapshots and geocoding

- `app/geo.py` gained a `city` parameter (default Chicago) on the per-city
  functions (`load_station_snapshot`, `parse_address`, `resolve_station`,
  `sync_station_locations`, `alias_map_focus`, `route_map_data`,
  `route_map_focus`); `load_divvy_snapshot()` remains a Chicago alias so
  `test_geo.py` stays green. Photon error strings are per-city
  (`f"No {cfg.city} address match from Photon"` — Chicago reproduces the exact
  old string). All bbox constants come from `cfg.bbox`.
- `scripts/build_station_snapshots.py` (+ `.sh` wrapper) fetches each operator's
  live GBFS `station_information.json` feed and writes a CSV with the columns
  `geo.load_station_snapshot` reads (`station_name,latitude,longitude`) plus
  `id,short_name,capacity` for provenance (extra columns ignored). Rows are
  sorted by name and exact-duplicate names are dropped only when their
  coordinates agree (numbered variants stay ambiguous by the existing rules).
  It uses certifi's CA bundle when available (the venv's bundled Python ships
  without system CAs). The committed Chicago Socrata snapshot is never
  overwritten; `--divvy` writes a refreshed Divvy CSV to a scratch path.
- Generated and committed: `app/data/citibike_stations.csv` (2519 stations,
  lat 40.6112–40.9124, lon −74.0981…−73.8323; 2 ambiguous duplicate-name rows
  dropped) and `app/data/capitalbikeshare_stations.csv` (883 stations,
  lat 38.7110–39.1258, lon −77.4194…−76.8255). GBFS `name` values match the
  ride-history station strings nearly verbatim (same Lyft backend).

### Photon (multi-region, single index — built)

`scripts/filter_photon_dump.py` was generalized from a single Chicago bbox to a
list of region bboxes drawn from `app/cities.py` (keeps places intersecting any
region); `CHICAGO_BBOX` remains as a backwards-compatible alias. One Photon index
serves every city with query-time biasing.

**The rebuild was run** (`scripts/build_photon_db.sh`, host, java 21 + zstd):
downloaded the pinned `photon-dump-usa-1.0-latest.jsonl.zst` (~5.2 GB), filtered
to the three cities' bboxes into a ~10 GB JSONL, and imported into
`photon_data/photon_data` — **2,699,981 documents** (vs 685,677 for the old
Chicago-only DB), **792 MB** on disk, ~140 s import. Verified with live `/api`
queries biased to each bbox center: Chicago, NYC, and DC each return in-bbox
results (city nodes + landmarks such as Millennium Park / Times Square /
Washington Monument), so the single index geocodes all three cities. The scratch
dump + filtered JSONL were deleted afterward (the `photon-1.3.0.jar` is kept); the
pre-rebuild Chicago-only DB backup was also removed once the multi-region DB was
verified.

### Tiles (built for all three cities)

`scripts/build_pmtiles.sh` and `scripts/build_simple_pmtiles.sh` are parameterized
with `CITY=chicago|nyc|dc` (default Chicago, unchanged defaults). The pinned
Protomaps build is **`20261227.pmtiles`** — re-pinned because the `20261127` and
`20261216` pins both went HTTP 404 (Protomaps rotates the build weekly; the header
comment in `build_pmtiles.sh` documents the re-pin).

| city | full bbox (z10–15) | full addressed tiles | simple bundle (z11–13) | simple tiles |
|------|--------------------|----------------------|------------------------|--------------|
| chicago | `-88.019,41.588,-87.241,42.168` | 6997 | tile-aligned inset (212-tile path) | 212 |
| nyc | `-74.1381,40.5712,-73.7923,40.9524` | 2127 | same geographic bbox, from the local full archive | 164 |
| dc | `-77.4594,38.671,-76.7855,39.1658` | 4989 | same geographic bbox, from the local full archive | 362 |

The NYC/DC full bboxes are **service-area-derived**: the GBFS station extent plus a
0.04° margin (NYC stations span lat 40.6112–40.9124 / lon −74.0981…−73.8323; DC
lat 38.7110–39.1258 / lon −77.4194…−76.8255). DC's west edge (−77.4594) covers the
Fairfax-edge station at lon −77.4194 that a rougher ~20-mile circle would miss.
These values match the `bbox` field in `app/cities.py`, which is also the single
source for the Photon filter/query bias. Chicago's bbox is the ~20-mile Loop
circle's bounding box, unchanged.

Chicago's simple bundle keeps the tile-aligned path: the zoom-13 tile range inset
1e-4°, so a single `pmtiles extract --bbox --minzoom=11 --maxzoom=13` yields
exactly 212 tiles. NYC/DC simple bundles instead extract the **same geographic
bbox** as their full archive at z11–13 directly from the local full archive
(`SOURCE=app/data/<city>.pmtiles` — a strict subset, no extra network);
`build_simple_pmtiles.sh` asserts the header clamps to z11–13 and every z11 tile is
present, and reports the z12/z13 counts. All builds were run and verified (tile
presence via `pmtiles -q tile`, headers via `pmtiles show`): NYC full 2127
addressed / 2122 entries / 2112 contents (5 empty lake tiles skipped), DC full
4989/4989/4989, NYC simple 164/164/164, DC simple 362/362/362. `.gitignore` is
`app/data/*.pmtiles` (non-recursive), so the full archives stay host-mounted /
gitignored while the committed `app/data/simple/` bundles remain tracked.

### Packaging and smoke test

`scripts/simple.spec` globs every present `app/data/*_stations.csv` and every
`app/data/simple/*_simple.pmtiles` (missing files skipped; `DIVVY_WITH_MAP=0`
excludes all tiles) and adds `app.cities` to `hiddenimports`. `app/simple.py`
`_bundle_tiles` resolves a city→path dict (Chicago drives `PMTILES_PATH`; the
server derives siblings); `_seed` sets `map_enabled=1` per city whose archive
ships. `scripts/smoke_simple.py` byte-compares each present bundle at
`/map/tiles/<city>.pmtiles`, asserts the served header clamps to zoom 11–13, and
keeps the active-city `/map/tiles.pmtiles` Chicago byte-compare — so with the NYC/
DC bundles committed it now exercises all three cities (source-run smoke passes:
chicago/dc/nyc headers byte-identical, active-city route serves Chicago).

**Source-run fix:** `app/simple.py` did `from app import cities` *before* the
repo-root `sys.path` bootstrap, so `python app/simple.py` — the documented
run-from-source command and the smoke test's no-`--exe` path — failed with
`ModuleNotFoundError: No module named 'app'`. CI never hit it because the pipeline
smoke-tests the *frozen* binary (PyInstaller puts `_MEIPASS`, which equals the
repo root, on `sys.path`, making the bootstrap a no-op). Fixed by moving the
bootstrap above the `app` imports; frozen behavior is unchanged.

### Extension

`web-extension/popup.html` replaces the single "Open Divvy ride history" button
with a "pull up my ride history for:" label + three smaller buttons
(Chicago / New York City / Washington DC, each `data-url`); `popup.js` uses one
delegated click listener (`api.tabs.create`, same try/catch + `result.catch`
safety); `manifest.json` bumps `version` to `1.1` (no permission changes —
`host_permissions` is already `<all_urls>`); `README.md` mentions all three
systems. No xpi artifact exists in the repo, so none was rebuilt.

### Cost

Chicago-only for first ship. NYC/DC show a clearly flagged TBD banner on the
Cost page (Chicago/Divvy rates from `pricing.md` as a placeholder) until their
published single-ride/member/e-bike pricing is verified; no modeled numbers ship
for NYC/DC yet.

### Tests

`tests/test_cities.py` (registry), per-city additions to `test_db.py`
(`imports.city` column + legacy migration + `import_options` city),
`test_ingest.py` (city labeling, unknown-city default, per-city fixture parse),
and `test_server.py` (`city_db_path`/`city_pmtiles_path` resolution, upload-with-
city per-city DB isolation, `/city/select` switch + unknown rejection, upload
page city picker/switcher). The `server_client` fixture cleans up per-city DBs
beside the Chicago one. Full suite: 295 passed.

### Asset builds completed — verification summary

All deferred multi-city asset work is done and verified:

- **NYC/DC full PMTiles archives** built (z10–15, service-area bboxes):
  `app/data/nyc.pmtiles` (2127 tiles, ~68 MB) and `app/data/dc.pmtiles` (4989
  tiles, ~97 MB); host-mounted/gitignored like Chicago's.
- **NYC/DC simple bundles** committed (z11–13):
  `app/data/simple/nyc_simple.pmtiles` (164 tiles, ~6.9 MB) and
  `app/data/simple/dc_simple.pmtiles` (362 tiles, ~14 MB).
- **Multi-region Photon DB** rebuilt (2,699,981 docs, 792 MB) and live-verified for
  all three cities (see the Photon section).
- **Real-rip validation**: NYC 10/10 rides and DC 3/3 rides ingest with zero
  quarantine issues; all 21 distinct stations resolve offline (see Phase 0).
- **pytest** 295 passed; the **source-run smoke test** passes and exercises all
  three tile bundles (after the `app/simple.py` import-order fix).

Chicago's archive, DB, simple bundle (212 tiles), and behavior are unchanged; NYC/DC
are strictly additive.
