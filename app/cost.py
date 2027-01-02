"""Annual future-ride cost model applied to active (non-struck) routes.

Rate rules come from the active city's :class:`app.pricing.CityPricing`
profile; settings defaults that differ per city (membership fee, tax rate,
classic free window, parking share) are layered over the shared base below.
"""

from __future__ import annotations

import json
import math
import sqlite3

from app import db
from app import pricing
from app.pricing import get_pricing
from app.routes import (
    _alias_station_map,
    _endpoint_key_for_station,
    canonical_endpoint_pair,
    enrich_route_period_stats,
    get_active_routes,
    get_pivot_date,
    get_pivot_label,
    parse_ride_start_datetime,
    route_period_stats,
)

COST_SETTING_KEYS = (
    "cost_membership_tier",
    "cost_membership_fee",
    "cost_include_membership_fee",
    "cost_bike_assumption",
    "cost_custom_ebike_percent",
    "cost_duration_mode",
    "cost_fixed_minutes",
    "cost_parking_share",
    "cost_parking_source",
    "cost_parking_waiver",
    "cost_tax_rate",
    "cost_projection_basis",
    "cost_projection_multiplier",
    "annual_classic_free_minutes",
)

# Shared base defaults (Chicago values). City-specific overrides for the
# membership fee, tax rate, classic free window, and parking share come from
# the city's pricing profile via ``cost_settings_defaults``.
COST_SETTINGS_DEFAULTS = {
    "cost_membership_tier": "non_member",
    "cost_membership_fee": "143.90",
    "cost_include_membership_fee": "1",
    "cost_bike_assumption": "historical",
    "cost_custom_ebike_percent": "6.8",
    "cost_duration_mode": "historical_average",
    "cost_fixed_minutes": "20",
    "cost_parking_share": "18.75",
    "cost_parking_source": "manual",
    "cost_parking_waiver": "0",
    "cost_tax_rate": "15",
    "cost_projection_basis": "all_time",
    "cost_projection_multiplier": "1.0",
    "annual_classic_free_minutes": "60",
}

# Settings keys whose defaults follow the city's pricing profile.
CITY_DEFAULT_SETTING_KEYS = (
    "cost_membership_fee",
    "cost_parking_share",
    "cost_tax_rate",
    "annual_classic_free_minutes",
)


def cost_settings_defaults(city: str | None = None) -> dict[str, str]:
    """Settings defaults for ``city``: the shared base plus profile overrides."""
    profile = get_pricing(city)
    defaults = dict(COST_SETTINGS_DEFAULTS)
    defaults["cost_membership_fee"] = f"{profile.annual_membership_fee:.2f}"
    defaults["cost_parking_share"] = f"{profile.default_parking_share_percent:.2f}"
    defaults["cost_tax_rate"] = f"{profile.default_tax_rate_percent:g}"
    defaults["annual_classic_free_minutes"] = (
        f"{profile.member_default_free_minutes:g}"
    )
    return defaults

TIER_OPTIONS = [
    {"value": "non_member", "label": pricing.TIER_LABELS["non_member"]},
    {"value": "annual_member", "label": pricing.TIER_LABELS["annual_member"]},
]

BIKE_ASSUMPTION_OPTIONS = [
    {"value": "historical", "label": "Historical route bike mix"},
    {"value": "all_classic", "label": "All classic"},
    {"value": "all_ebike", "label": "All e-bike"},
    {"value": "custom", "label": "Custom e-bike percentage"},
]

DURATION_MODE_OPTIONS = [
    {"value": "historical_average", "label": "Historical average duration"},
    {"value": "fixed_minutes", "label": "Fixed minutes"},
    {"value": "per_vehicle_average", "label": "Per-vehicle historical average"},
]

PARKING_SOURCE_OPTIONS = [
    {"value": "manual", "label": "Manual parking share"},
    {"value": "observed", "label": "Observed active-route parking rate"},
]

