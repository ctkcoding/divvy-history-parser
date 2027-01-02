import json
from datetime import datetime

import pytest

from app import db
from app.aliases import assign_station, create_alias
from app.cost import (
    COST_SETTINGS_DEFAULTS,
    build_pricing_summary,
    cost_context,
    cost_settings_defaults,
    load_cost_settings,
    observed_parking_share,
    save_cost_settings,
)
from app.ingest import ingest_html
from app.pricing import (
    CHICAGO,
    DC,
    NYC,
    TIER_LABELS,
    TIERS,
    classic_breakdown,
    classic_ride_fee,
    ebike_breakdown,
    ebike_ride_fee,
    expected_ride_cost,
    get_pricing,
    parking_fee,
    tax_amount,
    unlock_fee,
    vehicle_class,
)
from app.routes import get_routes, rebuild_routes, set_strike
from tests.helpers import load_fixture

TEST_PIVOT = datetime(2024, 1, 1)


def set_test_pivot(conn):
    db.set_setting(conn, "routes_pivot_date", TEST_PIVOT.strftime("%Y-%m-%d"))


def setup_routes(conn):
    set_test_pivot(conn)
    ingest_html("routes.html", load_fixture("routes.html"), conn=conn)
    home = create_alias(conn, "home")
    work = create_alias(conn, "work")
    assign_station(conn, home, "Halsted St & 63rd St")
    assign_station(conn, work, "Halsted St & 69th St")
    rebuild_routes(conn)


def route_by_names(routes, name_a, name_b):
    return next(
        route
        for route in routes
        if route["endpoint_a_name"] == name_a and route["endpoint_b_name"] == name_b
    )


def test_vehicle_mapping_never_assumes_classic_for_unknown():
    assert vehicle_class("classic_v2") == "classic"
    assert vehicle_class("cosmo") == "ebike"
    assert vehicle_class("electric_v2") == "ebike"
    assert vehicle_class(None) == "unknown"
    assert vehicle_class("mystery_bike") == "unknown"


def test_two_tier_constants_only():
    assert TIERS == ("non_member", "annual_member")
    assert TIER_LABELS == {
        "non_member": "Non-member single ride",
        "annual_member": "Annual member",
    }
    assert "day_pass" not in TIERS
    assert "d4e" not in TIERS


def test_classic_cost_boundaries():
    assert classic_ride_fee(CHICAGO, "non_member", 5) == pytest.approx(1.00)
    assert classic_ride_fee(CHICAGO, "annual_member", 60) == 0.0
    assert classic_ride_fee(CHICAGO, "annual_member", 61) == pytest.approx(0.20)
    assert classic_ride_fee(CHICAGO, "annual_member", 90) == pytest.approx(6.00)
    assert (
        classic_ride_fee(CHICAGO, "annual_member", 45, annual_classic_free_minutes=45)
        == 0.0
    )
    assert (
        classic_ride_fee(CHICAGO, "annual_member", 46, annual_classic_free_minutes=45)
        == pytest.approx(0.20)
    )

    breakdown = classic_breakdown(
        CHICAGO, "annual_member", 90, annual_classic_free_minutes=60
    )
    assert breakdown["covered_minutes"] == 60.0
    assert breakdown["charged_minutes"] == 30.0
    assert breakdown["fee"] == pytest.approx(6.00)


def test_ebike_cap_boundaries_and_covered_window():
    assert ebike_ride_fee(CHICAGO, "non_member", 10) == pytest.approx(4.40)
    assert ebike_ride_fee(CHICAGO, "annual_member", 29) == pytest.approx(5.80)
    assert ebike_ride_fee(CHICAGO, "annual_member", 30) == pytest.approx(6.00)
    assert ebike_ride_fee(CHICAGO, "annual_member", 31) == pytest.approx(6.00)
    assert ebike_ride_fee(CHICAGO, "annual_member", 45) == pytest.approx(6.00)
    assert ebike_ride_fee(CHICAGO, "annual_member", 46) == pytest.approx(6.20)
    assert ebike_ride_fee(CHICAGO, "annual_member", 50) == pytest.approx(7.00)

    breakdown_31 = ebike_breakdown(CHICAGO, "annual_member", 31)
    assert breakdown_31["covered_minutes"] == 1.0
    assert breakdown_31["fee"] == pytest.approx(6.00)

    breakdown_50 = ebike_breakdown(CHICAGO, "annual_member", 50)
    assert breakdown_50["covered_minutes"] == 15.0
    assert breakdown_50["charged_minutes"] == 35.0
    assert breakdown_50["fee"] == pytest.approx(7.00)


