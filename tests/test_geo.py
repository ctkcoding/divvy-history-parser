import pytest

from app import geo
from app.aliases import assign_station, create_alias
from app.ingest import ingest_html
from app.routes import (
    alias_endpoint_key,
    get_routes,
    rebuild_routes,
    set_strike,
    station_endpoint_key,
    station_endpoint_options,
)
from tests.helpers import load_fixture


class FakePhoton:
    """Test double exposing PhotonManager.proxy without any network access."""

    def __init__(self, structured=None, api=None, error=None):
        self.structured = structured or {"features": []}
        self.api = api or {"features": []}
        self.error = error
        self.calls = []

    def proxy(self, endpoint, params=None):
        self.calls.append((endpoint, params or {}))
        if self.error:
            raise RuntimeError(self.error)
        if endpoint == "structured":
            return self.structured
        if endpoint == "api":
            return self.api
        raise RuntimeError(f"Unsupported endpoint {endpoint}")


def feature(longitude, latitude):
    return {
        "features": [
            {
                "geometry": {"type": "Point", "coordinates": [longitude, latitude]},
                "properties": {"name": "test"},
            }
        ]
    }


def setup_home_work(conn, fixture="routes.html"):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Example Ave & Sample St")
    assign_station(conn, work, "Test Rd & Demo Blvd")
    rebuild_routes(conn)
    conn.commit()
    return home, work


def test_divvy_snapshot_loads_verified_coordinates():
    snapshot = geo.load_divvy_snapshot()
    assert snapshot["Example Ave & Sample St"]["latitude"] == 41.910535
    assert snapshot["Example Ave & Sample St"]["longitude"] == -87.689556
    assert snapshot["Test Rd & Demo Blvd"]["latitude"] == 41.91552
    assert snapshot["Test Rd & Demo Blvd"]["longitude"] == -87.687022
    assert snapshot["900 W Harrison St"]["latitude"] == 41.874754
    assert snapshot["900 W Harrison St"]["longitude"] == -87.649807


def test_sync_station_locations_populates_snapshot_and_preserves_manual(memory_db):
    setup_home_work(memory_db)
    updated = geo.sync_station_locations(memory_db)
    assert updated >= 2

    campbell = geo.station_location(memory_db, "Example Ave & Sample St")
    western = geo.station_location(memory_db, "Test Rd & Demo Blvd")
    assert campbell["source"] == "divvy_snapshot"
    assert campbell["confidence"] == "exact"
    assert campbell["latitude"] == 41.910535
    assert western["source"] == "divvy_snapshot"
    assert western["latitude"] == 41.91552

    geo.manual_override(memory_db, "Example Ave & Sample St", 40.5, -88.5)
    geo.sync_station_locations(memory_db)
    campbell = geo.station_location(memory_db, "Example Ave & Sample St")
    assert campbell["source"] == "manual"
    assert campbell["latitude"] == 40.5
    assert campbell["longitude"] == -88.5


def test_resolve_station_uses_snapshot_before_photon(memory_db):
    photon = FakePhoton(structured=feature(-87.7, 41.9))
    location = geo.resolve_station(memory_db, "Example Ave & Sample St", photon)
    assert location["source"] == "divvy_snapshot"
    assert location["latitude"] == 41.910535
    assert photon.calls == []


def test_resolve_station_structured_first_then_api_fallback(memory_db):
    photon = FakePhoton(structured={"features": []}, api=feature(-87.65, 41.88))
    location = geo.resolve_station(memory_db, "1234 N Clark St", photon)
    assert location["source"] == "photon"
    assert location["confidence"] == "photon"
    assert location["latitude"] == 41.88
    assert location["longitude"] == -87.65
    assert [call[0] for call in photon.calls] == ["structured", "api"]
    assert photon.calls[0][1]["housenumber"] == "1234"
    assert photon.calls[0][1]["street"] == "N Clark St"
    assert photon.calls[0][1]["city"] == "Chicago"
    assert photon.calls[1][1]["q"] == "1234 N Clark St"


def test_resolve_station_structured_success_skips_api(memory_db):
    photon = FakePhoton(structured=feature(-87.66, 41.87))
    location = geo.resolve_station(memory_db, "1234 N Clark St", photon)
    assert location["source"] == "photon"
    assert [call[0] for call in photon.calls] == ["structured"]


