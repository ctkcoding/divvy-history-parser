import json

import pytest

from app import ingest
from app.ingest import (
    IngestError,
    backfill_price_items,
    clean_issue,
    discard_issue,
    ingest_html,
)
from tests.helpers import load_fixture


def ingest_fixture(conn, name):
    return ingest_html(name, load_fixture(name), conn=conn)


def test_complete_import_inserts_ride(memory_db):
    result = ingest_fixture(memory_db, "complete.html")
    assert result["status"] == "imported"
    assert result["counts"]["complete"] == 1
    assert result["inserted_rides"] == 1
    assert result["issue_count"] == 0
    ride = memory_db.execute("SELECT * FROM rides").fetchone()
    assert ride["cleaned"] == 0
    assert ride["details_status"] == "complete"
    assert ride["date_raw"] == "March 3, 2024"


def test_error_import_is_quarantined(memory_db):
    result = ingest_fixture(memory_db, "error.html")
    assert result["counts"]["error"] == 1
    assert result["inserted_rides"] == 0
    assert result["issue_count"] == 1
    assert memory_db.execute("SELECT COUNT(*) FROM rides").fetchone()[0] == 0
    issue = memory_db.execute("SELECT * FROM import_issues").fetchone()
    assert issue["status"] == "pending"
    assert "Something went wrong" in issue["error_reason"]
    preview = json.loads(issue["parsed_preview"])
    assert preview["date_raw"] == "July 20, 2024"
    assert "Components__Wrapper" in issue["raw_html"]


def test_collapsed_import_is_quarantined(memory_db):
    result = ingest_fixture(memory_db, "collapsed.html")
    assert result["counts"]["collapsed"] == 1
    assert result["inserted_rides"] == 0
    assert result["issue_count"] == 1
    issue = memory_db.execute("SELECT * FROM import_issues").fetchone()
    assert "collapsed" in issue["error_reason"].lower()


def test_missing_start_is_quarantined(memory_db):
    result = ingest_fixture(memory_db, "missing_start.html")
    assert result["inserted_rides"] == 0
    assert result["issue_count"] == 1
    issue = memory_db.execute("SELECT * FROM import_issues").fetchone()
    assert "Missing start station" in issue["error_reason"]
    assert "Missing start time" in issue["error_reason"]


def test_duplicate_ride_is_quarantined_not_inserted(memory_db):
    result = ingest_fixture(memory_db, "duplicate.html")
    assert result["inserted_rides"] == 1
    assert result["counts"]["duplicate"] == 1
    assert result["issue_count"] == 1
    assert memory_db.execute("SELECT COUNT(*) FROM rides").fetchone()[0] == 1
    issue = memory_db.execute("SELECT * FROM import_issues").fetchone()
    assert issue["error_reason"] == "Duplicate ride already exists"


def test_same_html_reimport_is_no_op(memory_db):
    first = ingest_fixture(memory_db, "complete.html")
    second = ingest_fixture(memory_db, "complete.html")
    assert first["status"] == "imported"
    assert second["status"] == "duplicate_import"
    assert memory_db.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 1
    assert memory_db.execute("SELECT COUNT(*) FROM rides").fetchone()[0] == 1


def test_empty_and_non_html_uploads_rejected():
    with pytest.raises(IngestError):
        ingest.validate_html("empty.html", "")
    with pytest.raises(IngestError):
        ingest.validate_html("plain.txt", "just plain text")


