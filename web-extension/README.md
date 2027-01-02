# Page‑HTML‑Ripper

A minimal Chromium/Firefox extension that expands bike‑share ride cards and
downloads the full HTML of the ride‑history page so the companion
[bikeshare-history-parser](../README.md) app can parse it locally. All three
supported systems — Divvy (Chicago), Citi Bike (New York City), and Capital
Bikeshare (Washington, DC) — are Lyft‑operated portals that serve the same
ride‑history page, so one extension covers every city. It requires Chrome 121+
or Firefox 121+ because the manifest declares both `background.scripts` (used by
Firefox) and `background.service_worker` (used by Chrome).

## Install in developer mode

The extension is not published to a store — load it unpacked from this folder.

### Chrome (and other Chromium browsers)

1. Open `chrome://extensions/`.
2. Turn on **Developer mode** (the toggle in the top‑right corner).
3. Click **Load unpacked** and select this `web-extension` directory — the
   folder that contains `manifest.json`, not a file inside it.
4. Optional: click the puzzle‑piece icon in the toolbar and pin
   **Page‑HTML‑Ripper** so it is easy to reach.

Chrome 121+ is required. The extension stays installed until you remove it.

### Firefox

1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add‑on…**.
3. Select any file in this folder — for example `manifest.json`.

Firefox 121+ is required. A temporary add‑on is removed when the browser
restarts, so repeat these steps after each restart; Chrome keeps the extension
installed, which makes it the easier choice for everyday use. Firefox logs a
harmless warning about the Chrome‑only `offscreen` permission — the extension
still loads and works.

## Rip your ride history

1. Open your ride history page from the extension popup's city buttons —
   **Chicago** (Divvy, <https://account.divvybikes.com/ride-history>),
   **New York City** (Citi Bike, <https://account.citibikenyc.com/ride-history>),
   or **Washington DC** (Capital Bikeshare,
   <https://account.capitalbikeshare.com/ride-history>).
   Sign in with your account if prompted.
2. Click the **Page‑HTML‑Ripper** toolbar icon.
3. Click **Rip All Rides**. The extension loads every ride, expands the ride
   detail cards, and downloads one HTML file.
4. The file lands in your **Downloads** folder, named
   `<page title>-<timestamp>.html` — for example
   `Ride history _ Divvy-1735000000000.html`.

Upload that file in the bikeshare-history-parser app and choose the matching city
system so the import lands in the right workspace (see the
[README](../README.md)).

## Buttons

* **Rip All Rides** — runs Load All Rides → Ride Details → Rip Page
  automatically. This expands everything and downloads the full page in one
  file; it is the button you want.
* **Load All Rides** — clicks the page's "show more" control until every ride is
  loaded, without expanding the detail cards.
* **Ride Details** — expands the ride detail cards and clears any overlays or
  scroll locks, without loading more rides.
* **Rip Page** — downloads the full page HTML immediately, without expanding
  anything first. Only use this when you do not need the expanded ride details.
* **Chicago / New York City / Washington DC** — under “pull up my ride
  history for:”, open the matching ride‑history page (Divvy, Citi Bike, or
  Capital Bikeshare) in a new tab so the rip buttons act on it.

The extension never modifies site content; it only captures the page's
`outerHTML` after expanding ride cards. The download prompts for a save location.

## Browser compatibility

* Chrome 121+ ignores `background.scripts` and uses `background.service_worker`.
* Firefox 121+ uses `background.scripts`; it ignores `background.service_worker`.
* Chrome MV3 service workers cannot create blob URLs, so Chrome downloads HTML
  through the hidden `offscreen.html`/`offscreen.js` document. Firefox downloads
  from its background page directly.
* Firefox may log a warning for the Chrome‑only `offscreen` permission; it is
  ignored and the extension still loads.

## Limitations

* The extension only stores raw HTML — parsing happens in the companion app.
* The **Rip All Rides / Load All Rides / Ride Details** buttons target the Lyft
  bike‑share ride‑history `data-testid` selectors, which all three portals
  (Divvy, Citi Bike, Capital Bikeshare) share. On other pages the expansion
  steps are a no‑op and the buttons simply capture the page, so **Rip Page** is
  the more direct option elsewhere.
* The feature set may change in future releases.

## Contributions

Feel free to open issues or pull requests if you'd like to add features such as
automatic parsing or data export.
