# Implementation Plan

## Scope and authority

`specs.md` describes two parts: a Divvy-specific browser extension and a local app with a web UI. Where `specs.md` conflicts with `README.md` or the current code, **`specs.md` wins**, with one user-directed exception: the extension remains the existing full-HTML ripper with card expansion, and all extraction/normalization happens in the app. The existing CLI parser and CSV workflow are legacy behavior that should be preserved only where useful, not treated as the target architecture.

## Sources reviewed

- `specs.md` — requirements/roadmap.
- `README.md` — current usage and TODOs.
- `parser/divvy.py` — current CLI parser.
- `web-extension/manifest.json`, `background.js`, `content.js`, `popup.html`, `popup.js`, `README.md`.
- `data/single.html`, `data/double.html`, `data/24_hist.html` — local sample captures (gitignored).
- `.gitignore`, `parser/venv/pyvenv.cfg`.

## What exists today

### Browser extension
- Generic "Page-HTML-Ripper". **This remains the intended extension design** per user direction: it expands ride cards and downloads full HTML; it does not parse or extract ride data.
- Popup actions:
  - **Show More** repeatedly clicks `button[data-testid="DATA_TESTID_SHOW_MORE"]` until it disappears or is disabled.
  - **Ride Overview** clicks every `button[data-testid="core-ui-icon-button"]` to expand ride cards, then cleans up overlays/scroll locks.
  - **Rip Page** injects `content.js`, which sends the page HTML to the background script; the background downloads `<sanitized-title>-<timestamp>.html`.
- Manifest is MV3 but declares `background.scripts` (Chrome MV3 expects `background.service_worker`; Firefox accepts scripts).
- `background.js` uses `api = browser || chrome` for extension APIs, but the injected functions call `chrome.runtime.sendMessage` directly.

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

### README
- Usage says the parser takes a stripped fragment: only the `<div class="Components__Wrapper...">` block, nothing higher in the chain.
- TODOs: "date-version this" parser; "tool for mapping meaning of stations."

### Sample data (local, gitignored)
- `data/single.html`: one complete, expanded ride.
- `data/double.html`: two complete, expanded rides.
- `data/24_hist.html`: 930 ride cards, of which:
  - 901 have complete expanded details (`DATA_TESTID_RIDE_DETAILS_INFO`).
  - 20 show `DATA_TESTID_RIDE_DETAILS_ERROR` ("Something went wrong, please try again later.").
  - 9 have no details container (collapsed / not expanded).
- Observed fields beyond the current parser:
  - Price summary (`Price: $0.00`) and price breakdown line items/total.
  - Duration (`Duration: 7 min`).
  - Bike ID (`75520`, `463-6007`) and bike type from image `src` (`divvy_bike_classic_v2`, `divvy_bike_cosmo`).
  - `DATA_TESTID_RIDE_DETAILS_ERROR` and collapsed state (`aria-label="Expand for more details"` / chevron-right).
- `data/double.json` is exploratory `html-to-json` output; it is not consumed by the parser.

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
   - Auto-collect routes into a list by shared start and/or end point using custom names, ordered by frequency.
   - Provide a review page to strike routes from future needs, with reasons such as no longer commuting or preferring to walk.
   - Provide a placeholder to calculate annual future-ride cost; detailed rate rules will be supplied later.

## Differences and specs overrides

