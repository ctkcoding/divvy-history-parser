# Implementation Plan

## Scope and authority

`specs.md` describes two parts: a Divvy-specific browser extension and a local app with a web UI. Where `specs.md` conflicts with `README.md` or the current code, **`specs.md` wins**, with one user-directed exception: the extension remains the existing full-HTML ripper with card expansion, and all extraction/normalization happens in the app. The existing CLI parser and CSV workflow are legacy; per user decision they are dropped once the web UI exists and are not part of the target architecture.

## Sources reviewed

- `specs.md` — requirements/roadmap.
- `README.md` — current usage and TODOs.
- `parser/divvy.py` — current CLI parser.
- `web-extension/manifest.json`, `background.js`, `content.js`, `popup.html`, `popup.js`, `offscreen.html`, `offscreen.js`, `README.md`.
- `data/2026/Ride history _ Divvy-1735000000000.html` — current valid, up-to-date full-page capture from the extension after Rip All Rides (gitignored).
- `data/2026/divvy_rip_20240115.html` — point-in-time snapshot of the Divvy page when the extension was built: first two rides expanded, remaining collapsed, Show More button present (gitignored).
- `data/2025/single.html`, `data/2025/double.html`, `data/2025/24_hist.html` — older local sample captures (gitignored).
- `.gitignore`, `parser/venv/pyvenv.cfg`.

## What exists today

### Browser extension
- Generic "Page-HTML-Ripper". **This remains the intended extension design** per user direction: it expands ride cards and downloads full HTML; it does not parse or extract ride data.
- Popup actions:
  - **Load All Rides** repeatedly clicks `button[data-testid="DATA_TESTID_SHOW_MORE"]` until it disappears or is disabled.
  - **Ride Details** clicks every `button[data-testid="core-ui-icon-button"]` to expand ride cards, then cleans up overlays/scroll locks.
  - **Rip Page** injects `content.js`, which sends the page HTML to the background script; the background downloads `<sanitized-title>-<timestamp>.html`.
- Manifest is MV3 with both `background.scripts` (Firefox 121+) and `background.service_worker` (Chrome 121+); Chrome ignores scripts, Firefox uses scripts. Chrome downloads through `offscreen.html`/`offscreen.js` because MV3 service workers cannot call `URL.createObjectURL`; Firefox downloads from its background page.
- `background.js` uses `api = browser || chrome` for extension APIs, and injected functions use `extApi = browser || chrome`.

### Parser
- `parser/divvy.py` is a single CLI script: `python divvy.py <html-file>`.
- It scans for `div[class*="Components__Wrapper"]` cards and extracts only:
  - Date
  - Start station
  - Start time
  - End station
  - End time
- It writes `output.csv` in the **current working directory** (hardcoded), always writes a header, and exits 1 when no wrapper cards are found.
- It relies on styled-components hashed classes:
  - `sc-cx1xxi-0 eOzbdu` for the date
  - `Components__Start-sc-1yewqdd-0 bSShsJ`
  - `Components__End-sc-1yewqdd-1 dUHFFN`
  - `sc-cx1xxi-0 bRSchk` for stations
  - `Components__TextMuted-sc-19oq86k-0 bepYxb` for start/end times
- Trips without a start block still produce a CSV row with blank fields.
- It ignores price, duration, bike ID/type, and ride-detail error/collapsed states, even though those exist in the sample markup.
- This CLI/CSV path is legacy and will be dropped once the web UI exists.

### README
- Usage says the parser takes a stripped fragment: only the `<div class="Components__Wrapper...">` block, nothing higher in the chain.
- TODOs: "date-version this" parser; "tool for mapping meaning of stations."
- Per specs and user decisions, full-page extension HTML is accepted, and the legacy CLI/CSV workflow is dropped.

