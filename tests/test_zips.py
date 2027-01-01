from app import zips


def test_zip_at_known_points_per_city():
    assert zips.zip_at(41.966437, -87.665225, "chicago") == "60640"
    assert zips.zip_at(40.7580, -73.9855, "nyc") == "10036"
    assert zips.zip_at(38.8977, -77.0365, "dc") == "20006"


def test_zip_at_lake_michigan_point_is_none():
    # Harbor/water points sit outside the 1:500k ZCTA polygons; Layer 2 skips
    # the polygon rejection when no bundled ZIP contains the point.
    assert zips.zip_at(41.961065, -87.6392345, "chicago") is None
    assert zips.zip_at(41.965455, -87.633595, "chicago") is None


def test_zip_metadata_and_point_in_zip():
    info = zips.zip_info("60640", "chicago")
    assert info is not None
    assert info["zip"] == "60640"
    assert info["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    min_lon, min_lat, max_lon, max_lat = info["bbox"]
    assert min_lon < -87.64 and max_lon > -87.68
    assert min_lat < 41.962 and max_lat > 41.98
    centroid_lat, centroid_lon = zips.zip_centroid("60640", "chicago")
    assert min_lat <= centroid_lat <= max_lat
    assert min_lon <= centroid_lon <= max_lon
    assert zips.point_in_zip(41.966437, -87.665225, "60640", "chicago") is True
    assert zips.point_in_zip(41.8819, -87.6278, "60640", "chicago") is False
    assert zips.has_zip("60640", "chicago") is True
    assert zips.has_zip("99999", "chicago") is False
    assert zips.zip_info("99999", "chicago") is None


def test_extract_zip_prefers_registry_candidate_over_house_number():
    assert (
        zips.extract_zip("12345 W Madison St, Chicago, IL 60644", "chicago")
        == "60644"
    )
    assert (
        zips.extract_zip("600 W Montrose Harbor Dr, Chicago, IL 60640, United States", "chicago")
        == "60640"
    )
    # No registry match: fall back to the last 5-digit group.
    assert zips.extract_zip("12345 W Madison St, Chicago, IL 99999", "chicago") == "99999"
    assert zips.extract_zip("Halsted St & 63rd St", "chicago") is None