| # | Existing code / README | `specs.md` requirement | Resolution |
|---|---|---|---|
| 1 | Extension is a generic any-page HTML ripper. | Extension extracts Divvy ride-history data. | **User decision overrides specs item 1.** Keep the existing HTML ripper (Show More → Ride Overview → Rip Page); do not add Divvy-specific parsing, page detection, or structured extraction. The app owns all processing after the full HTML is ripped. |
| 2 | Extension downloads full-page HTML; README says parser input must be a stripped wrapper fragment. | App uploads "the file output by the extension". | **Specs overrides README.** Accept full-page extension HTML. The parser already scans wrapper cards anywhere in the document; wrapper-only fragments remain supported as legacy input. |
| 3 | Manual CLI invocation with a file path. | Web UI upload of extension output. | **Specs overrides.** Upload becomes the primary ingestion path; CLI remains an optional legacy/debug path. |
| 4 | Output is CSV (`output.csv`) in the current directory. | Normalize into a db file. | **Specs overrides.** DB becomes canonical storage; CSV becomes optional export/debug output. |
| 5 | No web UI, app, or persistence layer. | App or scripts with a web UI. | **Specs overrides.** Build a local web app around the parser and DB. |
| 6 | README TODO: "tool for mapping meaning of stations"; parser stores raw station strings only. | Custom location names with multiple stations per name. | **Specs overrides the TODO.** Build alias + station-mapping management. |
| 7 | No route concept. | Auto-collect routes by shared start/end custom names, by frequency. | **Specs adds.** Build route aggregation from normalized rides and aliases. |
| 8 | No review/decision state. | Review page to strike routes from future needs. | **Specs adds.** Persist route strike status and reasons. |
| 9 | No cost calculation. | Annual future-ride cost placeholder; rates supplied later. | **Specs adds.** Build placeholder inputs/results, not final rate logic yet. |
| 10 | Parser extracts only date/start/end fields. | "Clean up ... normalize ride history data" (broader than current fields). | **Specs overrides scope.** Extract observed price, duration, bike ID/type, and detail-status fields; specs does not enumerate exact fields, so this is also an open question. |
| 11 | Invalid/missing start produces blank CSV rows. | Clean/normalized data. | **Specs overrides.** Classify complete/error/collapsed rides; quarantine or reject incomplete records instead of writing blanks. |
| 12 | Script exits 1 when no cards found. | Web upload workflow. | **Specs overrides.** App returns validation feedback in the UI; CLI exit behavior remains legacy. |
| 13 | README TODO: "date-version this" parser. | Specs does not specify parsing format/versioning. | **Not an override; unresolved gap.** Keep this as a parser hardening task. |

## Recommended target architecture (pending confirmation)

Use the existing Python environment and a simple local web stack:

- **Web framework**: Flask + Jinja templates.
- **Database**: SQLite file (recommended `app/data/divvy.db`, gitignored).
- **Parser**: refactor `parser/divvy.py` into a reusable `parser/ride_parser.py` module; keep `divvy.py` as a thin CLI wrapper.
- **Extension**: keep the existing generic Page-HTML-Ripper and its Show More/Ride Overview/Rip Page flow; it emits full HTML only. No Divvy-specific parsing, page detection, or structured export.
- **Single-user, local app**: no authentication or multi-user concerns unless requested.

Proposed layout:

```text
app/
  server.py          # Flask routes/UI
  ingest.py          # upload -> parse -> validate -> DB import
  db.py              # SQLite schema and queries
  aliases.py         # station alias management
  routes.py          # route aggregation and strike state
  cost.py            # annual cost placeholder
  templates/
    upload.html
    aliases.html
    routes.html
    review.html
    cost.html
parser/
  divvy.py           # legacy CLI wrapper
  ride_parser.py     # reusable HTML parser
tests/
  fixtures/
  test_parser.py
  test_ingest.py
  test_routes.py
requirements.txt
```

## Proposed data model

SQLite tables (names illustrative):

- `imports`: upload metadata — filename, imported_at, HTML hash, counts of complete/error/collapsed cards.
- `rides`: normalized rides — import_id, ride_date, start_station_raw, start_time, end_station_raw, end_time, duration_minutes, price_total, bike_id, bike_type, details_status, source date text, deduplication key.
- `station_aliases`: custom name (home, work, beach, etc.).
- `alias_stations`: alias_id + raw station string; supports multiple stations per alias.
- `routes`: start_alias_id, end_alias_id, ride_count, first/last seen; recomputed or materialized after imports/alias changes.
- `route_decisions`: route_id, struck flag, reason, decided_at; supports restoring a route later if desired.
- `cost_inputs`: route_id, annual ride estimate, user-supplied rate fields, notes; placeholder until rate rules arrive.
- Optional `import_issues`: rejected/quarantined rides and reasons (error card, collapsed card, missing start/end, duplicate).