### Sample data (local, gitignored)
- `data/2026/Ride history _ Divvy-1735000000000.html`: current valid, up-to-date full-page capture from the extension after Rip All Rides; use as the primary current input.
- `data/2026/divvy_rip_20240115.html`: point-in-time snapshot of the Divvy page when the extension was built; first two rides expanded, remaining collapsed, Show More button present. Use for regression/quarantine checks.
- `data/2025/single.html`: one complete, expanded ride.
- `data/2025/double.html`: two complete, expanded rides.
- `data/2025/24_hist.html`: 930 ride cards, of which:
  - 901 have complete expanded details (`DATA_TESTID_RIDE_DETAILS_INFO`).
  - 20 show `DATA_TESTID_RIDE_DETAILS_ERROR` ("Something went wrong, please try again later.").
  - 9 have no details container (collapsed / not expanded).
- Observed fields beyond the current parser:
  - Price summary (`Price: $0.00`) and price breakdown line items/total.
  - Duration (`Duration: 7 min`).
  - Bike ID (`75520`, `463-6007`) and bike type from image `src` (`divvy_bike_classic_v2`, `divvy_bike_cosmo`).
  - `DATA_TESTID_RIDE_DETAILS_ERROR` and collapsed state (`aria-label="Expand for more details"` / chevron-right).
- `data/2025/double.json` is exploratory `html-to-json` output; it is not consumed by the parser.

### Environment
- `parser/venv` exists with bs4, pandas, numpy, html-to-json, lxml, etc.
- There is no `requirements.txt`, package manifest, test suite, lint config, or CI.
- `parser/venv/bin/pip` is broken (shebang and `pyvenv.cfg` point to `/Users/example/...`); `parser/venv/bin/python` works, and `parser/venv/bin/python -m pip` can install packages.
- `data/`, `output.csv`, `parser/venv/`, and `/web-extension/web-ext-artifacts/*` are gitignored.

## Requirements from `specs.md`

1. **Browser extension**: extract ride-history data from the Divvy website. **User decision:** the existing full-HTML ripper fulfills this by expanding cards and capturing the page HTML; no structured extraction happens in the extension. The app performs all parsing/normalization.
2. **App with web UI**:
   - Upload the file output by the extension.
   - Clean and normalize uploaded ride data into a **db file**.
   - Define custom names for start/stop locations (home, work, beach, etc.).
   - Each custom name may contain multiple stations near one real-world landmark.
   - Auto-collect routes into a list by shared start and/or end point using custom names or unmapped raw locations, ordered by frequency.
   - Provide a review page to strike routes from future needs, with reasons such as no longer commuting or preferring to walk.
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
8. **Cost calculation**: `pricing.md` supplies the rate rules; the Cost tab supports the non-member single ride and annual member tiers, configurable membership fee, bike/duration assumptions, e-bike parking/tax assumptions, manual or observed parking source, projection basis/multiplier, and annual totals rendered directly after Settings. Active routes are ranked by modeled annual cost and bike mix/duration follow the selected basis; struck routes remain excluded.
9. **Duplicates**: flag duplicates and place them in `import_issues`; they do not become rides or inflate route frequency.
10. **Date/time storage**: store raw strings; assume Chicago/Central US time; no other timezone or daylight-saving handling.
11. **Auth/multi-user**: personal computer only; no authentication; local single-user app.
12. **CSV/legacy CLI**: drop CSV import and legacy CLI once the web UI exists.
13. **Parser selector versioning**: no ongoing version registry for a one-time load; data-testid-first with class fallbacks; validate once against uploaded HTML; quarantine parse failures with structured errors; optional markup signature diagnostics.
14. **Upload limits/validation**: cap uploads around 10–20 MB and add a basic HTML sanity check with clear errors.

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
  routes.py          # route aggregation and endpoint filters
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
  static/
    map.js           # offline MapLibre/PMTiles rendering
    vendor/map/      # pinned MapLibre, pmtiles, Protomaps style/fonts/sprites
scripts/
  build_pmtiles.sh   # pinned Protomaps Chicago extract
  build_photon_db.sh # pinned USA dump -> Chicago Photon database
parser/
  ride_parser.py     # reusable HTML parser
tests/
  fixtures/
  test_parser.py
  test_ingest.py
  test_routes.py