def test_unlock_and_parking_rates():
    assert unlock_fee(CHICAGO, "non_member") == 1.0
    assert unlock_fee(CHICAGO, "annual_member") == 0.0
    assert parking_fee(CHICAGO, "non_member") == 3.0
    assert parking_fee(CHICAGO, "annual_member") == 2.0
    assert parking_fee(CHICAGO, "non_member", waived=True) == 0.0


def test_tax_and_parking_only_on_ebike():
    classic_only = expected_ride_cost(
        CHICAGO, "non_member", 1.0, 0.0, 10.0, 10.0, 18.75, False, 15.0, 60.0
    )
    assert classic_only["parking_fee"] == 0.0
    assert classic_only["tax"] == 0.0
    assert classic_only["unlock_fee"] == 1.0
    assert classic_only["total"] == pytest.approx(3.00)

    ebike_only = expected_ride_cost(
        CHICAGO, "non_member", 0.0, 1.0, 10.0, 10.0, 18.75, False, 15.0, 60.0
    )
    assert ebike_only["parking_fee"] == pytest.approx(0.5625)
    assert ebike_only["tax"] == pytest.approx(0.894375)
    assert ebike_only["total"] == pytest.approx(6.856875)

    waived = expected_ride_cost(
        CHICAGO, "non_member", 0.0, 1.0, 10.0, 10.0, 18.75, True, 15.0, 60.0
    )
    assert waived["parking_fee"] == 0.0
    assert waived["tax"] == pytest.approx(0.81)
    assert waived["total"] == pytest.approx(6.21)

    assert tax_amount(CHICAGO, "classic", 10.0, 15.0) == 0.0
    assert tax_amount(CHICAGO, "ebike", 10.0, 15.0) == pytest.approx(1.50)


def test_cost_settings_defaults_and_historical_parking_rate(memory_db):
    assert COST_SETTINGS_DEFAULTS["cost_membership_tier"] == "non_member"
    assert COST_SETTINGS_DEFAULTS["cost_membership_fee"] == "143.90"
    assert COST_SETTINGS_DEFAULTS["cost_parking_share"] == "18.75"
    assert COST_SETTINGS_DEFAULTS["cost_parking_source"] == "manual"
    assert COST_SETTINGS_DEFAULTS["cost_tax_rate"] == "15"
    assert COST_SETTINGS_DEFAULTS["annual_classic_free_minutes"] == "60"
    assert COST_SETTINGS_DEFAULTS["cost_projection_multiplier"] == "1.0"

    settings = load_cost_settings(memory_db)
    assert settings["tier"] == "non_member"
    assert settings["tier_label"] == "Non-member single ride"
    assert settings["membership_fee"] == pytest.approx(143.90)
    assert settings["parking_share"] == pytest.approx(18.75)
    assert settings["parking_source"] == "manual"
    assert settings["tax_rate"] == pytest.approx(15.0)
    assert settings["annual_classic_free_minutes"] == pytest.approx(60.0)


def test_get_pricing_defaults_to_chicago():
    assert get_pricing(None) is CHICAGO
    assert get_pricing("chicago") is CHICAGO
    assert get_pricing("bogus") is CHICAGO
    assert get_pricing("nyc") is NYC
    assert get_pricing("dc") is DC


def test_city_settings_defaults():
    chicago = cost_settings_defaults("chicago")
    assert chicago["cost_membership_fee"] == "143.90"
    assert chicago["cost_tax_rate"] == "15"
    assert chicago["annual_classic_free_minutes"] == "60"
    assert chicago["cost_parking_share"] == "18.75"

    nyc = cost_settings_defaults("nyc")
    assert nyc["cost_membership_fee"] == "239.00"
    assert nyc["cost_tax_rate"] == "0"
    assert nyc["annual_classic_free_minutes"] == "45"
    assert nyc["cost_parking_share"] == "0.00"

    dc = cost_settings_defaults("dc")
    assert dc["cost_membership_fee"] == "120.00"
    assert dc["cost_tax_rate"] == "6"
    assert dc["annual_classic_free_minutes"] == "45"
    assert dc["cost_parking_share"] == "0.00"

    # Non-city-dependent defaults stay shared.
    assert nyc["cost_membership_tier"] == "non_member"
    assert nyc["cost_bike_assumption"] == "historical"
    assert dc["cost_projection_basis"] == "all_time"