## Step-by-step implementation plan

### Phase 0 — Resolve or confirm defaults
Decide the open questions below (framework, DB path, incomplete-ride handling, alias uniqueness, route definition, strike semantics, cost placeholder inputs). If not confirmed, proceed with the recommended defaults in this document and mark them as assumptions. The extension scope is already resolved: it remains the full-HTML ripper and the app handles all extraction/normalization.

### Phase 1 — App skeleton and dependencies
- Create the `app/` package and templates.
- Add `requirements.txt` with Flask and pytest (plus parser dependencies if they are not already in the venv).
- Install with `parser/venv/bin/python -m pip install flask pytest` (do **not** use the broken `parser/venv/bin/pip`).
- Add a gitignore entry for the app DB (e.g. `app/data/*.db`).
- Keep `parser/venv` as the working environment; document commands.

**Verification**: import Flask, start a minimal server, confirm DB path is gitignored.

### Phase 2 — Refactor parser into a reusable module
- Move parsing logic from `parser/divvy.py` into `parser/ride_parser.py`.
- Return structured records instead of printing/writing CSV directly.
- Prefer stable `data-testid` attributes (`DATA_TESTID_RIDE_OVERVIEW_CARD`, `DATA_TESTID_RIDE_DETAILS_CONTAINER`, `DATA_TESTID_RIDE_DETAILS_INFO`, `DATA_TESTID_RIDE_DETAILS_ERROR`) over hashed classes where possible; keep class-based fallbacks for legacy markup.
- Extract:
  - Date (normalize `November 16,\n2025` to ISO date)
  - Start/end station raw names
  - Start/end times (`Started at 8:38 PM`, `Ended at 8:45 PM`)
  - Duration (`7 min` → minutes)
  - Price summary and total from price breakdown
  - Bike ID and bike type
  - Details status: complete, error, collapsed/no-details
- Add a markup/selector version marker so missing expected structures produce a structured parse error, not a crash.
- Keep `parser/divvy.py` as a CLI wrapper that writes legacy `output.csv` in the current directory.

**Verification**:
- `data/single.html` → 1 complete ride.
- `data/double.html` → 2 complete rides.
- `data/24_hist.html` → cards: complete, error, and collapsed/no-details.
- Confirm legacy CLI still writes `output.csv` when run from the repo root.

### Phase 3 — Cleaning and normalization rules
- Convert dates/times/durations/prices to typed values.
- Define validation rules:
  - Complete ride: required start/end station and times.
  - Error card: quarantine, do not treat as a valid ride.
  - Collapsed/no-details card: quarantine or flag; require the extension to expand cards before capture.
  - Missing start/end: reject or quarantine with a reason.
- Deduplicate imported rides using a composite key (date + start station/time + end station/time) or a hash of the normalized record.
- Record import counts and issues so the UI can explain partial captures.

**Verification**: Re-importing the same file does not create duplicate rides; error/collapsed counts match the parser report.

### Phase 4 — SQLite schema and import pipeline
- Create schema initialization in `app/db.py` (auto-create on first run; optional CLI init command).
- Build `app/ingest.py`: upload HTML → parse with `ride_parser.py` → validate/normalize → insert `imports`, `rides`, `import_issues` transactionally.
- Store raw station strings separately from alias assignments so aliases can change later without corrupting source data.
- Provide optional CSV export for compatibility/debugging; do not use CSV as canonical storage.

**Verification**: Upload `data/24_hist.html` through the app; confirm 901 complete rides imported, 20 error and 9 collapsed issues recorded, and duplicate re-import is rejected/no-op.

### Phase 5 — Station alias management
- Build alias CRUD UI: create/edit custom names.
- Allow multiple raw stations per alias (e.g. home includes several nearby stations).
- Assign each raw station to an alias; default assumption is one alias per station to keep route grouping unambiguous, with reassignment supported.
- Show unmapped stations and let the user map them.
- Store alias assignments in DB; recompute route data when aliases change.

