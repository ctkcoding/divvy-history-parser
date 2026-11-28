from pathlib import Path

import pytest

from parser.ride_parser import parse_report, parse_rides
from tests.helpers import load_fixture

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_complete_fixture_fields():
    records = parse_rides(load_fixture("complete.html"))
    assert len(records) == 1
    record = records[0]
    assert record["details_status"] == "complete"
    assert record["date_raw"] == "May 13, 2024"
    assert record["start_station_raw"] == "Example Ave & Sample St"
    assert record["start_time_raw"] == "Started at 10:09 AM"
    assert record["end_station_raw"] == "Test Rd & Demo Blvd"
    assert record["end_time_raw"] == "Ended at 10:13 AM"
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
    assert record["end_station_raw"] == "Sample Ave & Demo St"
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


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("single.html", {"total": 1, "complete": 1, "error": 0, "collapsed": 0}),
        ("double.html", {"total": 2, "complete": 2, "error": 0, "collapsed": 0}),
        ("24_hist.html", {"total": 930, "complete": 901, "error": 20, "collapsed": 9}),
    ],
)
def test_real_sample_counts(filename, expected):
    path = DATA_DIR / "2025" / filename
    if not path.exists():
        pytest.skip(f"{path} is gitignored/local-only")
    assert parse_report(parse_rides(path.read_text(encoding="utf-8"))) == expected


def test_latest_current_capture():
    path = DATA_DIR / "2026" / "Ride history _ Divvy-1735000000000.html"
    if not path.exists():
        pytest.skip(f"{path} is gitignored/local-only")
    records = parse_rides(path.read_text(encoding="utf-8"))
    assert parse_report(records) == {"total": 2336, "complete": 2336, "error": 0, "collapsed": 0}
    assert records[0]["date_raw"] == "May 13, 2024"
    assert records[0]["start_station_raw"] == "Example Ave & Sample St"
    assert records[0]["end_station_raw"] == "Test Rd & Demo Blvd"
    assert records[0]["duration_minutes"] == 5.0
    assert records[0]["price_total"] == 0.0


def test_point_in_time_snapshot():
    path = DATA_DIR / "2026" / "divvy_rip_20240115.html"
    if not path.exists():
        pytest.skip(f"{path} is gitignored/local-only")
    assert parse_report(parse_rides(path.read_text(encoding="utf-8"))) == {
        "total": 10,
        "complete": 2,
        "error": 0,
        "collapsed": 8,
    }