def test_resolve_station_failure_marks_unlocated(memory_db):
    photon = FakePhoton()
    location = geo.resolve_station(memory_db, "1234 N Clark St", photon)
    assert location["source"] == "unlocated"
    assert location["latitude"] is None
    assert location["geocode_error"] == "No Chicago address match from Photon"
    stored = geo.station_location(memory_db, "1234 N Clark St")
    assert stored["source"] == "unlocated"
    assert stored["latitude"] is None


def test_resolve_station_proxy_error_is_visible(memory_db):
    photon = FakePhoton(error="Photon request failed: connection refused")
    location = geo.resolve_station(memory_db, "1234 N Clark St", photon)
    assert location["source"] == "unlocated"
    assert "connection refused" in location["geocode_error"]


def test_resolve_station_without_manager_marks_unlocated(memory_db):
    location = geo.resolve_station(memory_db, "1234 N Clark St", None)
    assert location["source"] == "unlocated"
    assert location["geocode_error"] == "Photon backend unavailable"


def test_manual_override_validates_bounds(memory_db):
    geo.upsert_location(memory_db, "Unknown Raw", None, None, "unlocated", "none", "not found")
    location = geo.manual_override(memory_db, "Unknown Raw", 41.88, -87.63)
    assert location["source"] == "manual"
    assert location["latitude"] == 41.88

    try:
        geo.manual_override(memory_db, "Unknown Raw", 95.0, -87.63)
    except ValueError as exc:
        assert "Latitude" in str(exc)
    else:
        raise AssertionError("expected latitude bounds error")

    try:
        geo.manual_override(memory_db, "Unknown Raw", 41.88, -190.0)
    except ValueError as exc:
        assert "Longitude" in str(exc)
    else:
        raise AssertionError("expected longitude bounds error")


def test_parse_address_classifies_structured_and_intersections():
    structured = geo.parse_address("900 W Harrison St 60607")
    assert structured["mode"] == "structured"
    assert structured["housenumber"] == "900"
    assert structured["street"] == "W Harrison St"
    assert structured["postcode"] == "60607"

    intersection = geo.parse_address("Example Ave & Sample St")
    assert intersection["mode"] == "free_text"
    assert intersection["query"] == "Example Ave & Sample St"


def test_route_map_data_direction_counts_and_struck(memory_db):
    ingest_html("one_direction.html", load_fixture("one_direction.html"), conn=memory_db)
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, work, "Test Rd & Demo Blvd")
    rebuild_routes(memory_db)
    memory_db.commit()

    start_filtered = geo.route_map_data(
        memory_db, endpoint_key=alias_endpoint_key(home), endpoint="start"
    )
    assert start_filtered["routes"] == []

    end_filtered = geo.route_map_data(
        memory_db, endpoint_key=alias_endpoint_key(home), endpoint="end"
    )
    assert len(end_filtered["routes"]) == 1
    route = end_filtered["routes"][0]
    assert route["ride_count"] == 1
    assert route["start_count"] == 0
    assert route["end_count"] == 1
    assert route["struck"] == 0

    both_filtered = geo.route_map_data(
        memory_db, endpoint_key=alias_endpoint_key(home), endpoint="both"
    )
    assert len(both_filtered["routes"]) == 1
    assert both_filtered["routes"][0]["start_count"] == 0
    assert both_filtered["routes"][0]["end_count"] == 1

    set_strike(memory_db, route["id"], "test strike")
    struck = geo.route_map_data(
        memory_db, endpoint_key=alias_endpoint_key(home), endpoint="both"
    )
    assert struck["routes"][0]["struck"] == 1
    assert struck["routes"][0]["reason"] == "test strike"


def test_route_map_data_includes_located_rides_and_unlocated_entries(memory_db):
    setup_home_work(memory_db)
    memory_db.execute(
        """
        UPDATE rides
        SET end_station_raw = '9999 Unknown Test Ave'
        WHERE id = (
            SELECT id FROM rides
            WHERE end_station_raw = 'Test Rd & Demo Blvd'
            LIMIT 1
        )
        """
    )
    rebuild_routes(memory_db)
    memory_db.commit()

    data = geo.route_map_data(memory_db)
    assert data["attribution"] == "Protomaps © OpenStreetMap contributors"
    assert data["bbox"] == [-87.95, 41.60, -87.5, 42.15]

    aliases = {alias["name"]: alias for alias in data["aliases"]}
    assert aliases["home"]["located"] is True
    assert aliases["home"]["latitude"] == 41.910535
    assert aliases["home"]["stations"][0]["source"] == "divvy_snapshot"

    stations = {station["station_raw"]: station for station in data["stations"]}
    assert "9999 Unknown Test Ave" in stations
    assert stations["9999 Unknown Test Ave"]["latitude"] is None
    assert stations["9999 Unknown Test Ave"]["longitude"] is None

    unlocated = {item["station_raw"] for item in data["unlocated"]}
    assert "9999 Unknown Test Ave" in unlocated

    rides = data["rides"]
    assert rides
    assert any(not ride["end_located"] for ride in rides)
    assert any(ride["start_located"] for ride in rides)