def test_load_cost_settings_uses_city_defaults_and_overrides(memory_db):
    nyc = load_cost_settings(memory_db, "nyc")
    assert nyc["membership_fee"] == pytest.approx(239.00)
    assert nyc["tax_rate"] == pytest.approx(0.0)
    assert nyc["annual_classic_free_minutes"] == pytest.approx(45.0)

    dc = load_cost_settings(memory_db, "dc")
    assert dc["membership_fee"] == pytest.approx(120.00)
    assert dc["tax_rate"] == pytest.approx(6.0)

    save_cost_settings(memory_db, {"cost_membership_fee": "199"}, "nyc")
    overridden = load_cost_settings(memory_db, "nyc")
    assert overridden["membership_fee"] == pytest.approx(199.0)
    # Saved values stay in this database; production keeps one database per
    # city, so another city's workspace never sees them.
    other = db.connect(":memory:")
    db.init_db(other)
    try:
        assert load_cost_settings(other, "dc")["membership_fee"] == pytest.approx(120.0)
    finally:
        other.close()


def test_nyc_single_ride_rates():
    # A $4.99 single ride includes 30 classic minutes; overage is $0.41/min.
    assert classic_ride_fee(NYC, "non_member", 30) == 0.0
    assert classic_ride_fee(NYC, "non_member", 31) == pytest.approx(0.41)
    assert classic_ride_fee(NYC, "non_member", 45) == pytest.approx(6.15)
    breakdown = classic_breakdown(NYC, "non_member", 45)
    assert breakdown["covered_minutes"] == 30.0
    assert breakdown["charged_minutes"] == 15.0

    # Ebikes add $0.41/min on top of the unlock, from the first minute.
    assert ebike_ride_fee(NYC, "non_member", 10) == pytest.approx(4.10)
    assert unlock_fee(NYC, "non_member") == pytest.approx(4.99)

    # Annual members: free unlock, 45 free classic minutes then $0.27/min
    # overage (plans/pricing.md), and $0.27/min ebikes capped at $3.65 for
    # rides of 45 minutes or less (system-wide cap effective 2027-01-19, per
    # plans/pricing.md). The rule caps only ≤45-min rides, so longer rides
    # pay the plain rate with no cap carryover.
    assert unlock_fee(NYC, "annual_member") == 0.0
    assert classic_ride_fee(NYC, "annual_member", 45) == 0.0
    assert classic_ride_fee(NYC, "annual_member", 46) == pytest.approx(0.27)
    assert classic_ride_fee(NYC, "annual_member", 60) == pytest.approx(4.05)
    assert ebike_ride_fee(NYC, "annual_member", 10) == pytest.approx(2.70)
    assert ebike_ride_fee(NYC, "annual_member", 13) == pytest.approx(3.51)
    assert ebike_ride_fee(NYC, "annual_member", 14) == pytest.approx(3.65)
    assert ebike_ride_fee(NYC, "annual_member", 30) == pytest.approx(3.65)
    assert ebike_ride_fee(NYC, "annual_member", 45) == pytest.approx(3.65)
    assert ebike_ride_fee(NYC, "annual_member", 46) == pytest.approx(12.42)
    assert ebike_ride_fee(NYC, "annual_member", 60) == pytest.approx(16.20)

    # The ceiling breakdown charges only the cap-equivalent minutes; the
    # remainder is covered by the cap.
    capped = ebike_breakdown(NYC, "annual_member", 20)
    assert capped["fee"] == pytest.approx(3.65)
    assert capped["charged_minutes"] == pytest.approx(3.65 / 0.27)
    assert capped["covered_minutes"] == pytest.approx(20 - 3.65 / 0.27)
    uncapped = ebike_breakdown(NYC, "annual_member", 50)
    assert uncapped["fee"] == pytest.approx(13.50)
    assert uncapped["charged_minutes"] == 50.0
    assert uncapped["covered_minutes"] == 0.0

    # No parking fees and no published per-ride tax.
    assert parking_fee(NYC, "non_member") == 0.0
    assert parking_fee(NYC, "annual_member") == 0.0
    assert NYC.default_tax_rate_percent == 0.0
    assert tax_amount(NYC, "ebike", 10.0, 0.0) == 0.0

    # A 40-minute classic single ride: $4.99 + 10 x $0.41 = $9.09.
    single = expected_ride_cost(NYC, "non_member", 1.0, 0.0, 40.0, 40.0, 0.0)
    assert single["classic_ride_fee"] == pytest.approx(4.10)
    assert single["unlock_fee"] == pytest.approx(4.99)
    assert single["tax"] == 0.0
    assert single["total"] == pytest.approx(9.09)


