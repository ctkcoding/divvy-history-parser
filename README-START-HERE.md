# Bikeshare History — Start Here

Thank you for downloading Bikeshare History! This app keeps a private copy of
your bike-share ride history — Divvy (Chicago), Citi Bike (New York City), or
Capital Bikeshare (Washington DC) — on your own computer. It reads the HTML
files that the companion browser extension captures, groups nearby stations
("home", "work", …), finds your repeated routes, estimates your yearly riding
cost, and lets you export your map to Google Earth.

**You do not need to install Python, Flask, or anything else.** Everything
the app runs on is inside the folder you downloaded.

---

## 1. Pick the right zip for your computer

| Your computer | Download |
| --- | --- |
| Mac (any recent macOS) | `BikeshareHistory-<version>-macOS.zip` |
| Windows PC | `BikeshareHistory-<version>-Windows.zip` |

Both zips contain the same things:

- the app itself (a folder called `BikeshareHistory-macOS` / `BikeshareHistory-Windows`)
- `README-START-HERE.md` — this file
- `browser-extension/` — the browser extension that captures your rides

## 2. Unzip, then open the app

**Important:** unzip the whole zip first. Keep the folder together — the app
lives inside it and needs its neighbor files. A good habit is to move the
whole unzipped folder somewhere permanent (for example
`Documents/BikeshareHistory`) and leave it there.

**macOS**

1. Double-click `BikeshareHistory-macOS` to open the folder, then double-click
   `BikeshareHistory.app`.
2. The first time, macOS may say the app can't be checked for malware. That
   is expected for unsigned apps: **right-click (or Control-click) the app →
   Open → Open** again. You only do this once.
3. Bikeshare History opens in its own window (no browser needed). To stop the
   app, close that window — or click **Quit** at the bottom of any page.

**Windows**

1. Double-click `BikeshareHistory-Windows` to open the folder, then double-click
   `BikeshareHistory` (the app; it is an application file).
2. Windows may show a blue "Windows protected your PC" box. That is
   expected for unsigned apps: click **More info → Run anyway**. You only do
   this once.
3. Bikeshare History opens in its own window (no browser needed). **Closing
   that window quits the app** — or click **Quit** at the bottom of any
   page.

The app only talks to your own computer (and to one free online lookup
service, explained in step 5). Your ride data never leaves your machine.

## 3. Install the browser extension and capture your rides

You need an account with your bike-share system (Divvy, Citi Bike, or Capital
Bikeshare) and to be signed in to it. Your ride history lives in that system's
account portal (the extension's city buttons open it for you).

**Chrome (recommended)**

1. Open Chrome and go to `chrome://extensions`.
2. Turn on **Developer mode** (switch in the top-right corner).
3. Click **Load unpacked** and choose the `browser-extension` folder from
   your unzipped download. (Select the folder itself, not a file inside it.)
4. Pin the **Page-HTML-Ripper** icon to your toolbar so you can find it.

**Firefox** (works, but the add-on must be re-added after every browser
restart — Chrome is easier for everyday use)

1. Go to `about:debugging`, click **This Firefox**, then **Load Temporary
   Add-on…**, and choose `browser-extension/manifest.json`.

**Capture**

1. Open your ride history page: click the extension's toolbar icon and press
   the city button — **Chicago** (Divvy), **New York City** (Citi Bike), or
   **Washington DC** (Capital Bikeshare). Sign in if prompted.
2. Click the **Rip All Rides** button the extension added. It expands
   everything and downloads one HTML file.
3. The file lands in your **Downloads** folder, named after the page, like
   `Ride history _ Divvy-1735000000000.html`. You'll upload that file
   next.

## 4. Upload your ride history

1. In the app window, make sure you're on the **Upload** step. If you need
   another city system (Divvy / Citi Bike / Capital Bikeshare), use the city
   switcher near the top — the import is stored in that active city's
   workspace.
2. Click **Choose HTML file** and pick the file from your Downloads folder.
3. Click **Upload**. Rides that parsed cleanly become your ride history.
   Anything the app couldn't read shows up on the **Fix data** step, where
   you can fix it into a ride or discard it. The Upload readiness card shows
   how many ride cards and station names still need attention.

## 5. Fix data, then explore

The **Fix data** step owns two queues: ride cards needing fixes and station
names needing locations.

- Most station names get their map location automatically from your system's
  station list built into the app — **no internet needed**.
- On the **Fix data** step you can also download an **offline locations**
  pack for your city once (about 24–55 MB, verified). With it installed, the
  app answers address-style lookups and known station names offline, and uses
  the free online service photon.komoot.io only for names it cannot resolve
  offline. Without the pack, lookups use the online service (needs internet).
- A few unusual names may need a lookup: click **Look up location** in the
  Stations needing locations queue. If the online service says it is busy,
  wait a minute and try again; you can also type the coordinates by hand or
  place the pin on the map.
- When the Fix data page says **Nothing to fix**, move on to **Explore**.
  The filter row above the map controls both the map and the data views:
  your individual rides, repeated routes, and station groups.

## 6. Take your map to Google Earth or Google My Maps

On the **Explore** step, use **Take your map with you**:

- **KML for Google Earth** — open the downloaded `.kml` file in the Google
  Earth desktop app. You'll see a folder of stations and a folder of routes.
- **GeoJSON for Google My Maps** — in Google My Maps, create a new map →
  **Import** → choose the `.geojson` file.

## 7. See your yearly riding cost

The **Cost** step builds one annual riding-cost prediction using your newest
full calendar year (or an average of up to two annualized years when a newer
partial year has at least 45 days of data) and the active city's published
rates — Divvy (Chicago), Citi Bike (New York City), or Capital Bikeshare
(Washington DC). Set the membership, bike-mix, and parking choices, then press
**Generate cost prediction**. Less-common settings live under **More
assumptions**, and the rate reference sits below the result. A short data
window shows a low-data alert, and each city workspace keeps its own saved
settings.

## 8. Where your data lives

Your rides are stored per city — one database file per system (Chicago is
`divvy.db`, New York City is `citibike.db`, Washington DC is
`capitalbikeshare.db`) — inside your **BikeshareHistory** folder in your home
directory (`C:\Users\you\BikeshareHistory` on Windows, `/Users/you/BikeshareHistory` on
macOS). To back everything up, copy that folder. The **Upload** page has an
**Open my data folder** button that takes you straight there.

- **Start over** clears the wizard's steps but keeps your data.
- **Quit** (bottom of any page) stops the app; closing the app window also
  quits it.

### Troubleshooting

- **"Can't open the app" / malware warning** — see the right-click→Open (macOS)
  or More info→Run anyway (Windows) steps above.
- **Nothing happens when I double-click** — make sure you kept the unzipped
  folder together and that you're running the app *inside* it, not a copy of
  a single file moved somewhere else.
- **The page won't load** — the app may already be closed (you closed the
  window / clicked Quit). Open it again; it reuses the same address.
- **Location lookup fails** — check your internet connection, or wait a
  minute if the free service is busy. Downloading the city's offline
  locations pack from the Fix data step lets address-style lookups and
  known station names resolve without internet.
- **Upload says the file is too large or invalid** — use the HTML file the
  extension downloaded (not a "Save Page As" or PDF version).

Questions or bugs? Open an issue on the project's GitHub page with the
version shown at the bottom of this file's release notes and what happened.
