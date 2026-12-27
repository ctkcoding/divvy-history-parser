"""Single source of truth for the supported bike-share cities.

Divvy (Chicago), Citi Bike (NYC), and Capital Bikeshare (DC) are all
Lyft-operated portals that serve the same ride-history SPA, so the extension
and parser are host-agnostic. Everything that differs per city lives here:
the display label, system name, ride-history URL, per-city database file,
full/simple PMTiles archive names, station-snapshot CSV, Photon query
constants, and a timezone *label* (display wording only — ride timestamps stay
raw wall-clock local strings, which is safe because each database holds one
city).

Cities are keyed by ``chicago|nyc|dc``. The default active city is ``chicago``
so existing archives and behavior are unchanged for current users.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CityConfig:
    key: str
    label: str            # display label, e.g. "Chicago"
    system: str           # operator/system name, e.g. "Divvy"
    ride_history_url: str
    db_filename: str      # e.g. "divvy.db"
    full_tiles: str       # host-mounted full archive file name
    simple_tiles: str     # committed simple-app bundle file name
    stations_csv: str     # bundled station snapshot CSV file name
    gbfs_url: str         # GBFS station_information feed (snapshot source)
    timezone_label: str   # display wording only, e.g. "Chicago-local"

    # Photon query constants.
    bbox: tuple[float, float, float, float]  # minLon, minLat, maxLon, maxLat
    center: tuple[float, float]              # (lat, lon)
    city: str
    state: str
    country: str

    @property
    def bbox_text(self) -> str:
        return ",".join(str(value) for value in self.bbox)


CHICAGO = CityConfig(
    key="chicago",
    label="Chicago",
    system="Divvy",
    ride_history_url="https://account.divvybikes.com/ride-history",
    db_filename="divvy.db",
    full_tiles="chicago.pmtiles",
    simple_tiles="chicago_simple.pmtiles",
    stations_csv="divvy_stations.csv",
    gbfs_url="https://gbfs.divvybikes.com/gbfs/en/station_information.json",
    timezone_label="Chicago-local",
    bbox=(-87.95, 41.60, -87.50, 42.15),
    center=(41.88, -87.63),
    city="Chicago",
    state="IL",
    country="US",
)

NYC = CityConfig(
    key="nyc",
    label="New York City",
    system="Citi Bike",
    ride_history_url="https://account.citibikenyc.com/ride-history",
    db_filename="citibike.db",
    full_tiles="nyc.pmtiles",
    simple_tiles="nyc_simple.pmtiles",
    stations_csv="citibike_stations.csv",
    gbfs_url="https://gbfs.citibikenyc.com/gbfs/en/station_information.json",
    timezone_label="New York-local",
    # Service-area bbox: GBFS station extent (lon -74.0981..-73.8323,
    # lat 40.6112..40.9124) + 0.04 degrees of margin. Same box the full and
    # simple tile archives are extracted with (scripts/build_pmtiles.sh).
    bbox=(-74.1381, 40.5712, -73.7923, 40.9524),
    center=(40.7549, -73.9840),
    city="New York",
    state="NY",
    country="US",
)

DC = CityConfig(
    key="dc",
    label="Washington, DC",
    system="Capital Bikeshare",
    ride_history_url="https://account.capitalbikeshare.com/ride-history",
    db_filename="capitalbikeshare.db",
    full_tiles="dc.pmtiles",
    simple_tiles="dc_simple.pmtiles",
    stations_csv="capitalbikeshare_stations.csv",
    gbfs_url="https://gbfs.capitalbikeshare.com/gbfs/en/station_information.json",
    timezone_label="Washington-local",
    # Service-area bbox: GBFS station extent (lon -77.4194..-76.8255,
    # lat 38.7110..39.1258) + 0.04 degrees of margin. The west edge covers
    # the Fairfax-edge station at lon -77.4194. Same box the full and simple
    # tile archives are extracted with (scripts/build_pmtiles.sh).
    bbox=(-77.4594, 38.671, -76.7855, 39.1658),
    center=(38.8977, -77.0365),
    city="Washington",
    state="DC",
    country="US",
)

CITIES: dict[str, CityConfig] = {c.key: c for c in (CHICAGO, NYC, DC)}

# Ordered list for pickers/switchers (Chicago first = default).
CITY_ORDER: tuple[str, ...] = ("chicago", "nyc", "dc")

DEFAULT_CITY = "chicago"

# The legacy ``divvy_snapshot`` source value is kept for all cities and
# reinterpreted as "bundled system snapshot" to avoid a table rebuild.
SNAPSHOT_SOURCE = "divvy_snapshot"


def get_city(key: str | None) -> CityConfig:
    """Return the config for ``key``, defaulting to Chicago for unknown keys."""
    if key in CITIES:
        return CITIES[key]
    return CITIES[DEFAULT_CITY]


def is_valid_city(key: str | None) -> bool:
    return key in CITIES


def city_list() -> list[CityConfig]:
    """Ordered city configs for the picker/switcher."""
    return [CITIES[key] for key in CITY_ORDER]
