# Page‑HTML‑Ripper

This is a minimal Chromium/Firefox extension that downloads the full HTML source of the current page, prompting for a save location. It requires Chrome 121+ or Firefox 121+ because the manifest declares both `background.scripts` (used by Firefox) and `background.service_worker` (used by Chrome).

## Installation (Unpacked)

1. **Chromium/Chrome**
   * Open `chrome://extensions/`.
   * Enable *Developer mode*.
   * Click *Load unpacked* and select the `web-extension` directory.

2. **Firefox**
   * Open `about:debugging#/runtime/this-firefox`.
   * Click *Load Temporary Add‑on* and pick any file in `web-extension` (e.g., `manifest.json`).

The toolbar icon appears. Clicking it opens a small popup with **Rip All Rides**, **Load All Rides**, **Ride Details**, and **Rip Page** buttons.

Press **Rip All Rides** to expand every ride card and download the page HTML. **Rip Page** downloads immediately without expanding.

## Browser compatibility

* Chrome 121+ ignores `background.scripts` and uses `background.service_worker`.
* Firefox 121+ uses `background.scripts`; it ignores `background.service_worker`.
* Chrome MV3 service workers cannot create blob URLs. Chrome downloads HTML through the hidden `offscreen.html`/`offscreen.js` document. Firefox downloads from its background page as before.
* Firefox may log a warning for the Chrome-only `offscreen` permission; it is ignored and the extension still loads.

## Usage

* **Rip All Rides** runs Load All Rides, Ride Details, then captures the full HTML automatically. Use this to ensure every ride card is expanded before the page is ripped.
* **Load All Rides** loads all rides.
* **Ride Details** expands ride cards and cleans up overlays/scroll locks.
* **Rip Page** downloads the full HTML immediately without expanding first; use it only when expanded ride details are not needed.
* The extension does **not** modify any site content; it merely captures the outer HTML of the page.
* It works with any page that can be fully loaded in the browser.
* The download prompts for a save location and is named `<page‑title>-<timestamp>.html`.

## Limitations

* The extension has no advanced parsing capabilities – it simply stores the raw HTML.
* The feature set may change in future releases.

## Contributions

Feel free to open issues or pull requests if you’d like to add features such as automatic parsing or data export.
