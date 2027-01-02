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


def feature(longitude, latitude, postcode=None):
    properties = {"name": "test"}
    if postcode is not None:
        properties["postcode"] = postcode
    return {
        "features": [
            {
                "geometry": {"type": "Point", "coordinates": [longitude, latitude]},
                "properties": properties,
            }
        ]
    }


def setup_home_work(conn, fixture="routes.html"):
    ingest_html(fixture, load_fixture(fixture), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Halsted St & 63rd St")
    assign_station(conn, work, "Halsted St & 69th St")
    rebuild_routes(conn)
    conn.commit()
    return home, work


def test_divvy_snapshot_loads_verified_coordinates():
    snapshot = geo.load_divvy_snapshot()
    assert snapshot["Halsted St & 63rd St"]["latitude"] == 41.7793811423
    assert snapshot["Halsted St & 63rd St"]["longitude"] == -87.6446208145
    assert snapshot["Halsted St & 69th St"]["latitude"] == 41.7690617203
    assert snapshot["Halsted St & 69th St"]["longitude"] == -87.6446135779
    assert snapshot["900 W Harrison St"]["latitude"] == 41.874754
    assert snapshot["900 W Harrison St"]["longitude"] == -87.649807


def test_sync_station_locations_populates_snapshot_and_preserves_manual(memory_db):
    setup_home_work(memory_db)
    updated = geo.sync_station_locations(memory_db)
    assert updated >= 2

    st_a = geo.station_location(memory_db, "Halsted St & 63rd St")
    st_b = geo.station_location(memory_db, "Halsted St & 69th St")
    assert st_a["source"] == "system_snapshot"
    assert st_a["confidence"] == "exact"
    assert st_a["latitude"] == 41.7793811423
    assert st_b["source"] == "system_snapshot"
    assert st_b["latitude"] == 41.7690617203

    geo.manual_override(memory_db, "Halsted St & 63rd St", 40.5, -88.5)
    geo.sync_station_locations(memory_db)
    st_a = geo.station_location(memory_db, "Halsted St & 63rd St")
    assert st_a["source"] == "manual"
    assert st_a["latitude"] == 40.5
    assert st_a["longitude"] == -88.5


def _make_ride_end(memory_db, station_raw):
    memory_db.execute(
        """
        UPDATE rides SET end_station_raw = ?
        WHERE id = (SELECT id FROM rides WHERE end_station_raw IS NOT NULL LIMIT 1)
        """,
        (station_raw,),
    )
    memory_db.commit()


def test_sync_station_locations_resolves_canonical_variants_offline(memory_db):
    setup_home_work(memory_db)
    # A capture-side variant of a real snapshot station that the exact pass
    # cannot match; the canonical pass resolves it without any network call.
    _make_ride_end(memory_db, "Morgan St & Lake St*")

    geo.sync_station_locations(memory_db)

    loc = geo.station_location(memory_db, "Morgan St & Lake St*")
    assert loc is not None
    assert loc["source"] == "system_snapshot"
    assert loc["confidence"] == "canonical"
    snapshot = geo.load_divvy_snapshot()
    assert loc["latitude"] == snapshot["Morgan St & Lake St"]["latitude"]
    assert loc["longitude"] == snapshot["Morgan St & Lake St"]["longitude"]
    # The raw name no longer appears in the unlocated list.
    unlocated = {item["station_raw"] for item in geo.unlocated_stations(memory_db)}
    assert "Morgan St & Lake St*" not in unlocated


def test_sync_canonical_pass_leaves_unknown_names_unlocated(memory_db):
    setup_home_work(memory_db)
    _make_ride_end(memory_db, "9999 Unknown Test Ave")

    geo.sync_station_locations(memory_db)

    assert geo.station_location(memory_db, "9999 Unknown Test Ave") is None
    unlocated = {item["station_raw"] for item in geo.unlocated_stations(memory_db)}
    assert "9999 Unknown Test Ave" in unlocated


def test_sync_canonical_pass_preserves_manual_override(memory_db):
    setup_home_work(memory_db)
    _make_ride_end(memory_db, "Morgan St & Lake St*")
    geo.manual_override(memory_db, "Morgan St & Lake St*", 40.5, -88.5)

    geo.sync_station_locations(memory_db)

    loc = geo.station_location(memory_db, "Morgan St & Lake St*")
    assert loc["source"] == "manual"
    assert loc["latitude"] == 40.5
    assert loc["longitude"] == -88.5


def test_sync_canonical_pass_resolves_prior_photon_failure(memory_db):
    setup_home_work(memory_db)
    _make_ride_end(memory_db, "Morgan St & Lake St*")
    geo.mark_unlocated(
        memory_db, "Morgan St & Lake St*", "No Chicago address match from Photon"
    )

    geo.sync_station_locations(memory_db)

    loc = geo.station_location(memory_db, "Morgan St & Lake St*")
    assert loc["source"] == "system_snapshot"
    assert loc["confidence"] == "canonical"
    assert loc["geocode_error"] is None


def test_location_progress_counts(memory_db):
    setup_home_work(memory_db)
    geo.sync_station_locations(memory_db)
    before = geo.location_progress(memory_db)
    assert before["located"] + before["unlocated"] == before["total"]
    assert before["total"] >= 2

    # An alias member with no snapshot match adds one unlocated name.
    far = create_alias(memory_db, "far")
    assign_station(memory_db, far, "9999 Unknown Test Ave")

    after = geo.location_progress(memory_db)
    assert after["total"] == before["total"] + 1
    assert after["unlocated"] == before["unlocated"] + 1
    assert after["located"] == before["located"]


def test_resolve_station_uses_snapshot_before_photon(memory_db):
    photon = FakePhoton(structured=feature(-87.7, 41.9))
    location = geo.resolve_station(memory_db, "Halsted St & 63rd St", photon)
    assert location["source"] == "system_snapshot"
    assert location["latitude"] == 41.7793811423
    assert photon.calls == []


def test_resolve_station_api_first_then_structured_fallback(memory_db):
    # Free-text runs first (plans/geocode_errors.md §2.4); structured is the
    # fallback when free-text finds nothing.
    photon = FakePhoton(structured=feature(-87.66, 41.87), api={"features": []})
    location = geo.resolve_station(memory_db, "1234 N Clark St", photon)
    assert location["source"] == "photon"
    assert location["confidence"] == "photon"
    assert location["latitude"] == 41.87
    assert location["longitude"] == -87.66
    assert [call[0] for call in photon.calls] == ["api", "structured"]
    assert photon.calls[0][1]["q"] == "1234 N Clark St"
    assert photon.calls[1][1]["housenumber"] == "1234"
    assert photon.calls[1][1]["street"] == "N Clark St"
    assert photon.calls[1][1]["city"] == "Chicago"


def test_resolve_station_api_success_skips_structured(memory_db):
    photon = FakePhoton(
        structured=feature(-87.66, 41.87), api=feature(-87.65, 41.88)
    )
    location = geo.resolve_station(memory_db, "1234 N Clark St", photon)
    assert location["source"] == "photon"
    assert location["latitude"] == 41.88
    assert location["longitude"] == -87.65
    assert [call[0] for call in photon.calls] == ["api"]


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


def test_canonicalize_station_name_variants():
    assert geo.canonicalize_station_name("Morgan St & Lake St*") == "morgan street & lake street"
    assert (
        geo.canonicalize_station_name("Franklin St & Adams St (Temp)")
        == "franklin street & adams street"
    )
    assert geo.canonicalize_station_name("Streeter Dr/Grand Ave") == "streeter drive & grand avenue"
    # Directionals and street-type suffixes expand; a side-initial "St"/"St."
    # is a name marker ("St. Louis"), not the street suffix.
    assert geo.canonicalize_station_name("900 W Harrison St") == "900 west harrison street"
    assert (
        geo.canonicalize_station_name("St. Louis Ave & Fullerton Ave")
        == geo.canonicalize_station_name("St Louis Ave & Fullerton Ave")
        == "st louis avenue & fullerton avenue"
    )
    assert (
        geo.canonicalize_station_name("St. Clair St & Erie St 2")
        == "st clair street & erie street 2"
    )
    # Station numbers are identity: numbered siblings never collapse.
    assert (
        geo.canonicalize_station_name("Dearborn St & Adams St 1")
        != geo.canonicalize_station_name("Dearborn St & Adams St 2")
    )
    # Capture-side stripping options for qualifiers and address tails.
    assert (
        geo.canonicalize_station_name(
            "Broadway & Wilson - Truman College Vaccination Site", strip_qualifier=True
        )
        == "broadway & wilson"
    )
    assert (
        geo.canonicalize_station_name(
            "1234 N Clark St, Chicago, IL 60614, United States", strip_comma_tail=True
        )
        == "1234 north clark street"
    )


def test_canonical_snapshot_match_returns_none_for_unknown():
    snapshot = geo.load_divvy_snapshot()
    assert geo.canonical_snapshot_match(snapshot, "Nowhere Ave & Fake St") is None
    assert geo.canonical_snapshot_match(snapshot, "1234 N Clark St") is None
    assert geo.canonical_snapshot_match({}, "Morgan St & Lake St*") is None


def test_resolve_station_canonical_match_resolves_offline(memory_db):
    snapshot = geo.load_divvy_snapshot()
    photon = FakePhoton()
    for raw, expected in (
        ("Morgan St & Lake St*", "Morgan St & Lake St"),
        ("Franklin St & Adams St (Temp)", "Franklin St & Adams St"),
        ("Leavitt St/North Ave", "Leavitt St & North Ave"),
        ("Wilton Ave & Diversey Pkwy*", "Wilton Ave & Diversey Pkwy"),
    ):
        location = geo.resolve_station(memory_db, raw, photon)
        assert photon.calls == [], f"{raw!r} should resolve without any network call"
        assert location["source"] == "system_snapshot"
        assert location["confidence"] == "canonical"
        assert location["latitude"] == snapshot[expected]["latitude"]
        assert location["longitude"] == snapshot[expected]["longitude"]


def test_resolve_station_intersection_without_street_types(memory_db):
    photon = FakePhoton()
    location = geo.resolve_station(memory_db, "Archer & Wentworth", photon)
    assert photon.calls == []
    assert location["source"] == "system_snapshot"
    assert location["confidence"] == "canonical"


def test_resolve_station_qualifier_stripped_match(memory_db):
    photon = FakePhoton()
    location = geo.resolve_station(
        memory_db, "Broadway & Wilson - Truman College Vaccination Site", photon
    )
    assert photon.calls == []
    assert location["source"] == "system_snapshot"
    assert location["confidence"] == "canonical"


def test_resolve_station_numbered_stations_are_not_guessed(memory_db):
    # "Dearborn St & Adams St 1"/"2" are distinct stations; the unnumbered
    # capture string must not pick one and must fall through to Photon.
    photon = FakePhoton()
    location = geo.resolve_station(memory_db, "Dearborn St & Adams St", photon)
    assert photon.calls
    assert location["source"] == "unlocated"


def test_resolve_station_ambiguous_snapshot_pair_falls_through(memory_db):
    # Both "Fort Dearborn Dr & 31st St" and its "*"-suffixed twin canonicalize
    # to the same key; the ambiguity guard defers to Photon/manual override.
    photon = FakePhoton()
    location = geo.resolve_station(memory_db, "Fort Dearborn Dr & 31st Street", photon)
    assert photon.calls
    assert location["source"] == "unlocated"


def test_resolve_station_comma_tail_matches_custom_snapshot(memory_db):
    snapshot = {"1234 N Clark St": {"latitude": 41.89, "longitude": -87.63}}
    photon = FakePhoton()
    location = geo.resolve_station(
        memory_db,
        "1234 N Clark St, Chicago, IL 60614, United States",
        photon,
        snapshot=snapshot,
    )
    assert photon.calls == []
    assert location["source"] == "system_snapshot"
    assert location["confidence"] == "canonical"
    assert location["latitude"] == 41.89
    assert location["longitude"] == -87.63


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

    intersection = geo.parse_address("Halsted St & 63rd St")
    assert intersection["mode"] == "free_text"
    assert intersection["query"] == "Halsted St & 63rd St"


def test_parse_address_strips_comma_tail():
    # plans/geocode_errors.md §3.1: the ", city, ST ZIP, country" tail used
    # to leak into the structured street parameter ("N Dover St, Chicago,
    # IL , United States"); it is stripped before splitting into fields.
    address = geo.parse_address("4637 N Dover St, Chicago, IL 60640, United States")
    assert address["mode"] == "structured"
    assert address["housenumber"] == "4637"
    assert address["street"] == "N Dover St"
    assert address["postcode"] == "60640"
    assert address["query"] == "4637 N Dover St"

    intersection = geo.parse_address("Halsted St & 63rd St, Chicago, IL 60615")
    assert intersection["mode"] == "free_text"
    assert intersection["query"] == "Halsted St & 63rd St"
    assert intersection["postcode"] == "60615"


def test_parse_address_postcode_prefers_last_five_digit_group():
    # A 5-digit house number is not the zip; the trailing real zip wins so
    # the Layer-1 postcode check never rejects a good result over it (§6).
    address = geo.parse_address("12345 W Madison St, Chicago, IL 60644")
    assert address["postcode"] == "60644"
    assert address["mode"] == "free_text"


# The four suspect addresses from plans/geocode_errors.md with the free-text
# results Photon returned for them (§2.4) — street and zip correct in every
# case (exact for Dover/Kenmore; interpolated house numbers for Montrose and
# Winthrop, still on the right street in the right zip).
SUSPECT_FREE_TEXT_RESULTS = [
    (
        "600 W Montrose Harbor Dr, Chicago, IL 60640, United States",
        "600 W Montrose Harbor Dr",
        -87.633595,
        41.965455,
    ),
    (
        "4637 N Dover St, Chicago, IL 60640, United States",
        "4637 N Dover St",
        -87.665225,
        41.966437,
    ),
    (
        "5534 N Kenmore Ave, Chicago, IL 60640, United States",
        "5534 N Kenmore Ave",
        -87.656952,
        41.982938,
    ),
    (
        "5411 N Winthrop Ave, Chicago, IL 60640, United States",
        "5411 N Winthrop Ave",
        -87.657990,
        41.970696,
    ),
]


@pytest.mark.parametrize(
    ("raw", "query", "longitude", "latitude"), SUSPECT_FREE_TEXT_RESULTS
)
def test_suspect_addresses_resolve_via_free_text(
    memory_db, raw, query, longitude, latitude
):
    """The plans/geocode_errors.md fixtures resolve through free-text first.

    Structured search matched house numbers on unrelated streets (§2.1/§2.5)
    and is never called when free-text succeeds. Montrose Harbor 600 is not a
    valid address (no Census TIGER range); Phase 1 commits the nearest real
    point on the correct street in the correct zip (house 900 interpolated,
    ~0.35 mi from the street-level truth). Failing it loudly as ``unlocated``
    needs the Phase-2 zip registry (§5 Layer 2 / §6).
    """
    photon = FakePhoton(api=feature(longitude, latitude, postcode="60640"))
    location = geo.resolve_station(memory_db, raw, photon)
    assert [call[0] for call in photon.calls] == ["api"]
    assert photon.calls[0][1]["q"] == query
    assert location["source"] == "photon"
    assert location["confidence"] == "photon"
    assert location["latitude"] == latitude
    assert location["longitude"] == longitude


def test_resolve_station_structured_wrong_zip_is_rejected(memory_db):
    # §2.1: structured search answered the Dover address with 4637 North
    # Milwaukee Avenue (60630), 4.8 miles away. The Layer-1 postcode check
    # must reject it instead of committing it as source='photon'.
    photon = FakePhoton(
        structured=feature(-87.758040, 41.965099, postcode="60630"),
        api={"features": []},
    )
    location = geo.resolve_station(
        memory_db, "4637 N Dover St, Chicago, IL 60640, United States", photon
    )
    assert [call[0] for call in photon.calls] == ["api", "structured"]
    assert location["source"] == "unlocated"
    assert location["latitude"] is None
    assert "60630" in location["geocode_error"]
    assert "60640" in location["geocode_error"]


def test_resolve_station_api_wrong_zip_falls_back_to_structured(memory_db):
    # Free-text rejected on postcode; structured passes the check and its
    # result is committed instead.
    photon = FakePhoton(
        structured=feature(-87.665225, 41.966437, postcode="60640"),
        api=feature(-87.758040, 41.965099, postcode="60630"),
    )
    location = geo.resolve_station(
        memory_db, "4637 N Dover St, Chicago, IL 60640, United States", photon
    )
    assert location["source"] == "photon"
    assert location["latitude"] == 41.966437
    assert location["longitude"] == -87.665225


def test_resolve_station_result_without_postcode_passes_check(memory_db):
    # §5 Layer-1 gap: a hit with no postcode property passes Layer 1; Layer 2
    # accepts it too because the coordinates sit inside the address's ZCTA.
    photon = FakePhoton(api=feature(-87.665225, 41.966437))
    location = geo.resolve_station(
        memory_db, "4637 N Dover St, Chicago, IL 60640, United States", photon
    )
    assert location["source"] == "photon"
    assert location["latitude"] == 41.966437
    assert [call[0] for call in photon.calls] == ["api"]


def _ride_referencing(conn, station_raw):
    ingest_html("one_direction.html", load_fixture("one_direction.html"), conn=conn)
    conn.execute(
        """
        UPDATE rides
        SET end_station_raw = ?
        WHERE id = (SELECT id FROM rides ORDER BY id LIMIT 1)
        """,
        (station_raw,),
    )
    conn.commit()


def test_resolve_station_layer2_rejects_wrong_zip_polygon_and_queues(memory_db):
    # §5 Layer-2 gap: Photon reports the address's own postcode (60640) but
    # its coordinates land in 60630 (Milwaukee Ave). The bundled ZCTA polygon
    # rejects the hit and queues the location for the manual pin mapper.
    raw = "4637 N Dover St, Chicago, IL 60640, United States"
    _ride_referencing(memory_db, raw)
    photon = FakePhoton(
        api=feature(-87.758040, 41.965099, postcode="60640"),
        structured={"features": []},
    )
    location = geo.resolve_station(memory_db, raw, photon)
    assert location["source"] == "unlocated"
    assert location["manual_queue"] == 1
    assert "60630" in location["geocode_error"]
    assert "60640" in location["geocode_error"]

    unlocated = geo.unlocated_stations(memory_db, city="chicago")
    item = next(entry for entry in unlocated if entry["station_raw"] == raw)
    assert item["manual_queue"] is True
    assert item["zip"] == "60640"

    # A manual pin clears the queue and moves the station to located.
    geo.manual_override(memory_db, raw, 41.966437, -87.665225)
    located = geo.located_stations(memory_db, city="chicago")
    entry = next(row for row in located if row["station_raw"] == raw)
    assert entry["source"] == "manual"
    assert entry["latitude"] == 41.966437
    assert geo.station_location(memory_db, raw)["manual_queue"] == 0


def test_resolve_station_layer2_catches_hit_without_postcode(memory_db):
    # §5 Layer-2 closes the Layer-1 gap: no postcode property on the hit, but
    # its coordinates fall outside the address's ZCTA -> rejected + queued.
    raw = "4637 N Dover St, Chicago, IL 60640, United States"
    photon = FakePhoton(
        api=feature(-87.758040, 41.965099),
        structured={"features": []},
    )
    location = geo.resolve_station(memory_db, raw, photon)
    assert location["source"] == "unlocated"
    assert location["manual_queue"] == 1
    assert "60630" in location["geocode_error"]


def test_resolve_station_layer1_mismatch_queues_for_manual(memory_db):
    photon = FakePhoton(
        api=feature(-87.758040, 41.965099, postcode="60630"),
        structured={"features": []},
    )
    location = geo.resolve_station(
        memory_db, "4637 N Dover St, Chicago, IL 60640, United States", photon
    )
    assert location["source"] == "unlocated"
    assert location["manual_queue"] == 1


def test_route_map_data_direction_counts_and_struck(memory_db):
    ingest_html("one_direction.html", load_fixture("one_direction.html"), conn=memory_db)
    home = create_alias(memory_db, "home")
    work = create_alias(memory_db, "work")
    assign_station(memory_db, home, "Halsted St & 63rd St")
    assign_station(memory_db, work, "Halsted St & 69th St")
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
            WHERE end_station_raw = 'Halsted St & 69th St'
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
    assert aliases["home"]["latitude"] == 41.7793811423
    assert aliases["home"]["stations"][0]["source"] == "system_snapshot"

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
    pair = routes[("Halsted St & 63rd St", "Halsted St & 69th St")]
    assert pair["ride_count"] == 2
    assert pair["located"] is True
    assert pair["endpoint_a_location"]["kind"] == "station"
    assert pair["endpoint_a_location"]["latitude"] == 41.7793811423
    assert pair["endpoint_a_location"]["longitude"] == -87.6446208145
    assert pair["endpoint_b_location"]["latitude"] == 41.7690617203
    assert pair["endpoint_b_location"]["longitude"] == -87.6446135779

    self_route = routes[("Halsted St & 63rd St", "Halsted St & 63rd St")]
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
    assign_station(memory_db, home, "Halsted St & 63rd St")
    rebuild_routes(memory_db)
    memory_db.commit()

    st_a_key = station_endpoint_key("Halsted St & 63rd St")
    starts = geo.route_map_data(
        memory_db, route_mode="station", endpoint_key=st_a_key, endpoint="start"
    )
    assert starts["routes"] == []

    ends = geo.route_map_data(
        memory_db, route_mode="station", endpoint_key=st_a_key, endpoint="end"
    )
    assert len(ends["routes"]) == 1
    route = ends["routes"][0]
    assert route["start_count"] == 0
    assert route["end_count"] == 1
    assert route["endpoint_a_name"] == "Halsted St & 63rd St"
    assert route["endpoint_b_name"] == "Halsted St & 69th St"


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
        if route["endpoint_a_name"] == "Halsted St & 63rd St"
        and route["endpoint_b_name"] == "Halsted St & 69th St"
    )
    assert station_route["id"] == alias_route["id"]
    assert station_route["struck"] == 1
    assert station_route["reason"] == "station strike"


