# divvy-history-parser

Parse, normalize, and review my Divvy ride history locally.

## Summary

1. **Browser extension** — a generic page-HTML ripper that expands Divvy ride cards and downloads the full page HTML.
2. **Parser** — `parser/ride_parser.py` extracts structured ride records from the downloaded HTML. The legacy `parser/divvy.py` CLI/CSV workflow has been retired.
3. **Local Flask app** — uploads extension HTML into SQLite, manages station aliases, aggregates routes by frequency, supports route review/striking, quarantines import issues, and provides a cost placeholder.

## Extension workflow

Load the unpacked extension from `web-extension/`:

- Firefox: `about:debugging#/runtime/this-firefox` → Load Temporary Add-on → pick a file in `web-extension/`.
- Chrome: `chrome://extensions` → Developer mode → Load unpacked → `web-extension/`. Chrome 121+ and Firefox 121+ are required; the MV3 manifest declares both `background.service_worker` (Chrome) and `background.scripts` (Firefox).

Use **Rip All Rides** to run Load All Rides → Ride Details → Rip Page automatically. Manual **Load All Rides**, **Ride Details**, and **Rip Page** buttons remain available. Downloads are named `<sanitized page title>-<timestamp>.html`.

## App usage

Install dependencies with the venv Python (the venv `pip` script is broken):

```bash
parser/venv/bin/python -m pip install -r requirements.txt
```

Run the local web app:

```bash
parser/venv/bin/python app/server.py
```

The SQLite database lives at `app/data/divvy.db` and is gitignored. Upload the latest extension capture (`data/2026/Ride history _ Divvy-1735000000000.html` when present) through the web UI. The pages are:

- **Upload** — import HTML, show import counts, and explain complete/error/collapsed/duplicate handling.
- **Aliases** — create/edit custom names and map multiple raw stations to one alias; each station belongs to exactly one alias.
- **Routes** — unordered location pairs (aliases or unmapped stations) sorted by all-time frequency, with endpoint filters for either endpoint type, direction-specific ride counts, first/last seen derived from ride start times in Chicago local time, and pagination at 200 routes per page. The endpoint dropdown combines aliases and unmapped stations, ranked by trip count and showing trip/route counts.
- **Review** — strike routes with reasons (undoable); unmapped-involved routes are included, and historical frequency remains visible. Paginated at 200 routes per page.
- **Issues** — review quarantined error/collapsed/missing/duplicate cards against parsed previews and raw HTML snippets; clean or discard them.
- **Cost** — a stub (“Under construction”) that excludes struck routes from the future-needs view, with no rate logic yet. Paginated at 200 routes per page.
- **Alias mapping confirmation** — when mapping, reassigning, or unmapping a station would change struck routes, a confirmation dialog asks whether to migrate or discard those strike decisions before committing.

Date/time values are stored as raw strings under the Chicago/Central US assumption; no timezone conversion or daylight-saving handling is performed. The app is local/single-user with no authentication.

## Containerized app

Build the image from the repo root. Docker needs `-f Containerfile`; Podman picks up `Containerfile` directly.

Docker:

```bash
docker build -f Containerfile -t divvy-history-parser .
docker run --rm -p 5050:5000 \
  -v "$PWD/app/data:/app/app/data" \
  divvy-history-parser
```

Podman:

```bash
podman build -t divvy-history-parser .
podman run --rm -p 5050:5000 \
  -v "$PWD/app/data:/app/app/data" \
  divvy-history-parser
```

Open `http://localhost:5050/`. The host port is 5050 because macOS Control Center already listens on port 5000. Mounting `app/data` persists `divvy.db`; without the mount the database is ephemeral inside the container. The container runs the Flask CLI on `0.0.0.0:5000` without debug/reloader.

## Tests

```bash
parser/venv/bin/python -m pytest tests
```

Committed fixtures cover complete, error, collapsed, missing-start, duplicate, route-frequency, endpoint-filter, strike, quarantine, and cost-stub cases. The test suite also validates against the gitignored local captures when they are present.

## Sample data

- `data/2026/Ride history _ Divvy-1735000000000.html` — latest valid full-page capture after Rip All Rides; use this for current parser/app verification.
- `data/2026/divvy_rip_20240115.html` — point-in-time snapshot: first two rides expanded, remaining collapsed; exercises quarantine handling.
- `data/2025/single.html`, `data/2025/double.html`, `data/2025/24_hist.html` — older parser samples. `24_hist.html` contains cards: complete, error, and collapsed/no-details.
- `data/2025/double.json` is exploratory html-to-json output and is not consumed by the parser.