def test_dc_single_ride_rates():
    # Verified against captured receipts: $1 unlock + $0.15/min classic and
    # $1 unlock + $0.35/min ebike, both charged from the first minute.
    assert classic_ride_fee(DC, "non_member", 15) == pytest.approx(2.25)
    assert classic_ride_fee(DC, "non_member", 60) == pytest.approx(9.00)
    assert ebike_ride_fee(DC, "non_member", 15) == pytest.approx(5.25)
    assert unlock_fee(DC, "non_member") == pytest.approx(1.00)

    classic_receipt = expected_ride_cost(DC, "non_member", 1.0, 0.0, 15.0, 15.0, 0.0, tax_rate_percent=0.0)
    assert classic_receipt["total"] == pytest.approx(3.25)
    ebike_receipt = expected_ride_cost(DC, "non_member", 0.0, 1.0, 15.0, 15.0, 0.0, tax_rate_percent=0.0)
    assert ebike_receipt["total"] == pytest.approx(6.25)

    # Lock-to-rack ebike parking (plans/pricing.md): $3 non-member / $2 member,
    # applied only through the configurable parking-use share.
    assert parking_fee(DC, "non_member") == pytest.approx(3.0)
    assert parking_fee(DC, "annual_member") == pytest.approx(2.0)
    assert parking_fee(DC, "annual_member", waived=True) == 0.0
    parked = expected_ride_cost(DC, "non_member", 0.0, 1.0, 15.0, 15.0, 100.0, tax_rate_percent=0.0)
    assert parked["parking_fee"] == pytest.approx(3.0)
    assert parked["total"] == pytest.approx(5.25 + 1.0 + 3.0)


def test_dc_member_rates_and_sales_tax_scope():
    # Annual members: free unlock, 45 free classic minutes then $0.05/min,
    # $0.15/min ebikes from the first minute, no cap.
    assert unlock_fee(DC, "annual_member") == 0.0
    assert classic_ride_fee(DC, "annual_member", 45) == 0.0
    assert classic_ride_fee(DC, "annual_member", 46) == pytest.approx(0.05)
    assert classic_ride_fee(DC, "annual_member", 60) == pytest.approx(0.75)
    assert ebike_ride_fee(DC, "annual_member", 15) == pytest.approx(2.25)
    assert ebike_ride_fee(DC, "annual_member", 60) == pytest.approx(9.00)

    # Sales tax applies to every modeled ride, not just e-bikes.
    assert tax_amount(DC, "classic", 10.0, 6.0) == pytest.approx(0.60)
    assert tax_amount(DC, "ebike", 10.0, 6.0) == pytest.approx(0.60)
    assert tax_amount(DC, "unknown", 10.0, 6.0) == 0.0

    # A 60-minute classic member ride: $0.75 fee + 6% sales tax = $0.795.
    member_ride = expected_ride_cost(DC, "annual_member", 1.0, 0.0, 60.0, 60.0, 0.0)
    assert member_ride["tax"] == pytest.approx(0.045)
    assert member_ride["total"] == pytest.approx(0.795)


def test_build_pricing_summary_covers_each_city(memory_db):
    chicago = build_pricing_summary(CHICAGO, load_cost_settings(memory_db, "chicago"))
    chicago_text = str(chicago)
    assert "Non-member single ride" in chicago_text
    assert "$1.00" in chicago_text
    assert "$0.20/min" in chicago_text
    assert "$0.44/min" in chicago_text
    assert "$143.90/year" in chicago_text
    assert "$6.00 cap" in chicago_text
    assert "Chicago transaction tax" in chicago_text

    nyc = build_pricing_summary(NYC, load_cost_settings(memory_db, "nyc"))
    nyc_text = str(nyc)
    assert "$4.99" in nyc_text
    assert "first 30 minutes" in nyc_text
    assert "$0.41/min" in nyc_text
    assert "$0.27/min" in nyc_text
    assert "$3.65" in nyc_text
    assert "45 minutes or less" in nyc_text
    assert "$239.00/year" in nyc_text
    assert "Not charged" in nyc_text
    assert "Manhattan" in nyc_text
    assert "$5.40" in nyc_text

    dc = build_pricing_summary(DC, load_cost_settings(memory_db, "dc"))
    dc_text = str(dc)
    assert "$0.15/min" in dc_text
    assert "$0.35/min" in dc_text
    assert "$0.05/min" in dc_text
    assert "$120.00/year" in dc_text
    assert "$3.00" in dc_text
    assert "$2.00" in dc_text
    assert "Sales tax" in dc_text
    assert "public bike rack" in dc_text


