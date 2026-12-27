"""Tests for the multi-city registry (app/cities.py)."""

from app import cities


def test_registry_keys_and_order():
    assert cities.CITY_ORDER == ("chicago", "nyc", "dc")
    assert cities.DEFAULT_CITY == "chicago"
    assert set(cities.CITIES) == set(cities.CITY_ORDER)
    assert [c.key for c in cities.city_list()] == list(cities.CITY_ORDER)


def test_get_city_defaults_to_chicago_for_unknown():
    assert cities.get_city("bogus").key == "chicago"
    assert cities.get_city(None).key == "chicago"
    assert cities.get_city("nyc").key == "nyc"


def test_is_valid_city():
    assert cities.is_valid_city("chicago")
    assert cities.is_valid_city("nyc")
    assert cities.is_valid_city("dc")
    assert not cities.is_valid_city("bogus")
    assert not cities.is_valid_city(None)


def test_all_cities_are_us_and_have_distinct_db_files():
    for config in cities.city_list():
        assert config.country == "US"
        assert config.db_filename.endswith(".db")
    db_files = [c.db_filename for c in cities.city_list()]
    assert len(set(db_files)) == len(db_files)


def test_chicago_constants_unchanged():
    # The existing Chicago behavior must not drift.
    chi = cities.CITIES["chicago"]
    assert chi.system == "Divvy"
    assert chi.db_filename == "divvy.db"
    assert chi.full_tiles == "chicago.pmtiles"
    assert chi.simple_tiles == "chicago_simple.pmtiles"
    assert chi.stations_csv == "divvy_stations.csv"
    assert chi.bbox == (-87.95, 41.60, -87.50, 42.15)
    assert chi.center == (41.88, -87.63)
    assert chi.city == "Chicago"
    assert chi.state == "IL"


def test_bbox_text_format():
    # bbox_text is the comma-joined (minLon, minLat, maxLon, maxLat) tuple.
    assert cities.CITIES["chicago"].bbox_text == "-87.95,41.6,-87.5,42.15"
    # NYC/DC bboxes are service-area derived (GBFS station extent + 0.04 margin).
    assert cities.CITIES["nyc"].bbox_text == "-74.1381,40.5712,-73.7923,40.9524"
    assert cities.CITIES["dc"].bbox_text == "-77.4594,38.671,-76.7855,39.1658"


def test_ride_history_urls_are_distinct_per_system():
    urls = [c.ride_history_url for c in cities.city_list()]
    assert len(set(urls)) == len(urls)
    assert "divvybikes.com" in cities.CITIES["chicago"].ride_history_url
    assert "citibikenyc.com" in cities.CITIES["nyc"].ride_history_url
    assert "capitalbikeshare.com" in cities.CITIES["dc"].ride_history_url


def test_gbfs_urls_present_for_every_city():
    for config in cities.city_list():
        assert config.gbfs_url.startswith("https://gbfs.")
        assert config.gbfs_url.endswith("/station_information.json")