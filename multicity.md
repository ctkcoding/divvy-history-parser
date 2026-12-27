# Multi-city plan: Chicago + NYC (Citi Bike) + Washington DC (Capital Bikeshare)

Status: plan only — no code changes yet. Chicago's existing archives, database, and
behavior stay exactly as they are; NYC and DC are additive.

## 1. Feasibility verdict

**Yes — feasible, and mostly plumbing.** Divvy, Citi Bike, and Capital Bikeshare are all
Lyft-operated systems whose account portals (`account.divvybikes.com`,
`account.citibikenyc.com`, `account.capitalbikeshare.com`) serve the *same ride-history
single-page app*. The extension rips `outerHTML` and `parser/ride_parser.py` keys off
`data-testid` anchors (`DATA_TESTID_RIDE_OVERVIEW_CARD`,
`DATA_TESTID_RIDE_DETAILS_CONTAINER`, `DATA_TESTID_RIDE_DETAILS_INFO`,
`DATA_TESTID_RIDE_DETAILS_ERROR`) with styled-components class fallbacks, so the same
capture flow and parser should work on all three portals. Phase 0 verifies that claim
against real captures before anything else is built.

Everything Chicago-specific that needs a per-city twin:

| Kind | Chicago (keep as-is) | NYC (new) | DC (new) |
|---|---|---|---|
| Ride-history URL | `https://account.divvybikes.com/ride-history` | `https://account.citibikenyc.com/ride-history` | `https://account.capitalbikeshare.com/ride-history` |
| Database | `app/data/divvy.db` | `app/data/citibike.db` | `app/data/capitalbikeshare.db` |
| Full map archive (z10–15, host-mounted, gitignored) | `app/data/chicago.pmtiles` | `app/data/nyc.pmtiles` | `app/data/dc.pmtiles` |
| Simple-app archive (z11–13, committed) | `app/data/simple/chicago_simple.pmtiles` | `app/data/simple/nyc_simple.pmtiles` | `app/data/simple/dc_simple.pmtiles` |
| Station snapshot CSV (committed) | `app/data/divvy_stations.csv` | `app/data/citibike_stations.csv` | `app/data/capitalbikeshare_stations.csv` |
| Photon geocoder data | `photon_data/` (Chicago-filtered) | shared multi-region DB (see §6) | shared multi-region DB (see §6) |
| Pricing model | `pricing.md` / `app/pricing.py` | TBD phase (§8) | TBD phase (§8) |

Verified facts (checked 2026-12-26):

- Citi Bike GBFS `https://gbfs.citibikenyc.com/gbfs/en/station_information.json` — live,
  **2,521 stations**, lat 40.6112–40.9124, lon −74.0981…−73.8323 (covers all five boroughs,
  Jersey City, Hoboken, Newark edge, north to the Bronx).
- Capital Bikeshare GBFS `https://gbfs.capitalbikeshare.com/gbfs/en/station_information.json`
  — live, **883 stations**, lat 38.7110–39.1258, lon −77.4194…−76.8255 (DC + Arlington +
  Alexandria + Bethesda/Silver Spring + Fairfax edge).
- Divvy also has GBFS (`https://gbfs.divvybikes.com/gbfs/en/station_information.json`), so one
  snapshot-builder script can serve all three; Chicago's committed Socrata-derived
  `divvy_stations.csv` stays untouched as the default snapshot.
- GBFS station `name` values match ride-history station strings nearly verbatim (same
  operating backend), so the existing snapshot-exact + canonical-variant matching in
  `app/geo.py` resolves the vast majority of NYC/DC stations fully offline, before Photon.

## 2. Architecture decision: per-city workspaces (recommended)

Each city gets its **own SQLite database + tile archive + station snapshot**, selected by a
session-level "active city". The upload picker both labels the import *and* switches the
active city to the chosen system.

Why per-city databases rather than one blended database with an `imports.city` column:

