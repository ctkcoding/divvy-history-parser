This repo should cover two main parts. one is simple and the other has a few linked uses

1. a browser extention to extract ride history data from divvy website
2. a server side app that runs in a docker or podman container and serves a web ui to let me:
- upload the file output by the extension
- use uploaded data to clean up the ride history data and normalize it into a db file
- show a raw ride-data tab with normalized rides and quarantined cards as pulled from the uploaded HTML, filterable by upload, with counts/status badges and pagination
- allow me to set custom names for different start and stop locations (ie home, work, beach, etc)
- custom names should be able to have multiple stations per name since multiple stations can all be near one real-world landmark
- auto collect routes in a list by shared start and/or end point using custom names or unmapped raw locations by frequency
  - route rows show frequency, example raw station names, and first/last-seen metadata; alias-endpoint routes list representative raw stations alongside the alias names
  - routes compare normalized before/after frequency trends against a configurable pivot date (rates as rides/year over archive-span period lengths, ranked tiers over distinct active frequency levels, red shades for more before, green for more after, grey/black for about even)
  - routes support period filters (`all`, `before`, `after` trimming rides and seen dates while trend counts stay full), trend filtering, and endpoint filters, with pagination preserving filters
- a Patterns tab that detects unusually frequent ride windows per route using a Poisson scan over daily windows (3/7/14/30/60/90/180/365 days), baseline per-route long-term rates, minimum 5 rides per window, minimum 1.5× effect ratio, Benjamini-Hochberg FDR at alpha 0.05 across all candidates, merging adjacent significant windows of the same length, selecting up to 3 non-overlapping windows ranked by Poisson log-likelihood, plus global all-ride windows; routes with fewer than 5 rides are skipped and counted, eligible routes paginate at 200 rows, and patterns are independent of the configurable routes pivot date
- a review page that will allow me to strike routes from future needs
  - clicking a route’s location pair opens a focused offline map dialog showing alias centroid/member stations or unmapped station coordinates plus the route line; active routes are blue and struck routes grey/dashed
  - strike/undo actions preserve the current pagination page and scroll back to the affected route row instead of jumping to the top
-- ie something i don't need anymore because i wouldn't commute there (campbell to uptown)
-- something i could just walk or use my own instead
- a placeholder to let me calculate the cost for future rides over the course of a year. I will provide detail on how rates are calculated when we get to this implementation
- an offline map tab that plots start/end locations and routes on a Chicago map
  - exact Divvy station names resolve from a bundled City of Chicago station snapshot
  - address-style raw strings not covered by City station data resolve through a local self-hosted Photon geocoder (no external requests)
  - locations that cannot be resolved are listed as unlocated; each row offers a Photon lookup that commits the resolved coordinate for all map views and updates the row/map in place without a full page reload, or a manual latitude/longitude override
  - alias stations, unmapped stations, route endpoints, and ride-level start/end markers are shown; endpoint filters use actual ride direction and show direction-specific counts
  - route grouping can switch between alias endpoints (centroid lines) and actual raw station endpoints (station-coordinate lines); actual station routes are the default view, endpoint filters follow the selected grouping, and ride markers always show actual start/end stations
  - a Full screen control expands the map canvas to fill the screen
  - clicking an unmapped station name on the Aliases tab opens focused local map context framed to include at least a 1-mile radius around that station
  - clicking an alias name shows all member stations plus the alias centroid and frames at least a 1/2-mile radius around the centroid; when the farthest station is more than 1/2 mile from the centroid, the viewport adds an extra 1/4-mile radius past that outlier station while every member remains visible
  - focus radii define viewport framing only; no literal circle outline is drawn on the map
  - struck routes are greyed/dashed on the map
  - map tiles come from a host-mounted local PMTiles file; attribution is “Protomaps © OpenStreetMap contributors”
  - the Chicago tile archive covers east Chicago/lakefront beyond -87.50 (bounds `-87.95,41.60`–`-87.30,42.15`); open-lake tile `z10/263/380` renders boundaries/earth/places/water, while south-lakefront `z10/263/381` and downtown `z10/262/380` include roads and landuse; dense route lines use zoom-scaled opacity/width so streets remain visible behind routes, and the map background uses beige `#e2dfda` rather than grey
  - enabling the map backend starts Photon locally; disabling stops it, and app exit terminates it

## Multi-city support

The extension and parser are host-agnostic: Divvy (Chicago), Citi Bike (New York
City), and Capital Bikeshare (Washington, DC) are Lyft-operated portals serving
the same ride-history SPA, so one capture flow and one parser cover all three.
Everything that differs per city lives in a single registry (`app/cities.py`).

- Cities are keyed `chicago|nyc|dc`; the default active city is `chicago` so
  existing archives, databases, and behavior are unchanged for current users.
- Each city has its own workspace: a separate SQLite database
  (`divvy.db` / `citibike.db` / `capitalbikeshare.db`), its own full and
  simple-app PMTiles archives, and its own bundled station-snapshot CSV.
  Databases are per-city (never blended); `Country = US` for all three.
- The Upload page carries a city-system picker (default = active city); the
  upload labels the import AND switches the active city. A compact city
  switcher near the wizard bar changes the active workspace without touching
  wizard progress.
- Imports are labeled with their city (denormalized `imports.city`); the Upload
  table and Explore import dropdown show the city label.
- Station resolution, Photon query biasing (bbox/center/city/state), map
  tiles, and the bundled station snapshot are all per-city. The legacy
  `divvy_snapshot` source value is reused for every city as "bundled system
  snapshot".
- Station snapshots for NYC and DC are generated from the operators' live GBFS
  `station_information` feeds (`scripts/build_station_snapshots.py`); the
  committed Chicago Socrata snapshot is never overwritten.
- Cost modeling ships for Chicago only; NYC/DC show a clearly flagged TBD
  banner (Chicago rates as a placeholder) until their published pricing is
  verified.
- The browser extension popup offers one click-link per system's ride-history
  page; the manifest is bumped to 1.1 with no permission changes.