def test_route_map_data_station_mode_groups_by_raw_stations(memory_db):
    setup_home_work(memory_db)

    data = geo.route_map_data(memory_db, route_mode="station")
    assert data["route_mode"] == "station"
    assert len(data["routes"]) == 2

    routes = {
        (route["endpoint_a_name"], route["endpoint_b_name"]): route
        for route in data["routes"]
    }
    pair = routes[("Example Ave & Sample St", "Test Rd & Demo Blvd")]
    assert pair["ride_count"] == 2
    assert pair["located"] is True
    assert pair["endpoint_a_location"]["kind"] == "station"
    assert pair["endpoint_a_location"]["latitude"] == 41.910535
    assert pair["endpoint_a_location"]["longitude"] == -87.689556
    assert pair["endpoint_b_location"]["latitude"] == 41.91552
    assert pair["endpoint_b_location"]["longitude"] == -87.687022

    self_route = routes[("Example Ave & Sample St", "Example Ave & Sample St")]
    assert self_route["ride_count"] == 1

    options = data["endpoint_options"]
    assert options
    assert all(option["kind"] == "station" for option in options)
    assert all(option["mapped"] for option in options)
    assert {option["alias"] for option in options} == {"home", "work"}
    assert options[0]["trip_count"] >= options[-1]["trip_count"]


def test_station_mode_endpoint_filter_uses_raw_station_direction(memory_db):
    ingest_html("one_direction.html", load_fixture("one_direction.html"), conn=memory_db)
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    rebuild_routes(memory_db)
    memory_db.commit()

    campbell_key = station_endpoint_key("Example Ave & Sample St")
    starts = geo.route_map_data(
        memory_db, route_mode="station", endpoint_key=campbell_key, endpoint="start"
    )
    assert starts["routes"] == []

    ends = geo.route_map_data(
        memory_db, route_mode="station", endpoint_key=campbell_key, endpoint="end"
    )
    assert len(ends["routes"]) == 1
    route = ends["routes"][0]
    assert route["start_count"] == 0
    assert route["end_count"] == 1
    assert route["endpoint_a_name"] == "Example Ave & Sample St"
    assert route["endpoint_b_name"] == "Test Rd & Demo Blvd"


def test_station_mode_strike_propagates_from_alias_route(memory_db):
    setup_home_work(memory_db)

    alias_data = geo.route_map_data(memory_db)
    alias_route = next(
        route
        for route in alias_data["routes"]
        if route["endpoint_a_name"] == "home" and route["endpoint_b_name"] == "work"
    )
    set_strike(memory_db, alias_route["id"], "station strike")
    memory_db.commit()

    station_data = geo.route_map_data(memory_db, route_mode="station")
    station_route = next(
        route
        for route in station_data["routes"]
        if route["endpoint_a_name"] == "Example Ave & Sample St"
        and route["endpoint_b_name"] == "Test Rd & Demo Blvd"
    )
    assert station_route["id"] == alias_route["id"]
    assert station_route["struck"] == 1
    assert station_route["reason"] == "station strike"


def test_station_endpoint_options_include_mapped_stations(memory_db):
    setup_home_work(memory_db)

    options = station_endpoint_options(memory_db)
    by_label = {option["label"]: option for option in options}
    assert set(by_label) == {
        "Example Ave & Sample St",
        "Test Rd & Demo Blvd",
    }
    assert by_label["Example Ave & Sample St"]["mapped"] is True
    assert by_label["Example Ave & Sample St"]["alias"] == "home"
    assert by_label["Test Rd & Demo Blvd"]["alias"] == "work"
    assert by_label["Example Ave & Sample St"]["key"] == (
        "station:Example Ave & Sample St"
    )
    assert by_label["Example Ave & Sample St"]["route_count"] == 2