def test_cost_settings_validation_and_persistence(memory_db):
    saved = save_cost_settings(
        memory_db,
        {
            "cost_membership_tier": "annual_member",
            "cost_membership_fee": "99",
            "cost_include_membership_fee": "1",
            "cost_bike_assumption": "custom",
            "cost_custom_ebike_percent": "50",
            "cost_duration_mode": "fixed_minutes",
            "cost_fixed_minutes": "15",
            "cost_parking_share": "18.75",
            "cost_parking_source": "observed",
            "cost_parking_waiver": "0",
            "cost_tax_rate": "15",
            "cost_projection_basis": "after_pivot",
            "cost_projection_multiplier": "2",
            "annual_classic_free_minutes": "60",
        },
    )
    assert saved["cost_membership_tier"] == "annual_member"
    assert db.get_setting(memory_db, "cost_membership_fee", None) == "99.00"
    assert db.get_setting(memory_db, "cost_projection_basis", None) == "after_pivot"
    assert db.get_setting(memory_db, "cost_custom_ebike_percent", None) == "50.00"
    assert db.get_setting(memory_db, "cost_parking_source", None) == "observed"

    settings = load_cost_settings(memory_db)
    assert settings["tier"] == "annual_member"
    assert settings["membership_fee"] == pytest.approx(99.0)
    assert settings["parking_source"] == "observed"
    assert settings["custom_ebike_percent"] == pytest.approx(50.0)
    assert settings["fixed_minutes"] == pytest.approx(15.0)
    assert settings["projection_multiplier"] == pytest.approx(2.0)

    with pytest.raises(ValueError, match="Tax rate must be at most 100"):
        save_cost_settings(memory_db, {"cost_tax_rate": "150"})
    with pytest.raises(ValueError, match="Choose either"):
        save_cost_settings(memory_db, {"cost_membership_tier": "day_pass"})
    with pytest.raises(ValueError, match="Membership fee must be numeric"):
        save_cost_settings(memory_db, {"cost_membership_fee": "abc"})
    with pytest.raises(ValueError, match="Parking share must be at most 100"):
        save_cost_settings(memory_db, {"cost_parking_share": "101"})
    with pytest.raises(ValueError, match="Unknown parking share source"):
        save_cost_settings(memory_db, {"cost_parking_source": "automatic"})


def test_observed_parking_share_from_price_items(memory_db):
    import_id = memory_db.execute(
        "INSERT INTO imports (filename, html_hash) VALUES ('observed.html', 'observed-hash')"
    ).lastrowid
    parking_items = [
        {"label": "Parking fee (out of station)", "amount_raw": "$2.00", "amount": 2.0},
        {"label": "Total", "amount_raw": "$2.00", "amount": 2.0},
    ]
    no_parking_items = [
        {"label": "Free unlock", "amount_raw": "$0.00", "amount": 0.0},
        {"label": "Total", "amount_raw": "$0.00", "amount": 0.0},
    ]
    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, bike_type, price_items, has_parking_fee,
            details_status, dedup_key
        ) VALUES
        (?, 'March 3, 2024', 'A', 'Started at 8:00 AM', 'B',
         'cosmo', ?, 1, 'complete', 'observed-parking'),
        (?, 'March 2, 2024', 'A', 'Started at 8:00 AM', 'B',
         'electric_v2', ?, 0, 'complete', 'observed-no-parking')
        """,
        (
            import_id,
            json.dumps(parking_items),
            import_id,
            json.dumps(no_parking_items),
        ),
    )
    memory_db.commit()
    assert observed_parking_share(memory_db) == pytest.approx(50.0)


def test_observed_parking_skips_rides_missing_endpoints(memory_db):
    setup_routes(memory_db)
    import_id = memory_db.execute("SELECT id FROM imports LIMIT 1").fetchone()["id"]
    parking_items = [
        {"label": "Parking fee (out of station)", "amount_raw": "$2.00", "amount": 2.0},
        {"label": "Total", "amount_raw": "$2.00", "amount": 2.0},
    ]
    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, bike_type, price_items, has_parking_fee,
            details_status, cleaned, dedup_key
        ) VALUES (
            ?, 'March 3, 2024', 'A', 'Started at 8:00 AM',
            NULL, 'cosmo', ?, 0, 'complete', 1, 'observed-missing-end'
        )
        """,
        (import_id, json.dumps(parking_items)),
    )
    memory_db.commit()

    assert observed_parking_share(memory_db) == pytest.approx(0.0)
    context = cost_context(memory_db)
    assert context["observed_parking_share"] == pytest.approx(0.0)