- Near-zero schema/query churn. `station_locations` is keyed by `station_raw` (PK), aliases
  are global, and routes are rebuilt over all rides — blending cities means "Broadway & W
  41 St"-style names could collide across systems (the PK would force one coordinate onto two
  different stations), every route/alias/cost/patterns query needs city scoping, and a user's
  "home" alias could silently mix cities.
- "Separate archives" is what the user asked for: NYC rides live in NYC's DB with NYC tiles
  and NYC stations; Chicago's existing files are literally never rewritten.
- Per-city Cost/Explore numbers fall out naturally; the Explore import dropdown automatically
  only lists that city's imports.
- The simple app just keeps three DB files in `~/DivvyHistory` (and three tile archives
  bundled).

Trade-off (accepted): no cross-city aggregate views (e.g. combined cost across all three
cities). If those ever matter, a later read-only aggregation layer can open all three DBs;
a single blended DB is the alternative that was rejected (rewrite scope + name collisions).

**City keys and labels (single source of truth — new `app/cities.py`):**

| key | label | system name | db file | full tiles | simple tiles | stations CSV | Photon bias |
|---|---|---|---|---|---|---|---|
| `chicago` | Chicago | Divvy | `divvy.db` | `chicago.pmtiles` | `chicago_simple.pmtiles` | `divvy_stations.csv` | bbox `(-87.95, 41.60, -87.50, 42.15)`, center `(41.88, -87.63)`, city `Chicago`, state `IL` (existing `geo.CHICAGO_*` values) |
| `nyc` | New York City | Citi Bike | `citibike.db` | `nyc.pmtiles` | `nyc_simple.pmtiles` | `citibike_stations.csv` | bbox `(-74.15, 40.55, -73.78, 40.98)`, center `(40.7549, -73.9840)`, city `New York`, state `NY` |
| `dc` | Washington, DC | Capital Bikeshare | `capitalbikeshare.db` | `dc.pmtiles` | `dc_simple.pmtiles` | `capitalbikeshare_stations.csv` | bbox `(-77.25, 38.71, -76.83, 39.13)`, center `(38.8977, -77.0365)`, city `Washington`, state `DC` |

`Country = US` for all three. Default active city = `chicago` (preserves today's behavior for
existing users and databases).

## 3. Phase 0 — parser validation (must run first)

1. With the current extension, sign in to `account.citibikenyc.com/ride-history` and
   `account.capitalbikeshare.com/ride-history`, click **Rip All Rides** on each (Chicago
   capture already exists under `data/`).
2. Parse both captures with the existing parser:
   `parser/venv/bin/python -c "from parser.ride_parser import parse_rides, parse_report; ..."`
   — expect complete/error/collapsed counts with zero `parse_error` records.
3. If testids differ on either system, add fallback selectors before continuing; if they
   match (expected), redact and commit small synthetic fixtures per city
   (`tests/fixtures/nyc_complete.html`, `tests/fixtures/dc_complete.html` patterned on the
   existing fixtures) so CI covers all three markup paths.
4. Record findings in `implementation.md`.