def test_route_map_data_rejects_invalid_route_mode(memory_db):
    try:
        geo.route_map_data(memory_db, route_mode="centroid")
    except ValueError as exc:
        assert "route_mode" in str(exc)
    else:
        raise AssertionError("expected route_mode validation error")


def test_resolve_station_returns_existing_manual_override(memory_db):
    geo.manual_override(memory_db, "Example Ave & Sample St", 40.0, -88.0)
    location = geo.resolve_station(
        memory_db, "Example Ave & Sample St", FakePhoton(structured=feature(-87.7, 41.9))
    )
    assert location["source"] == "manual"
    assert location["latitude"] == 40.0
    assert location["longitude"] == -88.0


def test_haversine_and_radius_circle_geometry(memory_db):
    setup_home_work(memory_db)
    geo.sync_station_locations(memory_db)
    campbell = geo.station_location(memory_db, "Example Ave & Sample St")
    western = geo.station_location(memory_db, "Test Rd & Demo Blvd")
    assert campbell["latitude"] == 41.910535
    assert western["latitude"] == 41.91552

    distance = geo.haversine_miles(
        campbell["latitude"], campbell["longitude"],
        western["latitude"], western["longitude"],
    )
    assert 0 < distance < 1

    circle = geo.radius_circle(campbell["latitude"], campbell["longitude"], 1.0)
    ring = circle["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1]
    assert circle["properties"]["radius_miles"] == 1.0
    for longitude, latitude in ring[:-1]:
        assert geo.haversine_miles(
            campbell["latitude"], campbell["longitude"], latitude, longitude
        ) == pytest.approx(1.0, abs=0.05)


def test_alias_map_focus_station_uses_one_mile_radius(memory_db):
    setup_home_work(memory_db)
    data = geo.alias_map_focus(memory_db, station_raw="Example Ave & Sample St")
    focus = data["focus"]
    assert focus["kind"] == "station"
    assert focus["located"] is True
    assert focus["radius_miles"] == 1.0
    assert focus["center"]["latitude"] == 41.910535
    assert focus["center"]["longitude"] == -87.689556
    assert "radius_circle" not in focus
    bounds = focus["frame_bounds"]
    assert len(bounds) == 2
    assert bounds[0][1] <= focus["center"]["latitude"] <= bounds[1][1]
    assert bounds[1][1] - bounds[0][1] > 0.025
    assert focus["unlocated"] == []


def test_alias_map_focus_unlocated_station_keeps_entry(memory_db):
    data = geo.alias_map_focus(memory_db, station_raw="9999 Unknown Test Ave")
    focus = data["focus"]
    assert focus["kind"] == "station"
    assert focus["located"] is False
    assert focus["radius_miles"] == 1.0
    assert focus["center"] is None
    assert focus["frame_bounds"] is None
    assert "radius_circle" not in focus
    assert focus["stations"][0]["station_raw"] == "9999 Unknown Test Ave"
    assert focus["unlocated"][0]["station_raw"] == "9999 Unknown Test Ave"


def test_alias_map_focus_cluster_uses_half_mile_centroid(memory_db):
    home, _ = setup_home_work(memory_db)
    data = geo.alias_map_focus(memory_db, alias_id=home)
    focus = data["focus"]
    assert focus["kind"] == "alias"
    assert focus["located"] is True
    assert focus["radius_miles"] == 0.5
    assert focus["center"] == focus["centroid"]
    assert "radius_circle" not in focus
    bounds = focus["frame_bounds"]
    assert len(bounds) == 2
    assert bounds[0][1] <= focus["centroid"]["latitude"] <= bounds[1][1]
    assert bounds[1][1] - bounds[0][1] > 0.014
    assert focus["spread_miles"] <= 0.5
    assert focus["caption"] == "View includes at least a 1/2-mile radius around the alias centroid"


def test_alias_map_focus_spread_uses_quarter_mile_outlier(memory_db):
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    assign_station(memory_db, home, "Test Rd & Demo Blvd")
    assign_station(memory_db, home, "Remote Test Station")
    geo.manual_override(memory_db, "Remote Test Station", 41.95, -87.60)

    data = geo.alias_map_focus(memory_db, alias_id=home)
    focus = data["focus"]
    assert focus["located"] is True
    assert focus["spread_miles"] > 0.5
    assert focus["radius_miles"] == 0.25
    assert focus["center"]["latitude"] == 41.95
    assert focus["center"]["longitude"] == -87.60
    assert focus["farthest_station"]["station_raw"] == "Remote Test Station"
    assert "radius_circle" not in focus
    bounds = focus["frame_bounds"]
    assert len(bounds) == 2
    assert bounds[0][1] <= focus["center"]["latitude"] <= bounds[1][1]
    assert bounds[0][0] <= focus["center"]["longitude"] <= bounds[1][0]
    assert bounds[0][1] <= focus["centroid"]["latitude"] <= bounds[1][1]
    assert bounds[1][1] - bounds[0][1] > 0.014
    assert "View includes at least a 1/2-mile radius around the alias centroid" in focus["caption"]
    assert "Remote Test Station" in focus["caption"]


def test_alias_map_focus_rejects_missing_or_ambiguous_targets(memory_db):
    with pytest.raises(ValueError, match="Provide alias_id or station_raw"):
        geo.alias_map_focus(memory_db)
    with pytest.raises(ValueError, match="not both"):
        geo.alias_map_focus(memory_db, alias_id=1, station_raw="Example Ave & Sample St")
    with pytest.raises(ValueError, match="does not exist"):
        geo.alias_map_focus(memory_db, alias_id=999)


def test_route_map_focus_alias_endpoints(memory_db):
    setup_home_work(memory_db)
    route = get_routes(memory_db)[0]
    focus = geo.route_map_focus(memory_db, route["id"])["focus"]

    assert focus["kind"] == "route"
    assert focus["route_id"] == route["id"]
    assert focus["ride_count"] == route["ride_count"]
    assert focus["struck"] is False
    assert all(endpoint["kind"] == "alias" for endpoint in focus["endpoints"])
    assert all(endpoint["located"] for endpoint in focus["endpoints"])
    assert focus["route_line"]["geometry"]["coordinates"]
    assert len(focus["route_line"]["geometry"]["coordinates"]) == 2
    assert focus["route_line"]["properties"]["ride_count"] == route["ride_count"]
    assert len(focus["frame_bounds"]) == 2
    assert "All-time rides" in focus["caption"]
    assert "Active" in focus["caption"]


def test_route_map_focus_station_endpoint(memory_db):
    ingest_html("routes.html", load_fixture("routes.html"), conn=memory_db)
    home = create_alias(memory_db, "home")
    assign_station(memory_db, home, "Example Ave & Sample St")
    rebuild_routes(memory_db)
    memory_db.commit()

    station_route = next(
        route
        for route in get_routes(memory_db)
        if route["endpoint_a_kind"] == "station" or route["endpoint_b_kind"] == "station"
    )
    focus = geo.route_map_focus(memory_db, station_route["id"])["focus"]

    assert focus["kind"] == "route"
    assert any(endpoint["kind"] == "station" for endpoint in focus["endpoints"])
    assert focus["located"] is True
    assert focus["route_line"]["geometry"]["coordinates"]
    assert len(focus["frame_bounds"]) == 2


def test_route_map_focus_struck_route_keeps_reason(memory_db):
    setup_home_work(memory_db)
    route = get_routes(memory_db)[0]
    set_strike(memory_db, route["id"], "no longer commuting")

    focus = geo.route_map_focus(memory_db, route["id"])["focus"]
    assert focus["struck"] is True
    assert focus["reason"] == "no longer commuting"
    assert focus["route_line"]["properties"]["struck"] == 1
    assert "Struck" in focus["caption"]
    assert "no longer commuting" in focus["caption"]


def test_route_map_focus_unlocated_endpoint(memory_db):
    setup_home_work(memory_db)
    memory_db.execute(
        """
        UPDATE rides
        SET end_station_raw = '9999 Unknown Test Ave'
        WHERE id = (
            SELECT id FROM rides
            WHERE end_station_raw = 'Test Rd & Demo Blvd'
            LIMIT 1
        )
        """
    )
    rebuild_routes(memory_db)
    memory_db.commit()

    station_route = next(
        route
        for route in get_routes(memory_db)
        if route["endpoint_a_kind"] == "station" or route["endpoint_b_kind"] == "station"
    )
    focus = geo.route_map_focus(memory_db, station_route["id"])["focus"]
    assert focus["located"] is False
    assert focus["route_line"] is None
    assert any(item["name"] == "9999 Unknown Test Ave" for item in focus["unlocated"])


def test_route_map_focus_rejects_missing_route(memory_db):
    with pytest.raises(ValueError, match="does not exist"):
        geo.route_map_focus(memory_db, 999)