def test_observed_parking_share_filters_active_pairs_and_basis(memory_db):
    set_test_pivot(memory_db)
    import_id = memory_db.execute(
        "INSERT INTO imports (filename, html_hash) VALUES ('basis.html', 'basis-hash')"
    ).lastrowid
    parking_items = [
        {"label": "Parking fee (out of station)", "amount_raw": "$2.00", "amount": 2.0},
        {"label": "Total", "amount_raw": "$2.00", "amount": 2.0},
    ]
    no_parking_items = [
        {"label": "Free unlock", "amount_raw": "$0.00", "amount": 0.0},
        {"label": "Total", "amount_raw": "$0.00", "amount": 0.0},
    ]
    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, bike_type, price_items, has_parking_fee,
            details_status, dedup_key
        ) VALUES
        (?, 'March 3, 2024', 'A', 'Started at 8:00 AM', 'B',
         'cosmo', ?, 1, 'complete', 'basis-a-b-after-parking'),
        (?, 'March 2, 2024', 'A', 'Started at 8:00 AM', 'B',
         'electric_v2', ?, 0, 'complete', 'basis-a-b-after-no-parking'),
        (?, 'June 15, 2023', 'A', 'Started at 8:00 AM', 'B',
         'cosmo', ?, 1, 'complete', 'basis-a-b-before-parking'),
        (?, 'March 3, 2024', 'C', 'Started at 8:00 AM', 'D',
         'cosmo', ?, 1, 'complete', 'basis-c-d-after-parking')
        """,
        (
            import_id,
            json.dumps(parking_items),
            import_id,
            json.dumps(no_parking_items),
            import_id,
            json.dumps(parking_items),
            import_id,
            json.dumps(parking_items),
        ),
    )
    memory_db.commit()

    active_pairs = {("station:A", "station:B")}
    assert observed_parking_share(memory_db, active_pairs, "all_time") == pytest.approx(
        66.67
    )
    assert observed_parking_share(memory_db, active_pairs, "after_pivot") == pytest.approx(
        50.0
    )
    assert observed_parking_share(memory_db) == pytest.approx(75.0)


def test_cost_context_enriches_routes_and_totals(memory_db):
    setup_routes(memory_db)
    context = cost_context(memory_db)

    assert len(context["future_routes"]) == 2
    assert context["settings"]["parking_share"] == pytest.approx(18.75)
    assert context["archive_days"] == 2

    home_work = route_by_names(context["future_routes"], "home", "work")
    assert home_work["projected_rides_per_year"] == pytest.approx(365.0)
    assert home_work["classic_pct"] == pytest.approx(50.0)
    assert home_work["ebike_pct"] == pytest.approx(50.0)
    assert home_work["unknown_pct"] == 0.0
    assert home_work["average_duration"] == pytest.approx(13.5)
    assert home_work["modeled_per_ride_cost"] > 0
    assert home_work["annual_cost"] > 0

    home_home = route_by_names(context["future_routes"], "home", "home")
    assert home_home["projected_rides_per_year"] == pytest.approx(182.5)
    assert home_home["classic_pct"] == pytest.approx(100.0)
    assert home_home["ebike_pct"] == 0.0

    totals = context["totals"]
    assert totals["active_routes"] == 2
    assert totals["upfront_fee"] == 0.0
    assert totals["annual_total"] == pytest.approx(
        totals["upfront_fee"] + totals["ride_fees"] + totals["parking"] + totals["tax"]
    )
    assert totals["parking"] > 0
    assert totals["tax"] > 0


def test_cost_context_uses_nyc_pricing(memory_db):
    ingest_html(
        "nyc_complete.html", load_fixture("nyc_complete.html"), conn=memory_db, city="nyc"
    )
    context = cost_context(memory_db, "nyc")

    assert context["pricing"] is NYC
    assert context["settings"]["membership_fee"] == pytest.approx(239.0)
    assert context["settings"]["tax_rate"] == pytest.approx(0.0)
    assert context["settings"]["annual_classic_free_minutes"] == pytest.approx(45.0)

    route = context["future_routes"][0]
    # A 5-minute classic ride falls inside the 30 minutes included with a
    # $4.99 single ride, so only the unlock is modeled.
    assert route["classic_pct"] == pytest.approx(100.0)
    assert route["ebike_pct"] == 0.0
    assert route["modeled_per_ride_cost"] == pytest.approx(4.99)


def test_cost_context_uses_dc_pricing(memory_db):
    ingest_html(
        "dc_complete.html", load_fixture("dc_complete.html"), conn=memory_db, city="dc"
    )
    context = cost_context(memory_db, "dc")

    assert context["pricing"] is DC
    assert context["settings"]["membership_fee"] == pytest.approx(120.0)
    assert context["settings"]["tax_rate"] == pytest.approx(6.0)

    route = context["future_routes"][0]
    # $1 unlock + 5 x $0.15 classic fee + 6% sales tax on the modeled charge.
    assert route["modeled_per_ride_cost"] == pytest.approx(1.855)


def test_projection_modes_all_time_vs_after_pivot(memory_db):
    setup_routes(memory_db)
    all_time = cost_context(memory_db)
    home_work = route_by_names(all_time["future_routes"], "home", "work")
    assert home_work["projected_rides_per_year"] == pytest.approx(365.0)
    assert home_work["projection_note"] is None

    save_cost_settings(
        memory_db,
        {
            "cost_projection_basis": "after_pivot",
            "cost_projection_multiplier": "1",
        },
    )
    after_pivot = cost_context(memory_db)
    home_work_after = route_by_names(after_pivot["future_routes"], "home", "work")
    assert home_work_after["projected_rides_per_year"] == pytest.approx(11.77)
    assert home_work_after["projection_note"] is None

    save_cost_settings(
        memory_db,
        {
            "cost_projection_basis": "after_pivot",
            "cost_projection_multiplier": "2",
        },
    )
    doubled = cost_context(memory_db)
    home_work_doubled = route_by_names(doubled["future_routes"], "home", "work")
    assert home_work_doubled["projected_rides_per_year"] == pytest.approx(23.54)


def test_after_pivot_routes_with_no_recent_rides_stay_visible(memory_db):
    setup_routes(memory_db)
    create_alias(memory_db, "alpha")
    create_alias(memory_db, "beta")
    alpha_id = memory_db.execute(
        "SELECT id FROM station_aliases WHERE name = 'alpha'"
    ).fetchone()[0]
    beta_id = memory_db.execute(
        "SELECT id FROM station_aliases WHERE name = 'beta'"
    ).fetchone()[0]
    assign_station(memory_db, alpha_id, "Alpha Station")
    assign_station(memory_db, beta_id, "Beta Station")

    import_id = memory_db.execute(
        "INSERT INTO imports (filename, html_hash) VALUES ('old.html', 'old-hash')"
    ).lastrowid
    when = datetime(2023, 6, 10, 8, 0)
    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, duration_minutes, bike_type,
            details_status, dedup_key
        ) VALUES (?, ?, ?, ?, ?, 10.0, 'classic_v2', 'complete', 'old-route-ride')
        """,
        (
            import_id,
            when.strftime("%B %d, %Y"),
            "Alpha Station",
            "Started at 8:00 AM",
            "Beta Station",
        ),
    )
    memory_db.commit()
    rebuild_routes(memory_db)

    save_cost_settings(memory_db, {"cost_projection_basis": "after_pivot"})
    context = cost_context(memory_db)
    old_route = route_by_names(context["future_routes"], "alpha", "beta")
    assert old_route["projected_rides_per_year"] == 0.0
    assert "No rides on/after January 1, 2024" in old_route["projection_note"]
    assert old_route["annual_cost"] == 0.0


