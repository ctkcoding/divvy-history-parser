"""Upload -> parse -> normalize -> SQLite import, with quarantine workflow."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from parser.ride_parser import CARD_TESTID, WRAPPER_CLASS, markup_signature, parse_report, parse_rides

from app.cities import DEFAULT_CITY, get_city
from app.db import connect, init_db
from app.routes import rebuild_routes

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
FREE_EBIKE_PROGRAM_LABEL = "ebike ride with low assist"
FREE_EBIKE_BIKE_TYPES = {"cosmo", "electric_v2"}


class IngestError(Exception):
    """A user-facing upload/parse validation failure."""


def validate_html(filename: str, html: str) -> None:
    if not html or not html.strip():
        raise IngestError("The uploaded file is empty.")
    size = len(html.encode("utf-8"))
    if size > MAX_UPLOAD_BYTES:
        raise IngestError(f"Upload is too large ({size} bytes); limit is {MAX_UPLOAD_BYTES} bytes.")
    lower = html.lower()
    looks_html = "<html" in lower or "<body" in lower or CARD_TESTID in html or WRAPPER_CLASS in html
    if not looks_html:
        raise IngestError("The uploaded file does not look like HTML with ride cards.")


def make_dedup_key(record: dict[str, Any]) -> str:
    fields = [
        record.get("date_raw"),
        record.get("start_station_raw"),
        record.get("start_time_raw"),
        record.get("end_station_raw"),
        record.get("end_time_raw"),
        record.get("bike_id"),
    ]
    payload = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parsed_preview(record: dict[str, Any]) -> str:
    preview = {key: value for key, value in record.items() if key != "raw_html"}
    return json.dumps(preview, sort_keys=True)


def free_ebike_program(record: dict[str, Any]) -> int:
    """Flag a free e-bike ride whose price breakdown shows the low-assist label."""
    if record.get("bike_type") not in FREE_EBIKE_BIKE_TYPES:
        return 0
    if record.get("price_total") != 0:
        return 0
    for item in record.get("price_items") or []:
        label = str(item.get("label") or "").casefold()
        amount = item.get("amount")
        if label == FREE_EBIKE_PROGRAM_LABEL and isinstance(amount, (int, float)) and amount == 0:
            return 1
    return 0


def _insert_issue(conn: sqlite3.Connection, import_id: int, record: dict[str, Any], reason: str) -> None:
    conn.execute(
        """
        INSERT INTO import_issues (import_id, raw_html, parsed_preview, error_reason, status)
        VALUES (?, ?, ?, ?, 'pending')
        """,
        (import_id, record["raw_html"], parsed_preview(record), reason),
    )


def _insert_ride(conn: sqlite3.Connection, import_id: int, record: dict[str, Any], dedup_key: str, cleaned: bool) -> int:
    cursor = conn.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw, end_station_raw,
            end_time_raw, duration_raw, duration_minutes, price_summary_raw,
            price_total_raw, price_total, price_items, has_parking_fee,
            free_ebike_program, bike_id, bike_type, details_status, cleaned, dedup_key
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            import_id,
            record["date_raw"],
            record.get("start_station_raw"),
            record.get("start_time_raw"),
            record.get("end_station_raw"),
            record.get("end_time_raw"),
            record.get("duration_raw"),
            record.get("duration_minutes"),
            record.get("price_summary_raw"),
            record.get("price_total_raw"),
            record.get("price_total"),
            json.dumps(record.get("price_items") or []),
            1 if record.get("has_parking_fee") else 0,
            free_ebike_program(record),
            record.get("bike_id"),
            record.get("bike_type"),
            record["details_status"],
            1 if cleaned else 0,
            dedup_key,
        ),
    )
    return cursor.lastrowid


def ingest_html(
    filename: str,
    html: str,
    db_path=None,
    conn: sqlite3.Connection | None = None,
    city: str = DEFAULT_CITY,
) -> dict[str, Any]:
    """Import an extension HTML capture transactionally.

    Returns a summary dict. A same-HTML re-import is rejected as a no-op; duplicate
    rides inside different uploads become pending issues and never become rides.
    ``city`` labels the import (denormalized; per-city databases keep it constant
    but make later merging/auditing trivial).
    """
    validate_html(filename, html)
    city_key = get_city(city).key

    owns_connection = conn is None
    if conn is None:
        conn = connect(db_path)
        init_db(conn)

    try:
        html_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()
        existing = conn.execute("SELECT * FROM imports WHERE html_hash = ?", (html_hash,)).fetchone()
        if existing is not None:
            return {
                "status": "duplicate_import",
                "message": "This exact HTML file was already imported; no rides were added.",
                "import_id": existing["id"],
                "counts": {
                    "complete": existing["complete_count"],
                    "error": existing["error_count"],
                    "collapsed": existing["collapsed_count"],
                    "duplicate": existing["duplicate_count"],
                },
            }

        records = parse_rides(html)
        report = parse_report(records)
        if report["total"] == 0:
            raise IngestError("No ride cards were found in the uploaded HTML.")

        signature = markup_signature(html)
        duplicate_count = 0

        with conn:
            cursor = conn.execute(
                """
                INSERT INTO imports (
                    filename, html_hash, markup_signature, complete_count,
                    error_count, collapsed_count, duplicate_count, city
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    filename,
                    html_hash,
                    signature,
                    report["complete"],
                    report["error"],
                    report["collapsed"],
                    city_key,
                ),
            )
            import_id = cursor.lastrowid
            inserted_rides = 0
            issue_count = 0

            for record in records:
                status = record["details_status"]
                if status == "error":
                    _insert_issue(conn, import_id, record, record.get("error_reason") or "Ride details failed")
                    issue_count += 1
                    continue
                if status == "collapsed":
                    _insert_issue(
                        conn,
                        import_id,
                        record,
                        record.get("error_reason") or "Ride details collapsed or not expanded",
                    )
                    issue_count += 1
                    continue

                if record.get("parse_error"):
                    _insert_issue(conn, import_id, record, record["parse_error"])
                    issue_count += 1
                    continue

                dedup_key = make_dedup_key(record)
                duplicate = conn.execute(
                    "SELECT id FROM rides WHERE dedup_key = ?", (dedup_key,)
                ).fetchone()
                if duplicate is not None:
                    _insert_issue(conn, import_id, record, "Duplicate ride already exists")
                    duplicate_count += 1
                    issue_count += 1
                    continue

                _insert_ride(conn, import_id, record, dedup_key, cleaned=False)
                inserted_rides += 1

            conn.execute(
                "UPDATE imports SET duplicate_count = ? WHERE id = ?",
                (duplicate_count, import_id),
            )
            rebuild_routes(conn)

        return {
            "status": "imported",
            "message": f"Imported {inserted_rides} rides; {issue_count} cards quarantined.",
            "import_id": import_id,
            "filename": filename,
            "counts": {
                "complete": report["complete"],
                "error": report["error"],
                "collapsed": report["collapsed"],
                "duplicate": duplicate_count,
            },
            "inserted_rides": inserted_rides,
            "issue_count": issue_count,
        }
    finally:
        if owns_connection:
            conn.close()


