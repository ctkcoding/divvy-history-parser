#!/usr/bin/env python3
"""Backfill price breakdown columns for already imported ride-history HTML captures."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import connect, init_db  # noqa: E402
from app.ingest import IngestError, backfill_price_items  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Backfill rides.price_items, has_parking_fee, and free_ebike_program "
        "from an HTML capture that was already imported."
    )
    parser.add_argument(
        "--db",
        default=str(ROOT / "app" / "data" / "divvy.db"),
        help="SQLite database path (default: app/data/divvy.db).",
    )
    parser.add_argument(
        "--html",
        nargs="+",
        required=True,
        help="Source HTML capture path(s). Each hash must match an existing import.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Update rides even when price_items is already populated.",
    )
    args = parser.parse_args()

    conn = connect(args.db)
    init_db(conn)
    failures = 0
    try:
        for html_path in args.html:
            path = Path(html_path)
            html = path.read_text(encoding="utf-8")
            try:
                result = backfill_price_items(
                    conn,
                    html,
                    filename=path.name,
                    overwrite=args.overwrite,
                )
            except IngestError as exc:
                print(f"{path}: {exc}")
                failures += 1
                continue
            print(
                f"{path}: updated={result['updated']} skipped={result['skipped']} "
                f"missing={result['missing']} ignored={result['ignored']} "
                f"import={result['filename']}"
            )
    finally:
        conn.close()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