def test_bike_mix_and_duration_follow_projection_basis(memory_db):
    setup_routes(memory_db)
    import_id = memory_db.execute("SELECT id FROM imports LIMIT 1").fetchone()[0]
    memory_db.execute(
        """
        INSERT INTO rides (
            import_id, date_raw, start_station_raw, start_time_raw,
            end_station_raw, duration_minutes, bike_type,
            details_status, dedup_key
        ) VALUES (?, 'June 15, 2023', 'Halsted St & 63rd St',
                  'Started at 8:00 AM', 'Halsted St & 69th St',
                  10.0, 'classic_v2', 'complete', 'pre-pivot-home-work')
        """,
        (import_id,),
    )
    memory_db.commit()
    rebuild_routes(memory_db)

    all_time = cost_context(memory_db)
    home_work = route_by_names(all_time["future_routes"], "home", "work")
    assert home_work["classic_pct"] == pytest.approx(66.7)
    assert home_work["ebike_pct"] == pytest.approx(33.3)
    assert home_work["average_duration"] == pytest.approx(12.33, abs=0.01)

    save_cost_settings(memory_db, {"cost_projection_basis": "after_pivot"})
    after_pivot = cost_context(memory_db)
    home_work_after = route_by_names(after_pivot["future_routes"], "home", "work")
    assert home_work_after["classic_pct"] == pytest.approx(50.0)
    assert home_work_after["ebike_pct"] == pytest.approx(50.0)
    assert home_work_after["average_duration"] == pytest.approx(13.5)