`ingest.validate_html` looks only for `<html`/`<body`/`CARD_TESTID`/`WRAPPER_CLASS`, and the
"No ride cards found" message wording ("Divvy ride cards") needs a neutral rewrite ("ride
cards") — copy-only change.

## 4. Phase 1 — browser extension (small, fully specced)

Replace the single **"Open Divvy ride history"** button in `web-extension/popup.html` with:

- One line of text: `pull up my ride history for:`
- Below it, a row of three **smaller** buttons: `Chicago`, `New York City`, `Washington DC`
  linking to the three URLs in §1 (same `api.tabs.create` pattern as the current handler).

Changes:

- `popup.html`: new `.cityLinks` block (a `<p>`/label + flex row of three buttons, styled
  smaller than `#openDivvyBtn` currently is — reuse the current secondary-button styling at
  reduced font size). Remove `#openDivvyBtn`.
- `popup.js`: replace the single `RIDE_HISTORY_URL` handler with a data-driven one
  (`<button data-url="...">` + one delegated click listener, keeping the current
  try/catch + `result.catch` safety).
- `manifest.json`: bump `version` to `1.1`. No permission changes — `host_permissions` is
  already `<all_urls>`, so all three portals are covered.
- `web-extension/README.md`: mention all three supported systems.
- Rebuild the Firefox artifact `web-ext-artifacts/page-html-ripper-1.1.xpi` (the 1.0 file is
  stale) if it's still distributed.

No changes needed to `content.js`/`background.js`/`offscreen.js` beyond Phase 0 confirmation —
they are testid-driven and host-agnostic. Downloads keep naming from the page title (all three
portals title identically).

## 5. Phase 2 — app: city registry, upload picker, session wiring

### 5.1 `app/cities.py` (new)

Frozen registry keyed by `chicago|nyc|dc`: display label, system name, ride-history URL, DB
filename, full/simple tile filenames, stations CSV filename, Photon query constants (bbox /
center / city / state / country), and per-city timezone label (`America/Chicago`,
`America/New_York`, `America/New_York` — display wording only; ride timestamps stay raw local
strings exactly as today, which is safe because each DB holds one city).

### 5.2 Database

- No breaking schema change. Keep `app/data/divvy.db` for Chicago.
- Add `imports.city TEXT NOT NULL DEFAULT 'chicago'` via an additive ALTER migration in
  `app/db.py` (same style as `migrate_rides_columns`). With per-city DBs the column is
  denormalized labeling, but it makes later merging/auditing trivial and lets shared views
  label rows. `ingest.ingest_html(...)` gains a `city: str = "chicago"` parameter, writes it,
  and the dedupe/no-op check (`html_hash UNIQUE`) stays per-DB (unchanged behavior).
- `station_locations.source` CHECK keeps its four values: `'divvy_snapshot'` is reinterpreted
  as "bundled system snapshot" for all cities (avoids a table rebuild); note the semantics in
  `db.py` instead of renaming the value.

### 5.3 `app/server.py`

Today everything is resolved at import time:
`DB_PATH = os.environ.get("DIVVY_DB_PATH", ...)` (server.py:75) and
`PMTILES_PATH = ...chicago.pmtiles` (server.py:77–79). Make them *active-city* resolution:

- `active_city()` reads `session["city"]`, validates against `app/cities.py`, defaults
  `chicago`.
- `db_conn()` and every `db_path=DB_PATH` call site (upload, `issue_clean`, `issue_discard`,
  `/data/open` target folder) resolve the active city's DB. Issue IDs are per-DB, so the
  city must come from the session consistently.
- Tile route: keep `/map/tiles/chicago.pmtiles` as-is for Chicago and compatibility, add
  `/map/tiles.pmtiles` (and `/map/tiles/<city>.pmtiles` validation pass-through) that serves
  the *active* city's configured archive (single `PMTILES_FILES` dict resolved the same way).
  Range-request handling is reused unchanged.
- Zoom clamping: `pmtiles_zoom_bounds` already reads the archive header — just run it against
  the active archive; nothing else changes.
- Map-toggle (Photon start/stop), lookup route defaults (server.py:932–961) and
  `geo.CHICAGO_*` uses switch to active-city constants.
- All page renders gain `city=<config>` (plus `cities=<list>` for the picker/switcher).

### 5.4 Upload page = the picker

`app/templates/upload.html` upload form gains a required city control alongside the file
input — a `<select>` (or radio group) of the three systems, default = current active city:

```
City system … [ Chicago (Divvy) | New York City (Citi Bike) | Washington DC (Capital Bikeshare) ]
```

`POST /` (upload handler, server.py:282):

- reads `city`, validates (invalid → flash + redirect, no import),
- sets `session["city"]` to it,
- imports into that city's DB via `ingest_html(..., city=city)`,
- then continues to redirect to index (now rendering the picked city's workspace).

Also add a compact **city switcher** (GET form, hidden `city` field, three small buttons —
Chicago / NYC / DC) near the wizard bar on Upload/Explore/Cost so users can browse another
city's archive without uploading. Switching cities preserves `wizard_visited` as-is.

Import tables (Upload page + Explore import dropdown) label the city; with per-DB imports the
label is constant per view but shown for clarity.

### 5.5 Test coverage (Phase 2)

- `test_db.py`: migration adds `imports.city`; fresh DB has it.
- `test_ingest.py`: `ingest_html(..., city="nyc")` stamps the column; default stays chicago.
- `test_server.py`: posting with `city=nyc` creates/opens `citibike.db` (tmp path override)
  and sets the session; invalid city flashes and doesn't import; switcher updates session;
  Chicago-flow regression unchanged.

## 6. Phase 3 — per-city assets (tiles + station snapshots)

### 6.1 Station snapshot CSVs

New `scripts/build_station_snapshots.py` (+ wrapper `scripts/build_station_snapshots.sh`):

- Fetches the three GBFS `station_information.json` feeds, writes CSVs with the **same
  columns `geo.load_divvy_snapshot` already reads** (`station_name,latitude,longitude`, plus
  `id`, `short_name`, `capacity` kept for provenance — extra columns are ignored):
  `app/data/citibike_stations.csv`, `app/data/capitalbikeshare_stations.csv` (committed).
- `--divvy` optional mode writes a refreshed Divvy CSV to a scratch path; **never overwrites
  the committed `divvy_stations.csv`**.
- Deterministic sort, dedupe by name (drop exact-duplicate names only; numbered variants are
  kept and stay ambiguous by existing rules), count printed for review.
- `geo.load_divvy_snapshot(path)` generalizes to `load_station_snapshot(city)` selecting
  `CityConfig.stations_csv`; `sync_station_locations` uses the active city's snapshot.

### 6.2 Full archives (zoom 10–15, host-mounted)

Parameterize `scripts/build_pmtiles.sh` with `CITY=chicago|nyc|dc` (per-city default
`BBOX`/`OUTPUT`; Chicago's defaults unchanged). Using the same "bounding box of a 20-mile
circle, rounded outward" precedent as Chicago:

```sh
# NYC — 20 mi around midtown (40.7549, -73.9840) → (-74.366,40.465,-73.603,41.044)
CITY=nyc scripts/build_pmtiles.sh
# DC — 20 mi around the White House (38.8977, -77.0365) → (-77.407,38.608,-76.666,39.187)
#      widened west to -77.420 so the −77.4194 Fairfax-edge station is inside
CITY=dc scripts/build_pmtiles.sh
```

Outputs `app/data/nyc.pmtiles` / `app/data/dc.pmtiles`; same pinned
`https://build.protomaps.com/20261216.pmtiles` source and `PMTILES_BIN` requirement.

Size expectations: NYC z10–15 tiles are much denser than Chicago's — plan for roughly
150–300 MB per file (Chicago is 86 MB for reference). These stay **host-mounted and
gitignored** (widen `.gitignore` from `app/data/chicago.pmtiles` to `app/data/*.pmtiles`; the
committed simple archives live in `app/data/simple/` and are unaffected). If NYC's archive is
unwieldy locally, `MAXZOOM=14` cuts it roughly to a third at visibly coarser detail — a local
option, not a default.

### 6.3 Simple-app bundles (zoom 11–13, committed)

Parameterize `scripts/build_simple_pmtiles.sh` the same way (`CITY=nyc|dc|chicago`;
per-city tile ranges + verification lists; Chicago defaults unchanged). Tile ranges computed
from the live station extents + ~3.5-mile margin, tile-aligned exactly like the Chicago
script (single inset bbox → one tile pyramid):

| city | z13 tile range | tiles z11/z12/z13 | inset bbox (extract) | est. size |
|---|---|---|---|---|
| nyc | x 2408–2417, y 3072–3084 | 12 / 35 / 130 = 177 | `-74.17958750,40.54730023,-73.74033438,40.97979807` | ~10–18 MB |
| dc | x 2332–2349, y 3125–3141 | 25 / 81 / 306 = 412 | `-77.51943125,38.61697046,-76.72861563,39.19810535` | ~15–20 MB |

(DC's z13 range is wide because the system sprawls east–west across NoVA; shrink the margin
or the range if bundle size matters.) Both committed alongside
`chicago_simple.pmtiles`; the repo gains roughly +25–35 MB of binaries — flagging this since
the only committed tile artifact today is 7 MB. If that's unacceptable, the fallback is
CI-time extraction (needs network + pmtiles CLI in CI, which was deliberately avoided for
v0.0.2/v0.0.3's silent-map-exclusion bug — prefer keeping committed artifacts).

### 6.4 Bundling & runtime resolution

- `scripts/simple.spec`: bundle **all present** simple archives
  (`app/data/simple/*_simple.pmtiles` → `app/data/simple/`) and the two new station CSVs into
  `app/data` alongside `divvy_stations.csv`. Keep the `DIVVY_WITH_MAP=0` force-exclude;
  missing files are skipped as today.
- `app/simple.py::_bundle_tiles` (simple.py:59–71): resolve a **dict of city → path**
  (`app/data/simple/<city>_simple.pmtiles`, falling back to `<city>.pmtiles`), env
  `PMTILES_PATH` continues to mean "force this one archive for every city" (documented
  limitation). map-enabled becomes per-city (`map_enabled` for the active city, stored in that
  city's DB `app_settings`); Explore's no-tiles hint branches per-city.
- `app/static/map.js` (line 619), `aliases-map.js` (line 62), `review-map.js` (line 62):
  switch the `pmtiles://` client URL to `/map/tiles.pmtiles` (active archive). Zoom
  min/max come from the per-page `data-min-zoom`/`data-max-zoom` already — unchanged.
- Vendored theme/sprite/fonts are city-agnostic — unchanged.
- `compose.yaml`/`Containerfile`: the `app/data` mount already covers the new gitignored
  archives; only comment/doc updates (overlay mount line for `chicago.pmtiles` becomes one of
  three; consider mounting the directory instead of the single file overlay).
- `scripts/smoke_simple.py`: keep the Chicago tile byte-compare; add per-city tile range
  assertions (`pmtiles show` header zooms) for the other two bundles; `--no-tiles` behavior
  unchanged.

## 7. Phase 4 — geocoding per city

- Query parameters: replace `geo.CHICAGO_*` in `geo.py` (`geocode_*` helpers, lines ~495–540,
  and the bbox fallbacks at ~822/929/1160/1271) and in server.py's lookup route with active
  `CityConfig` values. The resolution ladder (snapshot → canonical variants → Photon
  `/structured` → Chicago-biased `/api` fallback) becomes system-snapshot + city-biased, same
  order. The "No Chicago address match from Photon" error string becomes per-city.
- **Full-mode Photon**: today `photon_data/` is Chicago-only (`scripts/build_photon_db.sh` +
  `scripts/filter_photon_dump.py` filter to the Chicago bbox). Recommended: generalize the
  filter script to a **list of region bboxes** (Chicago + NYC + DC, same pinned USA dump) and
  import once into the existing single `photon_data/` — one Photon server, per-city biasing at
  query time (Photon already receives bbox/city params; index membership is all it needs).
  Expected index ~2.5–3× current size (685k Chicago docs → maybe ~1.5–2M docs; plan for a
  ~500 MB–1 GB DB and a beefier `opensearch.yml` watermark config unchanged). Rebuild command
  documented; the old Chicago-only DB keeps working for Chicago-only users until rebuilt.
  (Rejected alternative: three separate Photon DBs — 3× Java processes and 600 MB+ of local
  index; pointless in query-time-bias designs.)
- **Simple mode**: `RemoteGeocoder` (public Photon) already covers the whole US — only the
  per-city query params from above apply; no new host, throttle/backoff unchanged.
- Unlocated stations for NYC/DC use the existing Stations-to-map lookup/manual-override UI
  unchanged (ajax row removal, `/map/data.json` refresh).

## 8. Phase 5 — UI copy, branding, and pricing (deliberately last)

- Neutral copy pass: "Divvy ride cards", welcome modal title ("Welcome to Divvy History"),
  simple-app checklist copy ("open divvy.com"), and README-START-HERE steps become per-city
  or generic ("your bike-share account page" + per-system name from the registry).
- Friendly date display wording: keep raw local strings; label per-city timezone
  (`Chicago-local` → per `CityConfig.timezone_label`). No timezone math anywhere — all three
  ride timestamps are already wall-clock local, and per-city DBs keep timelines pure.
- **Cost**: `pricing.md`/`app/pricing.py` rates (Divvy $143.90/$99, e-bike cap windows,
  Chicago 15% tax + parking fees) are Divvy-specific. Citi Bike and Capital Bikeshare have
  different single-ride/member/e-bike terms that must be verified from each operator's
  published pricing before modeling. Interim behavior: Cost page shows a per-city TBD banner
  for `nyc`/`dc` (rates shown but clearly flagged as Chicago defaults, or Cost hidden for
  those cities — decide during this phase). Follow-up sub-phase: per-city rate tables in
  `pricing.py` (keyed by city), parking-share/tax per jurisdiction (NYC 6.375% + DC 6% sales
  tax — verify applicability to bike-share), observed parking prevalence per city.

## 9. Execution order & acceptance checklist

1. **Phase 0** — real captures parse clean for NYC and DC; fixtures committed; notes in
   `implementation.md`.
2. **Phase 1** — extension popup shows one line + three small buttons; each opens the right
   portal in a new tab; Chrome + Firefox load; artifact rebuilt.
3. **Phase 2** — upload picker routes imports to the right DB per city; switcher browses
   cities; Chicago flows byte-for-byte unchanged (session default = chicago; existing
   `divvy.db` untouched); full pytest green.
4. **Phase 3** —
   - `parser/venv/bin/python scripts/build_station_snapshots.py` writes both CSVs; spot-check
     10 NYC/DC rides resolve via snapshot (no Photon needed).
   - `CITY=nyc scripts/build_pmtiles.sh` / `CITY=dc ...` produce working host archives; map
     renders each city with correct zoom clamps from headers.
   - `CITY=nyc scripts/build_simple_pmtiles.sh` / `CITY=dc ...` verify tile counts
     (177/412 ± margin tweaks) and edge-adjacency absence; bundles committed.
   - Simple build bundles all three archives + CSVs; smoke test green on macOS + Windows.
5. **Phase 4** — rebuilt 3-region Photon DB serves Chicago + NYC + DC lookups
   (`/status` green); NYC/DC address-style lookups resolve; simple-mode remote lookup per city.
6. **Phase 5** — copy audit done; Cost behavior for NYC/DC decided (TBD banner acceptable for
   first ship); docs (`AGENTS.md`, `README.md`, `specs.md`, `implementation.md`,
   `README-START-HERE.md`) updated in the same PR series.

Regression guard throughout: run `parser/venv/bin/python -m pytest tests` and keep every
existing Chicago test passing without edits to Chicago fixtures/paths.

## 10. Risks and open questions

- **Markup drift** between Lyft portals (testids assumed shared) — Phase 0 de-risks; parser
  fallbacks or per-system selector overrides live in `ride_parser.py` only if needed.
- **NYC full archive size** (150–300 MB) — host-mounted/gitignored, but document disk needs;
  `MAXZOOM=14` escape hatch.
- **Committed simple-bundle growth** (+~25–35 MB across two new archives) — accepted by
  default; CI intentionally avoids network tile fetches, so committed artifacts stay.
- **Station-name collisions across systems** — structurally impossible with per-city DBs;
  revisit only if a blended cross-city view is ever requested.
- **Pricing correctness for NYC/DC** — explicitly a TBD phase; no modeled numbers ship for
  those cities until rates are verified against operator pricing pages.
- **Photon rebuild cost** — the 3-region rebuild re-downloads the pinned USA dump (~5 GB
  scratch); Chicago-only users can defer until they geocode NYC/DC.
- **Simple-app first-run copy** — "Start here" checklist must present city selection up front
  ("open your system's ride-history page" per city) — copy-only, Phase 5.
- **`/wizard/reset`** keeps the intro flag; decide whether reset also resets active city to
  chicago (recommend: no — city is orthogonal to progress).