def test_station_endpoint_options_include_mapped_stations(memory_db):
    setup_home_work(memory_db)

    options = station_endpoint_options(memory_db)
    by_label = {option["label"]: option for option in options}
    assert set(by_label) == {
        "Halsted St & 63rd St",
        "Halsted St & 69th St",
    }
    assert by_label["Halsted St & 63rd St"]["mapped"] is True
    assert by_label["Halsted St & 63rd St"]["alias"] == "home"
    assert by_label["Halsted St & 69th St"]["alias"] == "work"
    assert by_label["Halsted St & 63rd St"]["key"] == (
        "station:Halsted St & 63rd St"
    )
    assert by_label["Halsted St & 63rd St"]["route_count"] == 2


def test_route_map_data_rejects_invalid_route_mode(memory_db):
    try:
        geo.route_map_data(memory_db, route_mode="centroid")
    except ValueError as exc:
        assert "route_mode" in str(exc)
    else:
        raise AssertionError("expected route_mode validation error")


def test_resolve_station_returns_existing_manual_override(memory_db):
    geo.manual_override(memory_db, "Halsted St & 63rd St", 40.0, -88.0)
    location = geo.resolve_station(
        memory_db, "Halsted St & 63rd St", FakePhoton(structured=feature(-87.7, 41.9))
    )
    assert location["source"] == "manual"
    assert location["latitude"] == 40.0
    assert location["longitude"] == -88.0