def test_cost_routes_ranked_by_modeled_annual_cost(memory_db):
    setup_routes(memory_db)
    context = cost_context(memory_db)
    costs = [route["annual_cost"] for route in context["future_routes"]]
    assert costs == sorted(costs, reverse=True)
    assert context["future_routes"][0]["endpoint_a_name"] == "home"
    assert context["future_routes"][0]["endpoint_b_name"] == "work"


def test_parking_source_toggle_uses_observed_rate(memory_db):
    setup_routes(memory_db)
    save_cost_settings(
        memory_db,
        {
            "cost_parking_source": "observed",
            "cost_projection_basis": "all_time",
        },
    )
    observed_context = cost_context(memory_db)
    assert observed_context["observed_parking_share"] == pytest.approx(0.0)
    assert observed_context["effective_parking_share"] == pytest.approx(0.0)
    assert observed_context["totals"]["parking"] == pytest.approx(0.0)
    assert observed_context["settings"]["parking_share"] == pytest.approx(18.75)

    save_cost_settings(memory_db, {"cost_parking_source": "manual"})
    manual_context = cost_context(memory_db)
    assert manual_context["effective_parking_share"] == pytest.approx(18.75)
    assert manual_context["totals"]["parking"] > 0


def test_observed_parking_falls_back_to_manual_when_price_items_missing(memory_db):
    setup_routes(memory_db)
    memory_db.execute("UPDATE rides SET price_items = NULL")
    memory_db.commit()
    save_cost_settings(
        memory_db,
        {
            "cost_parking_source": "observed",
            "cost_projection_basis": "all_time",
        },
    )
    context = cost_context(memory_db)
    assert context["observed_parking_share"] is None
    assert context["effective_parking_share"] == pytest.approx(18.75)
    assert "falls back" in context["parking_source_note"]


def test_cost_view_excludes_struck_routes(memory_db):
    setup_routes(memory_db)
    home_work = next(route for route in get_routes(memory_db) if route["ride_count"] == 2)
    set_strike(memory_db, home_work["id"], "prefer walking")
    context = cost_context(memory_db)

    future_ids = {route["id"] for route in context["future_routes"]}
    assert home_work["id"] not in future_ids
    assert all(route["struck"] == 0 for route in context["future_routes"])
    assert context["totals"]["active_routes"] == 1


def test_bike_assumption_and_duration_modes_change_modeled_cost(memory_db):
    setup_routes(memory_db)

    save_cost_settings(
        memory_db,
        {
            "cost_bike_assumption": "all_classic",
            "cost_duration_mode": "fixed_minutes",
            "cost_fixed_minutes": "10",
        },
    )
    classic_context = cost_context(memory_db)
    home_work = route_by_names(classic_context["future_routes"], "home", "work")
    assert home_work["classic_share"] == 1.0
    assert home_work["ebike_share"] == 0.0
    assert home_work["annual_parking"] == 0.0
    assert home_work["annual_tax"] == 0.0
    assert home_work["modeled_per_ride_cost"] == pytest.approx(3.00)

    save_cost_settings(
        memory_db,
        {
            "cost_bike_assumption": "custom",
            "cost_custom_ebike_percent": "50",
            "cost_duration_mode": "per_vehicle_average",
            "cost_membership_tier": "annual_member",
        },
    )
    per_vehicle_context = cost_context(memory_db)
    home_work_vehicle = route_by_names(per_vehicle_context["future_routes"], "home", "work")
    assert home_work_vehicle["classic_share"] == pytest.approx(0.5)
    assert home_work_vehicle["ebike_share"] == pytest.approx(0.5)
    assert home_work_vehicle["classic_average_duration"] == pytest.approx(5.0)
    assert home_work_vehicle["ebike_average_duration"] == pytest.approx(22.0)
    assert home_work_vehicle["modeled_per_ride_cost"] == pytest.approx(2.745625)


def test_annual_member_upfront_fee_toggle(memory_db):
    setup_routes(memory_db)

    save_cost_settings(
        memory_db,
        {
            "cost_membership_tier": "annual_member",
            "cost_membership_fee": "143.90",
            "cost_include_membership_fee": "1",
        },
    )
    included = cost_context(memory_db)
    assert included["totals"]["upfront_fee"] == pytest.approx(143.90)

    save_cost_settings(
        memory_db,
        {
            "cost_membership_tier": "annual_member",
            "cost_membership_fee": "143.90",
            "cost_include_membership_fee": "0",
        },
    )
    excluded = cost_context(memory_db)
    assert excluded["totals"]["upfront_fee"] == 0.0