requirements.txt
```

## Data model

SQLite tables (names illustrative):

- `imports`: upload metadata — filename, imported_at, HTML hash, counts of complete/error/collapsed cards, optional markup signature for diagnostics.
- `rides`: normalized rides — import_id, raw date text, raw start station/time, raw end station/time, duration_minutes, price_total, price-breakdown line items (`price_items` JSON), `has_parking_fee`, `free_ebike_program`, bike_id, bike_type, details_status, cleaned flag, deduplication key. Date/time remain raw strings; no ISO/timezone conversion.
- `station_aliases`: custom name (home, work, beach, etc.).
- `alias_stations`: alias_id + raw station string; unique station mapping (one alias per station); supports multiple stations per alias.
- `routes`: canonical unordered endpoint pair (`endpoint_a_key`, `endpoint_b_key`); an endpoint is either an alias (`alias:<alias_id>`) or an unmapped raw station (`station:<station_raw>`). Ride count is all-time; first/last seen metadata derives from ride start times as ISO local timestamps; recomputed after imports/alias changes. Legacy alias-pair routes migrate in place preserving route IDs so strike decisions survive. Endpoint filters are query-based views (`start`, `end`, or `both` as the union touching the alias or unmapped station at either endpoint) with direction-specific ride counts alongside the combined frequency.
- `route_decisions`: route_id, struck flag, reason, decided_at; undoable; struck routes excluded from future-needs/cost views but retain historical frequency.
- `import_issues`: import_id, raw card HTML snippet, parsed preview before failure, error reason, status (`pending`, `cleaned`, `discarded`), cleaned ride link; used for error/collapsed/missing/duplicate cards.
- `station_locations`: `station_raw` primary key, nullable `latitude`/`longitude`, `source` (`divvy_snapshot`, `photon`, `manual`, `unlocated`; CHECK constraint), `confidence`, `geocode_error`, `geocoded_at`, `updated_at`; manual overrides are never overwritten by snapshot sync or geocoding.
- `app_settings`: `key` primary key, `value`, `updated_at`; stores `map_enabled` (`0`/`1`) and cost settings (`cost_membership_tier`, `cost_membership_fee`, `cost_include_membership_fee`, `cost_bike_assumption`, `cost_custom_ebike_percent`, `cost_duration_mode`, `cost_fixed_minutes`, `cost_parking_share`, `cost_parking_waiver`, `cost_tax_rate`, `cost_projection_basis`, `cost_projection_multiplier`, `annual_classic_free_minutes`).
- Cost settings live in `app_settings`; no separate cost-input table is needed.

## Step-by-step implementation plan

### Phase 0 — Completed: decisions confirmed
All open questions were resolved during planning (see Confirmed decisions). This phase requires no implementation work; proceed to Phase 1.

### Phase 1 — Completed: extension capture (Chrome/Firefox compatible)
- Keep the extension as the existing generic full-HTML ripper. Do not add Divvy-specific parsing, page detection, structured export, or post-processing logic.
- Keep the Load All Rides and Ride Details buttons to expand cards and maximize captured data; Rip Page downloads the full HTML without expanding first. Add a **Rip All Rides** action that runs Load All Rides → Ride Details → Rip Page automatically so capture cannot skip expansion.
- Extension output remains HTML. The app handles all extraction, validation, normalization, quarantine, and DB import after the file is ripped.
- Chrome MV3 reconciliation is complete: the manifest declares both background keys (`scripts` for Firefox 121+, `service_worker` for Chrome 121+). Chrome downloads HTML through an offscreen document because MV3 service workers cannot create blob URLs; Firefox keeps its tested background-page blob download.
- Keep injected-function browser API usage consistent when editing `background.js`.
- Use `data/2026/divvy_rip_20240115.html` as the point-in-time snapshot reference: first two rides expanded, remaining rides collapsed, Show More button present. It will exercise app-side quarantine handling. For current valid data, use `data/2026/Ride history _ Divvy-1735000000000.html`.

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
- `data/2026/Ride history _ Divvy-1735000000000.html` → current valid, up-to-date full-page capture; validate parser selectors and normalized fields against this markup.
- `data/2025/single.html` → 1 complete ride.
- `data/2025/double.html` → 2 complete rides.
- `data/2025/24_hist.html` → cards: complete, error, and collapsed/no-details.
- `data/2026/divvy_rip_20240115.html` → point-in-time snapshot with the first two rides expanded and the rest collapsed; confirm collapsed cards are classified/quarantined rather than parsed as complete rides.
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

**Verification**: Upload `data/2026/Ride history _ Divvy-1735000000000.html`, `data/2025/24_hist.html`, and `data/2026/divvy_rip_20240115.html` through the app; confirm complete rides imported, error/collapsed cards recorded as issues, duplicates flagged in `import_issues`, and duplicate re-import is rejected/no-op.

### Phase 6 — Completed: station alias management
- Build alias CRUD UI: create/edit custom names.
- Allow multiple raw stations per alias (e.g. home includes several nearby stations).
- Enforce one alias per raw station; allow reassignment.
- Show unmapped stations and let the user map them.
- Show mapped stations with reassign/unmap controls; reassignment and unmapping recompute routes.
- Store alias assignments in DB; recompute route data when aliases change.

**Verification**: Create "home" with multiple stations; import a ride whose start station maps to "home"; confirm normalized ride links to the alias. Confirm a station cannot belong to multiple aliases.

### Phase 7 — Partially completed: route collection by frequency (example raw stations pending)
- Define routes as unordered alias pairs regardless of direction; canonicalize the pair (e.g., smaller alias ID first).
- Aggregate all-time ride counts by route; combine both directions.
- Sort descending by frequency.
- Provide endpoint-filter views for routes that start or end at one location.
- Show route frequency, example raw stations, and first/last-seen metadata.
- Recompute after imports or alias edits.

**Verification**: With sample rides and aliases, route counts combine both directions, match expected all-time frequencies, and endpoint filters return correct routes.

**Post-implementation extension**: routes were generalized to include unmapped raw station endpoints. The routes endpoint dropdown combines aliases and unmapped stations ranked by distinct trip count then route count, with counts displayed. Routes, Review, and Cost paginate at 200 rows; endpoint filters reset to page 1. Mapping/reassigning/unmapping a station that changes struck routes shows a pre-commit confirmation dialog offering strike migration or discard; multiple affected strikes collapsing into one route combine unique reasons.

**Pending completion**: The required "example raw stations" display remains incomplete. Alias-endpoint routes currently show only alias names; unmapped station endpoints show raw station names. Add representative raw station examples for alias-endpoint routes derived from rides mapping to the route pair, render them in the Routes table, cover them in `tests/test_routes.py`, and update the Phase 7 check. Detailed completion notes: `plans/phase_7.md` §Pending completion.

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
- Pin Protomaps build `https://build.protomaps.com/20261127.pmtiles`, extract Chicago bbox `-87.95,41.60,-87.50,42.15` at maxzoom 15 into host-mounted `app/data/chicago.pmtiles`; add `scripts/build_pmtiles.sh` and verify with `pmtiles show`.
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
- Measured sizes: PMTiles 72 MB (bounds `-87.95,41.60`–`-87.50,42.15`, maxzoom 15); filtered Chicago JSONL 1.6 GB (685,679 records, 685,844 places); Photon DB 198 MB (685,677 documents); container image 457 MB; vendored map assets 1.5 MB.
- Added `compose.yaml` and verified with `podman compose -f compose.yaml up --build -d`: `/` and `/map` returned 200, PMTiles range returned `206`, `chicago.pmtiles` was read-only inside the container while `divvy.db` and Photon logs were writable, map toggle started healthy Photon, geocoding cached a Photon coordinate, toggle disable stopped Photon, and `podman compose down` removed the container/network.
- Photon serve verified on `127.0.0.1:2322` (`/status` healthy); `/structured` resolved `900 W Harrison St` and `/api` resolved `Example Ave & Sample St`; container-mounted Photon resolved `1234 N Clark St` as `photon`, failures became `unlocated`, and toggle enable/disable started/stopped the backend.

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

