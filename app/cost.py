"""Annual cost placeholder: stub only, no rate inputs or formulas."""

from __future__ import annotations

import sqlite3

from app.routes import get_active_routes

COST_MESSAGE = "Under construction"


def cost_context(conn: sqlite3.Connection) -> dict[str, object]:
    """Future-needs/cost view excludes struck routes but has no rate logic."""
    return {
        "message": COST_MESSAGE,
        "future_routes": get_active_routes(conn),
    }