def test_upload_size_limit(monkeypatch):
    assert ingest.MAX_UPLOAD_BYTES == 20 * 1024 * 1024
    monkeypatch.setattr(ingest, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(IngestError, match="too large"):
        ingest.validate_html("big.html", "<html>" + "x" * 10)


def test_ingest_stores_price_items_and_parking_flag(memory_db):
    result = ingest_fixture(memory_db, "ebike_parking.html")
    assert result["inserted_rides"] == 1
    ride = memory_db.execute("SELECT * FROM rides").fetchone()
    assert ride["bike_type"] == "cosmo"
    assert ride["has_parking_fee"] == 1
    items = json.loads(ride["price_items"])
    labels = [item["label"] for item in items]
    assert "Parking fee (out of station)" in labels
    assert "Parking fee waiver" in labels
    assert items[labels.index("Parking fee waiver")]["amount"] == -2.0
    assert ride["free_ebike_program"] == 0


def test_ingest_free_low_assist_program_flag(memory_db):
    result = ingest_fixture(memory_db, "free_low_assist.html")
    assert result["inserted_rides"] == 1
    ride = memory_db.execute("SELECT * FROM rides").fetchone()
    assert ride["bike_type"] == "cosmo"
    assert ride["price_total"] == 0.0
    assert ride["free_ebike_program"] == 1
    labels = [item["label"] for item in json.loads(ride["price_items"])]
    assert "Ebike ride with low assist" in labels


def test_clean_collapsed_issue_into_cleaned_ride(memory_db):
    ingest_fixture(memory_db, "collapsed.html")
    issue_id = memory_db.execute("SELECT id FROM import_issues").fetchone()[0]
    result = clean_issue(issue_id, conn=memory_db)
    assert result["status"] == "cleaned"
    ride = memory_db.execute("SELECT * FROM rides WHERE id = ?", (result["ride_id"],)).fetchone()
    assert ride["cleaned"] == 1
    assert ride["details_status"] == "collapsed"
    assert ride["start_station_raw"] is None
    issue = memory_db.execute("SELECT * FROM import_issues WHERE id = ?", (issue_id,)).fetchone()
    assert issue["status"] == "cleaned"
    assert issue["cleaned_ride_id"] == result["ride_id"]


def test_clean_missing_start_issue(memory_db):
    ingest_fixture(memory_db, "missing_start.html")
    issue_id = memory_db.execute("SELECT id FROM import_issues").fetchone()[0]
    result = clean_issue(issue_id, conn=memory_db)
    ride = memory_db.execute("SELECT * FROM rides WHERE id = ?", (result["ride_id"],)).fetchone()
    assert ride["cleaned"] == 1
    assert ride["end_station_raw"] == "Test Rd & Demo Blvd"


def test_discard_issue_retains_record(memory_db):
    ingest_fixture(memory_db, "collapsed.html")
    issue_id = memory_db.execute("SELECT id FROM import_issues").fetchone()[0]
    discard_issue(issue_id, conn=memory_db)
    issue = memory_db.execute("SELECT * FROM import_issues WHERE id = ?", (issue_id,)).fetchone()
    assert issue["status"] == "discarded"
    assert memory_db.execute("SELECT COUNT(*) FROM rides").fetchone()[0] == 0


def test_duplicate_issue_cannot_be_cleaned(memory_db):
    ingest_fixture(memory_db, "duplicate.html")
    issue_id = memory_db.execute(
        "SELECT id FROM import_issues WHERE error_reason LIKE 'Duplicate ride%'"
    ).fetchone()[0]
    with pytest.raises(IngestError, match="Duplicate issues cannot be cleaned"):
        clean_issue(issue_id, conn=memory_db)


def test_already_processed_issue_rejected(memory_db):
    ingest_fixture(memory_db, "collapsed.html")
    issue_id = memory_db.execute("SELECT id FROM import_issues").fetchone()[0]
    discard_issue(issue_id, conn=memory_db)
    with pytest.raises(IngestError, match="already discarded"):
        clean_issue(issue_id, conn=memory_db)


def test_backfill_price_items_updates_null_columns(memory_db):
    ingest_fixture(memory_db, "complete.html")
    memory_db.execute(
        "UPDATE rides SET price_items = NULL, has_parking_fee = 0, free_ebike_program = 0"
    )
    memory_db.commit()

    result = backfill_price_items(
        memory_db, load_fixture("complete.html"), filename="complete.html"
    )
    assert result["updated"] == 1
    assert result["skipped"] == 0
    assert result["missing"] == 0

    ride = memory_db.execute("SELECT * FROM rides").fetchone()
    assert ride["price_items"] is not None
    assert ride["has_parking_fee"] == 0
    assert ride["free_ebike_program"] == 0
    labels = [item["label"] for item in json.loads(ride["price_items"])]
    assert "Free unlock" in labels
    assert "Total" in labels

    second = backfill_price_items(
        memory_db, load_fixture("complete.html"), filename="complete.html"
    )
    assert second["updated"] == 0
    assert second["skipped"] == 1


def test_backfill_sets_free_program_flag(memory_db):
    ingest_fixture(memory_db, "free_low_assist.html")
    memory_db.execute(
        "UPDATE rides SET price_items = NULL, free_ebike_program = 0"
    )
    memory_db.commit()

    result = backfill_price_items(
        memory_db, load_fixture("free_low_assist.html"), filename="free_low_assist.html"
    )
    assert result["updated"] == 1
    ride = memory_db.execute("SELECT * FROM rides").fetchone()
    assert ride["free_ebike_program"] == 1
    assert ride["price_items"] is not None


def test_backfill_rejects_mismatched_source_html(memory_db):
    ingest_fixture(memory_db, "complete.html")
    with pytest.raises(IngestError, match="does not match"):
        backfill_price_items(
            memory_db, load_fixture("error.html"), filename="error.html"
        )


def test_ingest_labels_city(memory_db):
    result = ingest_html(
        "nyc_complete.html", load_fixture("nyc_complete.html"), conn=memory_db, city="nyc"
    )
    assert result["status"] == "imported"
    assert result["inserted_rides"] == 1
    row = memory_db.execute("SELECT city FROM imports").fetchone()
    assert row["city"] == "nyc"


def test_ingest_unknown_city_defaults_to_chicago(memory_db):
    ingest_html(
        "complete.html", load_fixture("complete.html"), conn=memory_db, city="bogus"
    )
    row = memory_db.execute("SELECT city FROM imports").fetchone()
    assert row["city"] == "chicago"


def test_ingest_default_city_is_chicago(memory_db):
    ingest_html("complete.html", load_fixture("complete.html"), conn=memory_db)
    row = memory_db.execute("SELECT city FROM imports").fetchone()
    assert row["city"] == "chicago"


@pytest.mark.parametrize("fixture", ["nyc_complete.html", "dc_complete.html"])
def test_per_city_fixtures_parse_complete_cards(memory_db, fixture):
    result = ingest_html(fixture, load_fixture(fixture), conn=memory_db)
    assert result["status"] == "imported"
    assert result["counts"]["complete"] == 1
    assert result["inserted_rides"] == 1
    ride = memory_db.execute("SELECT * FROM rides").fetchone()
    assert ride["start_station_raw"] is not None
    assert ride["end_station_raw"] is not None
    # City-specific rideable image assets still parse to the shared type token.
    assert ride["bike_type"] == "classic_v2"