### Phase 16 — Pending: map grey-area fixes and diagnostic logging cleanup
- Research is recorded in `plans/map_fix.md`; the grey rectangle visible at zoom ~10.02 comes from three factors: the PMTiles archive east bbox ends at `-87.50`, cutting off east Chicago/lakefront tiles (`z10/263/380` is 951 bytes with boundaries/earth/places/water only, no roads/landuse); dense route lines obscure downtown detail at low zoom even on populated tiles (`z10/262/380`); and the style background `#cccccc` shows through as grey where tiles are empty or obscured.
- Rebuild `app/data/chicago.pmtiles` with a wider east bbox: change `BBOX` in `scripts/build_pmtiles.sh` from `-87.95,41.60,-87.50,42.15` to `-87.95,41.60,-87.30,42.15` (or `-87.00`), keeping pinned build `20261127.pmtiles` and maxzoom 15. Verify `pmtiles show` bounds and that tile `10 263 380` includes roads/landuse; update documented bounds/sizes in README/AGENTS and superseded Phase 14 notes.
- Add zoom-based opacity/width for `route-lines` in `app/static/map.js`: interpolate `line-opacity` by zoom (for example ~0.25 at zoom 10 rising to ~0.65 at zoom 12), optionally reduce low-zoom `line-width`; preserve struck route grey/dashed styling and popup/click behavior.
- Change the map style background in `app/static/vendor/map/style.json` from `#cccccc` to beige (`#e2dfda`), keeping local glyph/sprite/source paths and attribution unchanged.
- Add diagnostic tile x/y logging to the PMTiles protocol wrapper and MapLibre error logging (optionally add a route-layer toggle) to confirm the grey source; after confirmation, remove temporary zoom/tile logs or keep only deliberate diagnostics (diagnostic logging cleanup). Detailed notes: `plans/phase_16.md`.
- Verification: rebuild the archive; confirm east tiles include roads/landuse; run the app/container with host-mounted assets; zoom to ~10.02 and confirm the grey rectangle is gone with streets visible behind routes and routes still readable; confirm HTTP range serving and offline behavior remain intact; run `parser/venv/bin/python -m pytest tests`.

