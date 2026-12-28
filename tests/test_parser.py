from parser.ride_parser import BIKE_ASSET_RE, parse_report, parse_rides
from tests.helpers import load_fixture

ASSET_BASE = "https://cdn.lyft.com/static/lastmile/rideable-assets/assets-per-region"


def test_bike_asset_names_across_city_systems():
    # Real rideable-image asset names observed in captures for each Lyft
    # system; the captured suffix feeds app.pricing.VEHICLE_CLASS_MAP.
    cases = {
        f"{ASSET_BASE}/chi/divvy_bike_classic_v2@xxxhdpi.png": "classic_v2",
        f"{ASSET_BASE}/chi/divvy_bike_cosmo@xxxhdpi.png": "cosmo",
        f"{ASSET_BASE}/chi/divvy_bike_electric_v2@xxxhdpi.png": "electric_v2",
        f"{ASSET_BASE}/bkn/motivate_bike_classic_v2@xxxhdpi.png": "classic_v2",
        f"{ASSET_BASE}/bkn/citi_bike_cosmo@xxxhdpi.png": "cosmo",
        f"{ASSET_BASE}/dca/capital_bike_classic_v2@xxxhdpi.png": "classic_v2",
        f"{ASSET_BASE}/dca/cabi_cosmo@xxxhdpi.png": "cosmo",
    }
    for src, expected in cases.items():
        match = BIKE_ASSET_RE.search(src)
        assert match is not None, src
        assert match.group(1) == expected, src


def test_unrelated_image_src_yields_no_bike_type():
    match = BIKE_ASSET_RE.search(f"{ASSET_BASE}/bkn/lyft_logo@xxxhdpi.png")
    assert match is None


def test_complete_fixture_fields():
    records = parse_rides(load_fixture("complete.html"))
    assert len(records) == 1
    record = records[0]
    assert record["details_status"] == "complete"
    assert record["date_raw"] == "March 3, 2024"
    assert record["start_station_raw"] == "Example Ave & Sample St"
    assert record["start_time_raw"] == "Started at 9:15 AM"
    assert record["end_station_raw"] == "Test Rd & Demo Blvd"
    assert record["end_time_raw"] == "Ended at 9:20 AM"
    assert record["duration_raw"] == "5 min"
    assert record["duration_minutes"] == 5.0
    assert record["price_summary_raw"] == "$0.00"
    assert record["price_total_raw"] == "$0.00"
    assert record["price_total"] == 0.0
    assert record["price_items"] == [
        {"label": "Free unlock", "amount_raw": "$0.00", "amount": 0.0},
        {"label": "Total", "amount_raw": "$0.00", "amount": 0.0},
    ]
    assert record["has_parking_fee"] is False
    assert record["bike_id"] == "T1005"
    assert record["bike_type"] == "classic_v2"
    assert record["parse_error"] is None
    assert "Components__Wrapper" in record["raw_html"]


def test_error_fixture_is_quarantined_record():
    records = parse_rides(load_fixture("error.html"))
    record = records[0]
    assert record["details_status"] == "error"
    assert "Something went wrong" in record["error_reason"]
    assert record["start_station_raw"] is None


def test_collapsed_fixture_is_not_complete():
    records = parse_rides(load_fixture("collapsed.html"))
    record = records[0]
    assert record["details_status"] == "collapsed"
    assert record["start_station_raw"] is None
    assert record["end_station_raw"] is None


def test_missing_start_has_structured_error():
    records = parse_rides(load_fixture("missing_start.html"))
    record = records[0]
    assert record["details_status"] == "complete"
    assert record["start_station_raw"] is None
    assert record["start_time_raw"] is None
    assert record["end_station_raw"] == "Test Rd & Demo Blvd"
    assert "Missing start station" in record["parse_error"]
    assert "Missing start time" in record["parse_error"]


def test_fixture_reports():
    assert parse_report(parse_rides(load_fixture("complete.html"))) == {
        "total": 1,
        "complete": 1,
        "error": 0,
        "collapsed": 0,
    }
    assert parse_report(parse_rides(load_fixture("error.html")))["error"] == 1
    assert parse_report(parse_rides(load_fixture("collapsed.html")))["collapsed"] == 1
    assert parse_report(parse_rides(load_fixture("duplicate.html")))["complete"] == 2


def test_price_breakdown_extracts_parking_tax_and_waiver():
    records = parse_rides(load_fixture("ebike_parking.html"))
    assert len(records) == 1
    record = records[0]
    assert record["details_status"] == "complete"
    assert record["bike_type"] == "cosmo"
    assert record["price_total"] == 2.07
    assert record["has_parking_fee"] is True

    labels = [item["label"] for item in record["price_items"]]
    assert labels == [
        "Free unlock",
        "Ebike ride ($0.20 per min for 9 min)",
        "Parking fee (out of station)",
        "Parking fee waiver",
        "Chicago Transaction Tax",
        "Total",
    ]
    amounts = {item["label"]: item["amount"] for item in record["price_items"]}
    assert amounts["Parking fee (out of station)"] == 2.0
    assert amounts["Parking fee waiver"] == -2.0
    assert amounts["Chicago Transaction Tax"] == 0.27
    assert amounts["Total"] == 2.07


def test_wrapper_only_fragment_is_supported():
    fragment = load_fixture("complete.html").split("<div class=\"Components__Wrapper")[1]
    fragment = '<div class="Components__Wrapper' + fragment
    records = parse_rides(fragment)
    assert len(records) == 1
    assert records[0]["details_status"] == "complete"