**Verification**: Create "home" with multiple stations; import a ride whose start station maps to "home"; confirm normalized ride links to the alias.

### Phase 6 — Route collection by frequency
- Define routes as ordered start-alias → end-alias pairs (recommended default).
- Aggregate ride counts by route; sort descending by frequency.
- If specs's "shared start and/or end point" means endpoint-only groupings, add separate views grouped by start alias or end alias (open question).
- Show route frequency, example raw stations, and recent/last-seen metadata.
- Recompute after imports or alias edits.

**Verification**: With sample rides and aliases, route counts match expected frequencies and ordering.

### Phase 7 — Review and strike routes
- Build a review page listing routes with strike controls and reason text.
- Persist strike decisions (`route_decisions`) rather than deleting routes.
- Define default semantics: struck routes are excluded from future-needs/cost views but retain historical frequency; allow restoring a struck route.
- Show struck vs active routes clearly.

**Verification**: Strike a route with a reason; confirm it persists, is excluded from active/cost views, and can be restored.

### Phase 8 — Annual cost placeholder
- Build a cost page per route with inputs for annual ride estimate and user-supplied rate fields.
- Do **not** hardcode final Divvy rate logic; specs says details will arrive later.
- Provide a placeholder calculation only when the user supplies a rate (e.g. annual_rides × per_ride_rate) or show a stub message until rates are defined.
- Persist cost inputs; exclude struck routes by default.

**Verification**: Enter annual rides/rate for an active route; confirm placeholder result and persistence. Confirm struck routes are excluded.

### Phase 9 — Web UI integration
- Flask routes/pages:
  - Upload/import
  - Alias management
  - Routes list
  - Review/strike
  - Cost placeholder
- Show import summaries and validation issues.
- Keep the app local/single-user; no auth unless requested.
- Use Jinja templates and minimal client-side JS.

**Verification**: Walk through upload → aliases → routes → review → cost in one session.

### Phase 10 — Extension capture (keep the HTML ripper)
- Keep the extension as the existing generic full-HTML ripper. Do not add Divvy-specific parsing, page detection, structured export, or post-processing logic.
- Keep the Show More and Ride Overview buttons to expand cards and maximize captured data; Rip Page downloads the full HTML. Recommended manual sequence: Show More → Ride Overview → Rip Page.
- Extension output remains HTML. The app handles all extraction, validation, normalization, and DB import after the file is ripped.
- If Chrome is a target, reconcile MV3 `background.scripts` with Chrome's `background.service_worker` requirement; Firefox currently accepts scripts.
- Keep injected-function browser API usage consistent when editing `background.js`.

**Verification**: Capture a Divvy history page in Firefox and Chrome; confirm expandable cards are expanded and the full HTML downloads. Upload the resulting HTML into the app and confirm app-side handling of complete/error/collapsed cards.

### Phase 11 — Tests, docs, and verification
- Add pytest tests for parser, normalization, DB import, aliases, routes, strikes, and cost placeholder.
- Add small committed fixtures for error/collapsed/missing-start cases (do not rely only on gitignored `data/`).
- Update README with the new app workflow and commands; note legacy CLI/CSV behavior.
- Keep `implementation.md` as the plan/decision record.
- No CI exists; add a simple test command and optional CI later if requested.

**Verification**:
```bash
parser/venv/bin/python -m pytest tests
parser/venv/bin/python app/server.py   # local web UI
```

## Build and run commands

- Install dependencies (venv pip script is broken):
  ```bash
  parser/venv/bin/python -m pip install flask pytest
  ```
- Run parser tests:
  ```bash
  parser/venv/bin/python -m pytest tests
  ```
- Legacy CLI parse (writes `output.csv` in current directory):
  ```bash
  parser/venv/bin/python parser/divvy.py data/single.html
  ```
- Run the web app:
  ```bash
  parser/venv/bin/python app/server.py
  ```
- Load extension unpacked:
  - Chrome: `chrome://extensions` → Developer mode → Load unpacked → `web-extension/`.
  - Firefox: `about:debugging#/runtime/this-firefox` → Load Temporary Add-on → pick a file in `web-extension/`.