### Phase 17 — Pending: build-input cleanup
- Discussed but not executed; no files deleted yet. Run cleanup only after Phase 16's PMTiles rebuild and verification are complete.
- Safe deletion candidates once rebuilding is done: PMTiles CLI source archive (`build/tmp/pmtiles/pmtiles.zip`), the USA Photon dump (`build/tmp/photon/photon-dump-usa.jsonl.zst`), filtered Chicago JSONL (`build/tmp/photon/chicago.jsonl`), and the PMTiles CLI binary (`build/tmp/pmtiles/pmtiles`) if not rebuilding.
- Keep host assets and required runtime/build inputs: `app/data/chicago.pmtiles`, `photon_data/photon_data`, `app/data/divvy_stations.csv`, local Photon jar `build/tmp/photon/photon-1.3.0.jar` (or container `/opt/photon/photon.jar`), build scripts, and vendored assets.
- Do not delete the PMTiles CLI binary or source archive until the PMTiles rebuild is done. Verify remaining assets, rebuild scripts, and pytest remain healthy; delete no committed files. Detailed notes: `plans/phase_17.md`.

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
  parser/venv/bin/python -m pip install flask pytest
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
  scripts/build_pmtiles.sh   # app/data/chicago.pmtiles
  scripts/build_photon_db.sh # photon_data/photon_data
  ```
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
- **Incomplete captures**: `24_hist.html` contains 20 error cards and 9 collapsed/no-details cards. A raw Rip Page without Ride Details leaves collapsed cards unusable; the app quarantines and exposes them for review.
- **Chrome MV3 download path**: Chrome MV3 service workers cannot use `URL.createObjectURL`, so Chrome downloads via an offscreen document (`offscreen.html`/`offscreen.js`) with the `offscreen` permission. Firefox ignores that permission (warning) and downloads from its background page. Chrome 121+ and Firefox 121+ are required for the dual background keys.
- **Broken venv pip script**: use `parser/venv/bin/python -m pip`.
- **Raw date/time strings**: Chicago/Central US assumption only; no other timezone or daylight-saving handling.
- **Duplicates**: flagged in `import_issues`; route frequency must not count them.
- **Upload safeguards**: cap uploads around 10–20 MB and validate HTML basics even though the app runs locally.
- **Extension vs app responsibilities**: the extension only expands cards and rips full HTML; all parsing/normalization/DB logic lives in the app. Do not add extraction logic to the extension.
- **Cost assumptions**: `pricing.md` supplies tier rates, but parking/tax are observed approximations (18.75% e-bike parking occurrence, 15% Chicago transaction tax on e-bikes). Keep them configurable and do not apply them to classic rides. Parking source can be `manual` (configured share) or `observed` (basis-aware active-route e-bike prevalence with manual fallback); bike mix/duration stats also follow the selected projection basis and exclude struck routes.

## Acceptance criteria

- Extension remains the existing full-HTML ripper; Load All Rides/Ride Details expand cards before Rip Page, and the app handles all parsing/normalization. It works in Firefox 121+ and Chrome 121+.
- Upload an extension HTML file through the web UI.
- The Rides tab shows raw parsed fields in two sections with counts and status badges: normalized rides (raw stations plus alias badges) and pending/discarded quarantine cards, filterable by upload and paginated independently at 200 rows.
- Complete rides are normalized into SQLite; error/collapsed/missing/duplicate cards are quarantined in `import_issues` rather than becoming blank rides.
- The UI supports reviewing quarantined issues against raw card HTML, cleaning them into rides with a `cleaned` flag, or discarding them while retaining the issue record.
- Custom aliases support multiple stations per name; each station belongs to exactly one alias.
- Routes are unordered endpoint pairs (alias or unmapped station) regardless of direction, sorted by all-time frequency, with endpoint-filter views for either endpoint type, pagination at 200 rows, and unmapped routes included in Review/Cost. Route rows show frequency, first/last-seen metadata, and example raw station names for alias and unmapped endpoints.
- Review page persists strike decisions/reasons, supports undo, and excludes struck routes from future-needs/cost views while retaining historical frequency.
- Cost page implements the `pricing.md` two-tier model with configurable membership fee, bike/duration assumptions, parking source (manual or observed basis-aware prevalence), tax assumptions, projection basis/multiplier, and annual totals; Annual totals render after Settings, active routes are ranked by modeled annual cost, struck routes are excluded, and price-breakdown line items feed historical parking-rate derivation plus free-program flags.
- Date/time raw strings are stored under the Chicago/Central US assumption; no other timezone handling.
- Legacy CSV/CLI workflow is removed from the target scope.
- The Map tab is fully offline: vendored MapLibre/PMTiles/Protomaps assets, host-mounted local PMTiles served with HTTP range support, and a self-hosted Photon geocoder on `127.0.0.1:2322`.
- Exact Divvy station names resolve from the bundled City snapshot; address-style strings resolve through Photon structured/free-text search; failures become `unlocated` with per-row Photon lookup and manual override forms. A successful lookup commits the coordinate immediately, removes the row, and refreshes map data in place via AJAX without reloading the page; failures update `geocode_error` inline.
- Map JSON shows alias/unmapped stations, route endpoints, ride-level start/end markers, direction-specific counts for endpoint filters, struck routes grey/dashed, and attribution “Protomaps © OpenStreetMap contributors”.
- Map route grouping offers alias-endpoint routes (centroid lines) or raw-station routes (actual station-coordinate lines); endpoint filters and options follow the selected grouping, ride markers always use actual stations, and raw-station routes inherit struck/reason from their alias route pair.
- Map toggle starts/stops Photon; app exit terminates it; duplicate processes are guarded.
- PMTiles and Photon DB are host-mounted and excluded from the image; the container bundles Java 21 and the pinned Photon jar.
- Tests mock Photon HTTP/subprocess, use the committed PMTiles fixture, and do not hit external services.
- Parser and app tests pass with `parser/venv/bin/python -m pytest tests`.