def projection_basis_options(pivot_label: str) -> list[dict[str, str]]:
    """Projection basis choices; the post-pivot label follows the saved pivot."""
    return [
        {"value": "all_time", "label": "All non-struck rides (all-time)"},
        {"value": "after_pivot", "label": f"Rides on/after {pivot_label}"},
    ]


def _parse_number(
    values: dict[str, str | None],
    defaults: dict[str, str],
    key: str,
    label: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    raw = (values.get(key) or defaults[key]).strip()
    try:
        number = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be numeric.")
    if minimum is not None and number < minimum:
        raise ValueError(f"{label} must be at least {minimum:g}.")
    if maximum is not None and number > maximum:
        raise ValueError(f"{label} must be at most {maximum:g}.")
    return number


def validate_cost_settings(
    values: dict[str, str | None], city: str | None = None
) -> dict[str, str]:
    """Validate posted cost settings and return canonical persisted strings."""
    defaults = cost_settings_defaults(city)
    tier = values.get("cost_membership_tier") or defaults["cost_membership_tier"]
    if tier not in pricing.TIERS:
        raise ValueError("Choose either the non-member single ride or annual member tier.")

    bike_assumption = (
        values.get("cost_bike_assumption") or defaults["cost_bike_assumption"]
    )
    if bike_assumption not in {"historical", "all_classic", "all_ebike", "custom"}:
        raise ValueError("Unknown bike assumption.")

    duration_mode = (
        values.get("cost_duration_mode") or defaults["cost_duration_mode"]
    )
    if duration_mode not in {"historical_average", "fixed_minutes", "per_vehicle_average"}:
        raise ValueError("Unknown duration mode.")

    projection_basis = (
        values.get("cost_projection_basis") or defaults["cost_projection_basis"]
    )
    if projection_basis not in {"all_time", "after_pivot"}:
        raise ValueError("Unknown projection basis.")

    parking_source = (
        values.get("cost_parking_source") or defaults["cost_parking_source"]
    )
    if parking_source not in {"manual", "observed"}:
        raise ValueError("Unknown parking share source.")

    membership_fee = _parse_number(
        values, defaults, "cost_membership_fee", "Membership fee", minimum=0
    )
    custom_percent = _parse_number(
        values,
        defaults,
        "cost_custom_ebike_percent",
        "Custom e-bike percentage",
        minimum=0,
        maximum=100,
    )
    fixed_minutes = _parse_number(
        values, defaults, "cost_fixed_minutes", "Fixed duration minutes", minimum=0
    )
    parking_share = _parse_number(
        values,
        defaults,
        "cost_parking_share",
        "Parking share",
        minimum=0,
        maximum=100,
    )
    tax_rate = _parse_number(
        values, defaults, "cost_tax_rate", "Tax rate", minimum=0, maximum=100
    )
    multiplier = _parse_number(
        values, defaults, "cost_projection_multiplier", "Projection multiplier", minimum=0
    )
    classic_free_minutes = _parse_number(
        values,
        defaults,
        "annual_classic_free_minutes",
        "Annual classic free minutes",
        minimum=0,
    )

    include_fee = (values.get("cost_include_membership_fee") or "0").strip()
    if include_fee not in {"0", "1"}:
        raise ValueError("Include membership fee must be yes or no.")
    parking_waiver = (values.get("cost_parking_waiver") or "0").strip()
    if parking_waiver not in {"0", "1"}:
        raise ValueError("Parking waiver must be yes or no.")

    return {
        "cost_membership_tier": tier,
        "cost_membership_fee": f"{membership_fee:.2f}",
        "cost_include_membership_fee": include_fee,
        "cost_bike_assumption": bike_assumption,
        "cost_custom_ebike_percent": f"{custom_percent:.2f}",
        "cost_duration_mode": duration_mode,
        "cost_fixed_minutes": f"{fixed_minutes:.2f}",
        "cost_parking_share": f"{parking_share:.2f}",
        "cost_parking_source": parking_source,
        "cost_parking_waiver": parking_waiver,
        "cost_tax_rate": f"{tax_rate:.2f}",
        "cost_projection_basis": projection_basis,
        "cost_projection_multiplier": f"{multiplier:.2f}",
        "annual_classic_free_minutes": f"{classic_free_minutes:.2f}",
    }


def save_cost_settings(
    conn: sqlite3.Connection, values: dict[str, str | None], city: str | None = None
) -> dict[str, str]:
    """Validate and persist cost settings; raises ValueError on invalid input."""
    validated = validate_cost_settings(values, city)
    for key, value in validated.items():
        db.set_setting(conn, key, value)
    return validated


def load_cost_settings(
    conn: sqlite3.Connection, city: str | None = None
) -> dict[str, object]:
    """Read persisted settings with city defaults and typed values for rendering."""
    defaults = cost_settings_defaults(city)
    raw = {
        key: db.get_setting(conn, key, default) or default
        for key, default in defaults.items()
    }
    try:
        validated = validate_cost_settings(raw, city)
    except ValueError:
        validated = dict(defaults)

    return {
        "tier": validated["cost_membership_tier"],
        "tier_label": pricing.TIER_LABELS[validated["cost_membership_tier"]],
        "membership_fee": float(validated["cost_membership_fee"]),
        "include_membership_fee": validated["cost_include_membership_fee"] == "1",
        "bike_assumption": validated["cost_bike_assumption"],
        "custom_ebike_percent": float(validated["cost_custom_ebike_percent"]),
        "duration_mode": validated["cost_duration_mode"],
        "fixed_minutes": float(validated["cost_fixed_minutes"]),
        "parking_share": float(validated["cost_parking_share"]),
        "parking_source": validated["cost_parking_source"],
        "parking_waiver": validated["cost_parking_waiver"] == "1",
        "tax_rate": float(validated["cost_tax_rate"]),
        "projection_basis": validated["cost_projection_basis"],
        "projection_multiplier": float(validated["cost_projection_multiplier"]),
        "annual_classic_free_minutes": float(validated["annual_classic_free_minutes"]),
    }


def _route_ride_stats(
    conn: sqlite3.Connection,
    active_pairs: set[tuple[str, str]],
    basis: str,
) -> dict[tuple[str, str], dict[str, float]]:
    """Per-route vehicle counts and duration sums for active routes and basis.

    ``basis`` is ``all_time`` or ``after_pivot``. Post-pivot stats include only
    rides whose start timestamp parses and falls on/after the configured pivot.
    Struck routes are excluded because only active route pairs are aggregated.
    """
    pivot = get_pivot_date(conn)
    alias_map = _alias_station_map(conn)
    rows = conn.execute(
        """
        SELECT start_station_raw, end_station_raw, bike_type, duration_minutes,
               date_raw, start_time_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    stats: dict[tuple[str, str], dict[str, float]] = {}
    for row in rows:
        pair = canonical_endpoint_pair(
            _endpoint_key_for_station(row["start_station_raw"], alias_map),
            _endpoint_key_for_station(row["end_station_raw"], alias_map),
        )
        if pair not in active_pairs:
            continue
        if basis == "after_pivot":
            seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
            if seen_at is None or seen_at < pivot:
                continue
        entry = stats.setdefault(
            pair,
            {
                "classic_count": 0.0,
                "ebike_count": 0.0,
                "unknown_count": 0.0,
                "duration_sum": 0.0,
                "duration_count": 0.0,
                "classic_duration_sum": 0.0,
                "classic_duration_count": 0.0,
                "ebike_duration_sum": 0.0,
                "ebike_duration_count": 0.0,
            },
        )
        vehicle = pricing.vehicle_class(row["bike_type"])
        entry[f"{vehicle}_count"] += 1
        duration = row["duration_minutes"]
        if duration is not None:
            entry["duration_sum"] += duration
            entry["duration_count"] += 1
            entry[f"{vehicle}_duration_sum"] += duration
            entry[f"{vehicle}_duration_count"] += 1
    return stats


def _bike_mix(stats: dict[str, float]) -> dict[str, float]:
    total = stats["classic_count"] + stats["ebike_count"] + stats["unknown_count"]
    if total <= 0:
        return {"classic_pct": 0.0, "ebike_pct": 0.0, "unknown_pct": 0.0}
    return {
        "classic_pct": round(stats["classic_count"] / total * 100, 1),
        "ebike_pct": round(stats["ebike_count"] / total * 100, 1),
        "unknown_pct": round(stats["unknown_count"] / total * 100, 1),
    }


def _archive_span_days(conn: sqlite3.Connection) -> int:
    """Days between the earliest and latest parseable ride start timestamps."""
    rows = conn.execute(
        """
        SELECT date_raw, start_time_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()
    timestamps = [
        seen_at
        for seen_at in (
            parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
            for row in rows
        )
        if seen_at is not None
    ]
    if not timestamps:
        return 0
    return max((max(timestamps) - min(timestamps)).days, 0)


def _projected_rides_per_year(
    route: dict[str, object],
    settings: dict[str, object],
    period_stats: dict[str, object],
    archive_days: int,
    pivot_label: str,
) -> tuple[float, str | None]:
    """Annualized projected rides/year for the selected projection basis."""
    multiplier = settings["projection_multiplier"]
    if settings["projection_basis"] == "all_time":
        if archive_days <= 0:
            return 0.0, "No parsed ride timestamps define an archive span; projected rides/year is 0."
        rate = route["ride_count"] / archive_days * 365
        return round(rate * multiplier, 2), None

    rate = route["after_rate_per_year"]
    projected = round(rate * multiplier, 2)
    note = None
    if route["rides_after_pivot"] == 0:
        note = f"No rides on/after {pivot_label}; projected rides/year is 0."
    elif period_stats["after_days"] <= 0:
        note = "No post-pivot archive span; projected rides/year is 0."
    return projected, note


def _assumption_shares(
    stats: dict[str, float], settings: dict[str, object]
) -> tuple[float, float, str]:
    """Vehicle shares used for modeled cost and a short basis label."""
    assumption = settings["bike_assumption"]
    if assumption == "all_classic":
        return 1.0, 0.0, "all classic"
    if assumption == "all_ebike":
        return 0.0, 1.0, "all e-bike"
    if assumption == "custom":
        ebike = settings["custom_ebike_percent"] / 100.0
        return 1.0 - ebike, ebike, f"custom {settings['custom_ebike_percent']:g}% e-bike"

    total = stats["classic_count"] + stats["ebike_count"] + stats["unknown_count"]
    if total <= 0:
        return 0.0, 0.0, "historical (no vehicle data)"
    return (
        stats["classic_count"] / total,
        stats["ebike_count"] / total,
        "historical",
    )


def _modeled_route(
    route: dict[str, object],
    stats: dict[str, float],
    settings: dict[str, object],
    period_stats: dict[str, object],
    archive_days: int,
    pivot_label: str,
    profile: pricing.CityPricing,
) -> dict[str, object]:
    projected, projection_note = _projected_rides_per_year(
        route, settings, period_stats, archive_days, pivot_label
    )

    classic_share, ebike_share, assumed_label = _assumption_shares(stats, settings)
    unknown_share = max(1.0 - classic_share - ebike_share, 0.0)

    average_duration = (
        stats["duration_sum"] / stats["duration_count"]
        if stats["duration_count"]
        else None
    )
    classic_average_duration = (
        stats["classic_duration_sum"] / stats["classic_duration_count"]
        if stats["classic_duration_count"]
        else None
    )
    ebike_average_duration = (
        stats["ebike_duration_sum"] / stats["ebike_duration_count"]
        if stats["ebike_duration_count"]
        else None
    )

    if settings["duration_mode"] == "fixed_minutes":
        classic_minutes = ebike_minutes = settings["fixed_minutes"]
    elif settings["duration_mode"] == "per_vehicle_average":
        fallback = average_duration or 0.0
        classic_minutes = classic_average_duration if classic_average_duration is not None else fallback
        ebike_minutes = ebike_average_duration if ebike_average_duration is not None else fallback
    else:
        classic_minutes = ebike_minutes = average_duration or 0.0

    cost = pricing.expected_ride_cost(
        profile,
        tier=settings["tier"],
        classic_share=classic_share,
        ebike_share=ebike_share,
        classic_minutes=classic_minutes,
        ebike_minutes=ebike_minutes,
        parking_share_percent=settings["parking_share"],
        parking_waiver=settings["parking_waiver"],
        tax_rate_percent=settings["tax_rate"],
        annual_classic_free_minutes=settings["annual_classic_free_minutes"],
    )

    annual_ride_fees = projected * (cost["ride_fee"] + cost["unlock_fee"])
    annual_parking = projected * cost["parking_fee"]
    annual_tax = projected * cost["tax"]
    annual_cost = annual_ride_fees + annual_parking + annual_tax

    mix = _bike_mix(stats)
    item = dict(route)
    item.update(
        {
            "projected_rides_per_year": projected,
            "projection_note": projection_note,
            "bike_mix": mix,
            "classic_pct": mix["classic_pct"],
            "ebike_pct": mix["ebike_pct"],
            "unknown_pct": mix["unknown_pct"],
            "classic_share": classic_share,
            "ebike_share": ebike_share,
            "unknown_share": unknown_share,
            "assumed_mix_label": assumed_label,
            "duration_mode": settings["duration_mode"],
            "average_duration": average_duration,
            "classic_average_duration": classic_average_duration,
            "ebike_average_duration": ebike_average_duration,
            "modeled_per_ride_cost": cost["total"],
            "annual_ride_fees": annual_ride_fees,
            "annual_parking": annual_parking,
            "annual_tax": annual_tax,
            "annual_cost": annual_cost,
        }
    )
    return item


def observed_parking_share(
    conn: sqlite3.Connection,
    active_pairs: set[tuple[str, str]] | None = None,
    basis: str = "all_time",
) -> float | None:
    """Derive the e-bike parking-use rate from captured price items.

    When ``active_pairs`` is provided, only rides on those canonical route pairs
    are counted. ``basis`` filters rides to post-pivot dates when set to
    ``after_pivot``. Returns ``None`` when no eligible price-item rows exist.
    """
    alias_map = _alias_station_map(conn) if active_pairs is not None else None
    pivot = get_pivot_date(conn)
    rows = conn.execute(
        """
        SELECT start_station_raw, end_station_raw, bike_type, price_items,
               has_parking_fee, date_raw, start_time_raw
        FROM rides
        WHERE bike_type IN ('cosmo', 'electric_v2')
          AND price_items IS NOT NULL
          AND start_station_raw IS NOT NULL
          AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    parking = 0
    eligible = 0
    for row in rows:
        if active_pairs is not None:
            pair = canonical_endpoint_pair(
                _endpoint_key_for_station(row["start_station_raw"], alias_map),
                _endpoint_key_for_station(row["end_station_raw"], alias_map),
            )
            if pair not in active_pairs:
                continue
        if basis == "after_pivot":
            seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
            if seen_at is None or seen_at < pivot:
                continue

        eligible += 1
        if row["has_parking_fee"]:
            parking += 1
            continue
        try:
            items = json.loads(row["price_items"])
        except (TypeError, ValueError):
            continue
        for item in items:
            label = str(item.get("label") or "").casefold()
            amount = item.get("amount")
            if label.startswith("parking fee") and isinstance(amount, (int, float)) and amount > 0:
                parking += 1
                break

    if eligible == 0:
        return None
    return round(parking / eligible * 100, 2)


def build_pricing_summary(
    profile: pricing.CityPricing, settings: dict[str, object]
) -> list[dict[str, object]]:
    """Rate-card sections describing how the active city prices rides.

    Rows use the profile's published rates plus the effective settings
    (membership fee, classic free window, tax rate, parking share), so the
    card always matches what the model below it applies.
    """
    unlock = profile.non_member_unlock_fee
    included = profile.non_member_classic_included_minutes
    classic_rows = [
        {
            "label": "Unlock fee",
            "value": (
                f"${unlock:.2f} — includes the first {included:g} minutes of "
                "classic ride time"
                if included > 0
                else f"${unlock:.2f}"
            ),
        },
        {
            "label": "Classic bike",
            "value": (
                f"${profile.classic_rate_per_minute:.2f}/min after the included "
                f"{included:g} minutes"
                if included > 0
                else f"${profile.classic_rate_per_minute:.2f}/min from the first minute"
            ),
        },
        {
            "label": "E-bike",
            "value": (
                f"${profile.ebike_non_member_rate_per_minute:.2f}/min"
                + (" on top of the unlock fee" if unlock > 0 else "")
                + ", charged from the first minute"
            ),
        },
        {
            "label": "E-bike parking",
            "value": (
                f"${profile.non_member_parking_fee:.2f} per out-of-station e-bike ride"
                if profile.non_member_parking_fee > 0
                else "Not charged"
            ),
        },
    ]

    free_minutes = float(settings["annual_classic_free_minutes"])
    if profile.ebike_cap_fee is not None and profile.ebike_cap_start_minute is not None:
        # Window cap (Chicago): a minute range covered by the flat cap fee.
        ebike_member_value = (
            f"${profile.ebike_member_rate_per_minute:.2f}/min; minutes "
            f"{profile.ebike_cap_start_minute}–{profile.ebike_cap_end_minute} "
            f"are covered by the ${profile.ebike_cap_fee:.2f} cap"
        )
    elif profile.ebike_cap_fee is not None:
        # Ceiling cap (Citi Bike): rides up to the end minute are capped.
        ebike_member_value = (
            f"${profile.ebike_member_rate_per_minute:.2f}/min, capped at "
            f"${profile.ebike_cap_fee:.2f} for rides of "
            f"{profile.ebike_cap_end_minute} minutes or less"
        )
    else:
        ebike_member_value = (
            f"${profile.ebike_member_rate_per_minute:.2f}/min from the first minute"
        )
    member_rows = [
        {
            "label": "Membership fee",
            "value": f"${float(settings['membership_fee']):.2f}/year (configurable)",
        },
        {"label": "Unlock fee", "value": "Free"},
        {
            "label": "Classic bike",
            "value": (
                f"Free up to {free_minutes:g} minutes, then "
                f"${profile.member_classic_rate_per_minute:.2f}/min"
            ),
        },
        {"label": "E-bike", "value": ebike_member_value},
        {
            "label": "E-bike parking",
            "value": (
                f"${profile.member_parking_fee:.2f} per out-of-station e-bike ride, "
                "waived to $0 with the parking-fee waiver"
                if profile.member_parking_fee > 0
                else "Not charged"
            ),
        },
    ]

    note_rows: list[dict[str, str]] = [
        {
            "label": profile.tax_label,
            "value": (
                f"Modeled at {float(settings['tax_rate']):g}% — {profile.tax_hint}"
            ),
        },
        {
            "label": "Parking modeling",
            "value": profile.parking_hint
            + (
                f" Modeled at {float(settings['parking_share']):.2f}% occurrence "
                f"on e-bike rides from the {settings['parking_source']} source."
                if profile.non_member_parking_fee > 0
                else ""
            ),
        },
    ]
    note_rows.extend({"label": "Note", "value": note} for note in profile.model_notes)
    note_rows.append(
        {
            "label": "Rates",
            "value": (
                f"Published rates verified {profile.rates_as_of}; sources and "
                "modeling notes live in pricing.md."
            ),
        }
    )

    return [
        {"heading": "Non-member single ride", "rows": classic_rows},
        {"heading": "Annual member", "rows": member_rows},
        {"heading": "Tax, parking, and modeling notes", "rows": note_rows},
    ]


def cost_context(
    conn: sqlite3.Connection, city: str | None = None
) -> dict[str, object]:
    """Enrich active routes with projection, bike mix, duration, and modeled cost.

    Totals are computed across every active route before pagination; struck routes
    are excluded via ``get_active_routes``. Bike mix, duration, and observed parking
    follow the selected projection basis and only include active route pairs.
    Routes are ranked by modeled annual cost descending before pagination. Rate
    rules and settings defaults follow ``city``'s pricing profile.
    """
    profile = get_pricing(city)
    settings = load_cost_settings(conn, city)
    pivot_label = get_pivot_label(conn)
    period_stats = route_period_stats(conn)
    archive_days = _archive_span_days(conn)
    routes = enrich_route_period_stats(get_active_routes(conn), period_stats)
    active_pairs = {
        (route["endpoint_a_key"], route["endpoint_b_key"]) for route in routes
    }
    basis = settings["projection_basis"]
    basis_label = (
        "all-time active routes"
        if basis == "all_time"
        else f"active routes on/after {pivot_label}"
    )
    ride_stats = _route_ride_stats(conn, active_pairs, basis)
    observed_parking = observed_parking_share(conn, active_pairs, basis)

    effective_settings = dict(settings)
    parking_source_note = None
    if settings["parking_source"] == "observed":
        if observed_parking is not None:
            effective_settings["parking_share"] = observed_parking
            parking_source_note = f"Modeled parking uses the observed rate for {basis_label}."
        else:
            parking_source_note = (
                f"No observed parking data for {basis_label}; modeling falls back "
                f"to the manual {settings['parking_share']:.2f}% share."
            )

    modeled_routes: list[dict[str, object]] = []
    for route in routes:
        pair = (route["endpoint_a_key"], route["endpoint_b_key"])
        stats = ride_stats.get(pair) or {
            "classic_count": 0.0,
            "ebike_count": 0.0,
            "unknown_count": 0.0,
            "duration_sum": 0.0,
            "duration_count": 0.0,
            "classic_duration_sum": 0.0,
            "classic_duration_count": 0.0,
            "ebike_duration_sum": 0.0,
            "ebike_duration_count": 0.0,
        }
        modeled_routes.append(
            _modeled_route(
                route,
                stats,
                effective_settings,
                period_stats,
                archive_days,
                pivot_label,
                profile,
            )
        )

    modeled_routes.sort(
        key=lambda route: (
            -route["annual_cost"],
            -route["projected_rides_per_year"],
            route["endpoint_a_name"].casefold(),
            route["endpoint_b_name"].casefold(),
        )
    )

    upfront_fee = (
        settings["membership_fee"]
        if settings["tier"] == "annual_member" and settings["include_membership_fee"]
        else 0.0
    )
    totals = {
        "upfront_fee": upfront_fee,
        "ride_fees": sum(route["annual_ride_fees"] for route in modeled_routes),
        "parking": sum(route["annual_parking"] for route in modeled_routes),
        "tax": sum(route["annual_tax"] for route in modeled_routes),
        "active_routes": len(modeled_routes),
    }
    totals["annual_total"] = (
        totals["upfront_fee"]
        + totals["ride_fees"]
        + totals["parking"]
        + totals["tax"]
    )

    return {
        "settings": settings,
        "pricing": profile,
        "pricing_summary": build_pricing_summary(profile, effective_settings),
        "tier_options": TIER_OPTIONS,
        "bike_assumption_options": BIKE_ASSUMPTION_OPTIONS,
        "duration_mode_options": DURATION_MODE_OPTIONS,
        "projection_basis_options": projection_basis_options(pivot_label),
        "parking_source_options": PARKING_SOURCE_OPTIONS,
        "future_routes": modeled_routes,
        "totals": totals,
        "archive_days": archive_days,
        "after_days": period_stats["after_days"],
        "observed_parking_share": observed_parking,
        "observed_parking_label": basis_label,
        "effective_parking_share": effective_settings["parking_share"],
        "parking_source_note": parking_source_note,
        "pivot_label": pivot_label,
    }