## Open questions not decided by specs.md or existing code

**Resolved by user direction:** the extension remains the existing full-HTML ripper with card expansion; no Divvy-specific parsing, structured output, or combined capture action. All extraction/normalization happens in the app.

1. **Web stack/framework**: Flask/Jinja/SQLite is recommended, but specs says "app or set of scripts with a web ui" without naming a framework.
2. **DB format/path**: "db file" could mean SQLite, JSON, or another store. Recommended SQLite at `app/data/divvy.db`.
3. **Fields to store**: specs says clean/normalize ride history but does not enumerate fields. Observed fields include price, duration, bike ID/type, and error/collapsed states; decide which are required.
4. **Incomplete/error/collapsed rides**: should they be rejected, quarantined, or retained with flags? Recommended quarantine + import issues.
5. **Alias uniqueness**: specs allows multiple stations per alias, but does not say whether one station may belong to multiple aliases. Recommended one alias per station.
6. **Route definition and frequency window**: is a route an ordered start→end alias pair, or grouped by shared start/end separately? Is frequency all-time or recent? Recommended ordered pair, all-time count, plus optional endpoint views.
7. **Strike semantics**: does striking delete, hide, archive, or only exclude from future needs/cost? Should struck routes be restorable? Recommended status/reason, excluded from future/cost, restorable.
8. **Cost placeholder inputs and formula**: specs will provide rate details later. Decide annual ride estimates, membership/ebike rates, horizon, and whether historical price informs future cost.
9. **Duplicate/re-import behavior**: specs does not define idempotency. Recommended composite-key deduplication.
10. **Date/time timezone and formats**: existing markup has 12-hour times and dates with line breaks; decide local timezone and canonical ISO storage.
11. **Auth/multi-user**: specs speaks of "me"; recommended local single-user app with no authentication.
12. **CSV compatibility**: specs overrides CSV as canonical storage. Decide whether to keep CSV export for legacy/debug use.
13. **Parser selector versioning**: README TODO "date-version this"; specs is silent. Recommended data-testid-first parsing plus a markup version marker.
14. **Upload limits/validation**: specs does not define file size or HTML validation. The 24_hist sample is ~4.8 MB; decide max upload and validation behavior.

## Risks and gotchas

- **Divvy markup drift**: styled-components hashes change; prefer `data-testid` anchors and centralize selectors.
- **Incomplete captures**: `24_hist.html` contains 20 error cards and 9 collapsed/no-details cards. A raw Rip Page without Ride Overview leaves collapsed cards unusable; the app must flag or quarantine them.
- **Chrome MV3 manifest**: current `background.scripts` works for Firefox but Chrome MV3 expects `background.service_worker`.
- **Broken venv pip script**: use `parser/venv/bin/python -m pip`.
- **CSV path coupling**: `divvy.py` writes `output.csv` relative to the current directory; run from repo root for legacy output.
- **Gitignored inputs/outputs**: `data/`, `output.csv`, `parser/venv/`, and web-ext artifacts are not tracked; do not treat local samples as committed fixtures.
- **Extension vs app responsibilities**: the extension only expands cards and rips full HTML; all parsing/normalization/DB logic lives in the app. Do not add extraction logic to the extension.

## Acceptance criteria

- Extension remains the existing full-HTML ripper; Show More/Ride Overview expand cards before Rip Page, and the app handles all parsing/normalization.
- Upload an extension HTML file through the web UI.
- Complete rides are normalized into SQLite; error/collapsed cards are recorded as issues rather than blank rides.
- Custom aliases support multiple stations per name.
- Routes are auto-collected and sorted by frequency using aliases.
- Review page persists strike decisions/reasons and excludes struck routes from future/cost views.
- Cost page stores annual-ride inputs and produces a placeholder result without final rate logic.
- Legacy CLI `parser/divvy.py` still writes `output.csv`.
- Parser and import tests pass with `parser/venv/bin/python -m pytest tests`.
