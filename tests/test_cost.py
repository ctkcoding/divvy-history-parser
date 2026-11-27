from app.aliases import assign_station, create_alias
from app.cost import COST_MESSAGE, cost_context
from app.ingest import ingest_html
from app.routes import get_routes, rebuild_routes, set_strike
from tests.helpers import load_fixture


def setup_routes(conn):
    ingest_html("routes.html", load_fixture("routes.html"), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Example Ave & Sample St")
    assign_station(conn, work, "Test Rd & Demo Blvd")
    rebuild_routes(conn)


def test_cost_is_a_stub_with_no_rate_logic(memory_db):
    setup_routes(memory_db)
    context = cost_context(memory_db)
    assert context["message"] == COST_MESSAGE == "Under construction"
    assert set(context.keys()) == {"message", "future_routes"}
    assert "formula" not in context
    assert "rates" not in context


def test_cost_view_excludes_struck_routes(memory_db):
    setup_routes(memory_db)
    home_work = next(route for route in get_routes(memory_db) if route["ride_count"] == 2)
    set_strike(memory_db, home_work["id"], "prefer walking")
    context = cost_context(memory_db)
    future_ids = {route["id"] for route in context["future_routes"]}
    assert home_work["id"] not in future_ids
    assert all(route["struck"] == 0 for route in context["future_routes"])