def test_haversine_and_radius_circle_geometry(memory_db):
    setup_home_work(memory_db)
    geo.sync_station_locations(memory_db)
    st_a = geo.station_location(memory_db, "Halsted St & 63rd St")
    st_b = geo.station_location(memory_db, "Halsted St & 69th St")
    assert st_a["latitude"] == 41.7793811423
    assert st_b["latitude"] == 41.7690617203

    distance = geo.haversine_miles(
        st_a["latitude"], st_a["longitude"],
        st_b["latitude"], st_b["longitude"],
    )
    assert 0 < distance < 1

    circle = geo.radius_circle(st_a["latitude"], st_a["longitude"], 1.0)
    ring = circle["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1]
    assert circle["properties"]["radius_miles"] == 1.0
    for longitude, latitude in ring[:-1]:
        assert geo.haversine_miles(
            st_a["latitude"], st_a["longitude"], latitude, longitude
        ) == pytest.approx(1.0, abs=0.05)


def test_alias_map_focus_station_uses_one_mile_radius(memory_db):
    setup_home_work(memory_db)
    data = geo.alias_map_focus(memory_db, station_raw="Halsted St & 63rd St")
    focus = data["focus"]
    assert focus["kind"] == "station"
    assert focus["located"] is True
    assert focus["radius_miles"] == 1.0
    assert focus["center"]["latitude"] == 41.7793811423
    assert focus["center"]["longitude"] == -87.6446208145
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
    assign_station(memory_db, home, "Halsted St & 63rd St")
    assign_station(memory_db, home, "Halsted St & 69th St")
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
        geo.alias_map_focus(memory_db, alias_id=1, station_raw="Halsted St & 63rd St")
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
    assign_station(memory_db, home, "Halsted St & 63rd St")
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
    set_strike(memory_db, route["id"], "no longer needed")

    focus = geo.route_map_focus(memory_db, route["id"])["focus"]
    assert focus["struck"] is True
    assert focus["reason"] == "no longer needed"
    assert focus["route_line"]["properties"]["struck"] == 1
    assert "Struck" in focus["caption"]
    assert "no longer needed" in focus["caption"]


def test_route_map_focus_unlocated_endpoint(memory_db):
    setup_home_work(memory_db)
    memory_db.execute(
        """
        UPDATE rides
        SET end_station_raw = '9999 Unknown Test Ave'
        WHERE id = (
            SELECT id FROM rides
            WHERE end_station_raw = 'Halsted St & 69th St'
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
