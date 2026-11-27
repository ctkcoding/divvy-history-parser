# AGENTS.md

## Project shape
- `web-extension/` is a standalone Chromium/Firefox page-HTML ripper; `parser/divvy.py` is the only parser script. No web app, database, test suite, lint config, or CI exists.
- `specs.md` is a roadmap (upload/normalize rides, custom station names, route review, cost estimate), not implemented. Do not treat it as current architecture.
- The extension downloads the full page `outerHTML`; `divvy.py` scans the whole document for `Components__Wrapper` cards, so wrapper-only fragments and full-page downloads both parse.
- `data/*.html` are local, gitignored samples for manual verification. `data/double.json` is exploratory html-to-json output; the parser reads HTML only.

## Commands
- Parse from the repo root: `parser/venv/bin/python parser/divvy.py data/single.html`.
- `csv_file` is hardcoded to `output.csv` relative to the current directory. Run from the repo root to update root `output.csv`; running from `parser/` creates `parser/output.csv`.
- The venv has bs4/pandas/numpy/html-to-json installed, but there is no requirements file. `parser/venv/bin/pip` is broken (its shebang and `pyvenv.cfg` point to `/Users/example/...`); use `parser/venv/bin/python -m pip install ...` instead. `parser/venv/bin/python` works.
- Verification is manual: run against `data/single.html`/`data/double.html` and inspect `output.csv`. There are no automated tests.

## Extension workflow
- Load unpacked from `web-extension/` in Chrome (`chrome://extensions`) or as a temporary add-on in Firefox (`about:debugging`).
- To capture usable data: click **Load All Rides** (load all rides), then **Ride Details** (expand each card — parser needs the expanded Start/End details), then **Rip Page**. Downloads are named `<sanitized page title>-<timestamp>.html`.
- `manifest.json` is MV3 but declares `background.scripts`. Chrome MV3 expects `background.service_worker`, so Chrome may reject/ignore this background setup; Firefox accepts scripts.
- `background.js` uses `api = browser || chrome` at top level, but injected `runShowMore`/`runRideOverview` functions call `chrome.runtime.sendMessage` directly. Account for both browser paths when editing them.
- `web-extension/web-ext-artifacts/page-html-ripper-1.0.xpi` is a packaged artifact, not source.

## Fragile parser selectors
- `divvy.py` depends on Divvy's styled-components hashed classes (`sc-cx1xxi-0 eOzbdu`, `Components__Start-sc-1yewqdd-0 bSShsJ`, `Components__TextMuted-sc-19oq86k-0 bepYxb`, etc.). These hashes change when Divvy rebuilds the page; the README already TODOs “date-version this.” Re-check selectors against a fresh download before debugging missing fields.
- When no wrapper cards are found, the script writes the header row and exits 1. Trips without a start block still get a row with blank start/end fields.