def backfill_price_items(
    conn: sqlite3.Connection,
    html: str,
    filename: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Backfill price breakdown columns from an already imported HTML capture.

    The source HTML hash must match an existing ``imports`` row. Rides are matched
    by dedup key and only null price-item columns are updated unless ``overwrite``
    is set. The function does not create rides or rebuild routes.
    """
    validate_html(filename or "backfill.html", html)
    html_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()
    import_row = conn.execute(
        "SELECT id, filename FROM imports WHERE html_hash = ?", (html_hash,)
    ).fetchone()
    if import_row is None:
        raise IngestError("Source HTML does not match any imported HTML; nothing was backfilled.")

    records = parse_rides(html)
    updated = 0
    skipped = 0
    missing = 0
    ignored = 0

    with conn:
        for record in records:
            if record["details_status"] != "complete" or record.get("parse_error"):
                ignored += 1
                continue
            dedup_key = make_dedup_key(record)
            ride = conn.execute(
                "SELECT id, price_items FROM rides WHERE dedup_key = ?", (dedup_key,)
            ).fetchone()
            if ride is None:
                missing += 1
                continue
            if ride["price_items"] is not None and not overwrite:
                skipped += 1
                continue
            conn.execute(
                """
                UPDATE rides
                SET price_items = ?, has_parking_fee = ?, free_ebike_program = ?
                WHERE id = ?
                """,
                (
                    json.dumps(record.get("price_items") or []),
                    1 if record.get("has_parking_fee") else 0,
                    free_ebike_program(record),
                    ride["id"],
                ),
            )
            updated += 1

    return {
        "status": "backfilled",
        "import_id": import_row["id"],
        "filename": import_row["filename"],
        "html_hash": html_hash,
        "records": len(records),
        "updated": updated,
        "skipped": skipped,
        "missing": missing,
        "ignored": ignored,
    }


def _issue_row(conn: sqlite3.Connection, issue_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM import_issues WHERE id = ?", (issue_id,)).fetchone()
    if row is None:
        raise IngestError(f"Issue {issue_id} does not exist.")
    return row


def clean_issue(issue_id: int, db_path=None, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Turn a pending non-duplicate issue into a ride flagged as cleaned."""
    owns_connection = conn is None
    if conn is None:
        conn = connect(db_path)
        init_db(conn)
    try:
        row = _issue_row(conn, issue_id)
        if row["status"] != "pending":
            raise IngestError(f"Issue {issue_id} is already {row['status']}.")
        if row["error_reason"].startswith("Duplicate ride"):
            raise IngestError("Duplicate issues cannot be cleaned; they must not inflate route frequency.")

        preview = json.loads(row["parsed_preview"])
        dedup_key = make_dedup_key(preview)
        existing = conn.execute("SELECT id FROM rides WHERE dedup_key = ?", (dedup_key,)).fetchone()
        if existing is not None:
            raise IngestError("This issue matches an existing ride and cannot be cleaned as a duplicate.")

        with conn:
            ride_id = _insert_ride(conn, row["import_id"], preview, dedup_key, cleaned=True)
            conn.execute(
                "UPDATE import_issues SET status = 'cleaned', cleaned_ride_id = ? WHERE id = ?",
                (ride_id, issue_id),
            )
            rebuild_routes(conn)

        return {"status": "cleaned", "issue_id": issue_id, "ride_id": ride_id}
    finally:
        if owns_connection:
            conn.close()


def discard_issue(issue_id: int, db_path=None, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Mark a pending issue discarded while retaining the issue record."""
    owns_connection = conn is None
    if conn is None:
        conn = connect(db_path)
        init_db(conn)
    try:
        row = _issue_row(conn, issue_id)
        if row["status"] != "pending":
            raise IngestError(f"Issue {issue_id} is already {row['status']}.")
        with conn:
            conn.execute("UPDATE import_issues SET status = 'discarded' WHERE id = ?", (issue_id,))
        return {"status": "discarded", "issue_id": issue_id}
    finally:
        if owns_connection:
            conn.close()
