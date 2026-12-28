"""Per-city bike-share pricing model derived from ``pricing.md``.

Each supported city has a :class:`CityPricing` profile with the published
rates for its operator (Divvy in Chicago, Citi Bike in New York City,
Capital Bikeshare in Washington DC). The model keeps the two supported tiers
only (non-member single ride and annual member); day passes, monthly
memberships, and reduced-fare programs are documented in ``pricing.md`` but
not modeled. Vehicle identity comes from the parsed bike image type; unknown
bike types are never silently treated as classic bikes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

TIERS = ("non_member", "annual_member")
TIER_LABELS = {
    "non_member": "Non-member single ride",
    "annual_member": "Annual member",
}

# Tax scopes: Chicago's transaction tax applies only to e-bike rides; DC's
# published sales tax applies to every ride regardless of vehicle.
TAX_SCOPE_EBIKE_ONLY = "ebike_only"
TAX_SCOPE_ALL_RIDES = "all_rides"


@dataclass(frozen=True)
class CityPricing:
    """Published rate card for one city, plus modeling defaults and notes."""

    key: str
    rates_as_of: str  # date the published rates were verified

    # Non-member single ride.
    non_member_unlock_fee: float
    classic_rate_per_minute: float
    non_member_classic_included_minutes: float  # ride time included in the unlock
    ebike_non_member_rate_per_minute: float
    non_member_parking_fee: float

    # Annual member.
    member_unlock_fee: float
    member_classic_rate_per_minute: float  # overage after the free window
    member_default_free_minutes: float  # default for the classic-free-window setting
    ebike_member_rate_per_minute: float
    # Member e-bike fare cap (None = no cap). Two shapes exist: Chicago's
    # window (minutes cap_start..cap_end covered by the flat cap_fee, the
    # per-minute rate resuming beyond cap_end) and Citi Bike's ceiling
    # (rides up to cap_end pay min(rate * minutes, cap_fee), longer rides pay
    # the plain rate; signaled by cap_start_minute=None).
    ebike_cap_fee: float | None
    ebike_cap_start_minute: int | None
    ebike_cap_end_minute: int | None
    member_parking_fee: float

    # Configurable-default hints for the cost settings UI.
    annual_membership_fee: float
    membership_fee_hint: str
    default_tax_rate_percent: float
    tax_scope: str
    tax_label: str
    tax_hint: str
    default_parking_share_percent: float
    parking_hint: str

    # Things the published pricing offers that the model does not reproduce.
    model_notes: tuple[str, ...] = ()


CHICAGO = CityPricing(
    key="chicago",
    rates_as_of="2026-12-27",
    # Non-member single ride rates from pricing.md.
    non_member_unlock_fee=1.00,
    classic_rate_per_minute=0.20,
    non_member_classic_included_minutes=0.0,
    ebike_non_member_rate_per_minute=0.44,
    non_member_parking_fee=3.00,
    # Annual member rates from pricing.md, plus the classic free-window default.
    member_unlock_fee=0.00,
    member_classic_rate_per_minute=0.20,
    member_default_free_minutes=60.0,
    ebike_member_rate_per_minute=0.20,
    ebike_cap_fee=6.00,
    ebike_cap_start_minute=31,
    ebike_cap_end_minute=45,
    member_parking_fee=2.00,
    annual_membership_fee=143.90,
    membership_fee_hint="Standard fee $143.90; promo option $99.00.",
    default_tax_rate_percent=15.0,
    tax_scope=TAX_SCOPE_EBIKE_ONLY,
    tax_label="Chicago transaction tax",
    tax_hint="The Chicago transaction tax applies only to e-bike rides.",
    default_parking_share_percent=18.75,
    parking_hint=(
        "Out-of-station parking applies to e-bike rides only: $3.00 non-member "
        "and $2.00 annual member, reduced to $0 with the waiver."
    ),
)

# Citi Bike rates verified against https://www.citibikenyc.com/pricing and the
# Citi Bike help center on 2026-12-27, plus the three-city comparison in
# plans/pricing.md. A single ride is $4.99 and includes the first 30 minutes
# of classic ride time ($0.41/min after); ebikes add $0.41/min on top of the
# unlock, charged from the first minute. Annual membership ($239/year) has
# free unlocks, 45 free classic minutes, then $0.27/min overage (per
# plans/pricing.md — the pricing page publishes no separate member overage
# rate), and $0.27/min ebikes capped at $3.65 for rides of 45 minutes or
# less. That cap is the system-wide rule effective January 19, 2027 (per
# plans/pricing.md), replacing the interim Manhattan-only $5.40 cap; the
# model applies it because the Cost step projects future rides. Citi Bike
# charges no parking fees and publishes no per-ride tax.
NYC = CityPricing(
    key="nyc",
    rates_as_of="2026-12-27",
    non_member_unlock_fee=4.99,
    classic_rate_per_minute=0.41,
    non_member_classic_included_minutes=30.0,
    ebike_non_member_rate_per_minute=0.41,
    non_member_parking_fee=0.0,
    member_unlock_fee=0.00,
    member_classic_rate_per_minute=0.27,
    member_default_free_minutes=45.0,
    ebike_member_rate_per_minute=0.27,
    # Ceiling cap: member rides of 45 minutes or less pay min($0.27 * minutes,
    # $3.65); longer rides pay the plain rate (the rule caps only ≤45-min
    # rides). Effective January 19, 2027 per plans/pricing.md.
    ebike_cap_fee=3.65,
    ebike_cap_start_minute=None,
    ebike_cap_end_minute=45,
    member_parking_fee=0.0,
    annual_membership_fee=239.00,
    membership_fee_hint=(
        "Standard fee $239.00/year; the Lyft Pink All Access plan is $199.00/year "
        "with the same ride terms."
    ),
    default_tax_rate_percent=0.0,
    tax_scope=TAX_SCOPE_EBIKE_ONLY,
    tax_label="Tax",
    tax_hint="Citi Bike publishes no per-ride tax, so the modeled default is 0%.",
    default_parking_share_percent=0.0,
    parking_hint="Citi Bike charges no parking fees; rides end at a station dock.",
    model_notes=(
        "The $3.65 member ebike cap applies to rides of 45 minutes or less "
        "and takes effect January 19, 2027, replacing the interim "
        "Manhattan-only $5.40 cap (per plans/pricing.md). The model uses the "
        "new system-wide cap because the Cost step projects future rides. "
        "The published rule caps only rides of 45 minutes or less, so longer "
        "rides pay the full $0.27/min with no cap carryover.",
        "Annual members also receive a set amount of free ebike minutes each "
        "year; that perk is not modeled.",
        "Citi Bike bills partial ebike minutes rounded up to the next full "
        "minute; the model uses raw average durations instead.",
        "Member classic rides over 45 minutes are modeled at the $0.27/min "
        "overage rate from plans/pricing.md; the official pricing page "
        "publishes no separate member overage rate.",
    ),
)

# Capital Bikeshare rates verified against https://capitalbikeshare.com/pricing,
# the Capital Bikeshare help center, and captured ride receipts on 2026-12-27,
# plus the three-city comparison in plans/pricing.md. Single rides are $1
# unlock plus $0.15/min classic or $0.35/min ebike from the first minute.
# Annual membership ($120/year) has free unlocks, 45 free classic minutes,
# then $0.05/min; ebikes are $0.15/min from the first minute (included ride
# time covers classic bikes only). Rides include standard sales tax based on
# the ride-start jurisdiction (6% modeled for DC). Ebike parking at stations
# is free; locking an ebike to a public bike rack adds a $3.00 non-member /
# $2.00 member fee (plans/pricing.md — the official pages confirm the fee but
# do not publish the amount), waived for members near full stations.
DC = CityPricing(
    key="dc",
    rates_as_of="2026-12-27",
    non_member_unlock_fee=1.00,
    classic_rate_per_minute=0.15,
    non_member_classic_included_minutes=0.0,
    ebike_non_member_rate_per_minute=0.35,
    non_member_parking_fee=3.00,
    member_unlock_fee=0.00,
    member_classic_rate_per_minute=0.05,
    member_default_free_minutes=45.0,
    ebike_member_rate_per_minute=0.15,
    ebike_cap_fee=None,
    ebike_cap_start_minute=None,
    ebike_cap_end_minute=None,
    member_parking_fee=2.00,
    annual_membership_fee=120.00,
    membership_fee_hint=(
        "Standard fee $120.00/year; the 30-day membership is $25.00/month with "
        "the same ride terms."
    ),
    default_tax_rate_percent=6.0,
    tax_scope=TAX_SCOPE_ALL_RIDES,
    tax_label="Sales tax",
    tax_hint=(
        "Capital Bikeshare rides include standard sales tax based on the "
        "ride-start jurisdiction; 6% is modeled for DC starts (adjust for "
        "Maryland or Virginia starts)."
    ),
    default_parking_share_percent=0.0,
    parking_hint=(
        "Ebike parking at Capital Bikeshare stations is free. Locking an ebike "
        "to a public bike rack adds a $3.00 non-member / $2.00 member fee "
        "(members park free near full stations); plans/pricing.md lists these "
        "amounts and the official pages publish no figure. The modeled "
        "parking-use share defaults to 0% — set it or switch the source to "
        "observed to apply the fee to your imported rides."
    ),
    model_notes=(
        "Day Pass ($10/day) and 30-Day membership ($25/month) share the member "
        "rate structure; the model covers single ride vs. annual member only.",
        "Ebike per-minute charges start at unlock — included ride time covers "
        "classic bikes only.",
    ),
)

CITY_PRICING: dict[str, CityPricing] = {
    profile.key: profile for profile in (CHICAGO, NYC, DC)
}

# Chicago remains the default pricing profile for unknown city keys.
DEFAULT_CITY = "chicago"


def get_pricing(city: str | None) -> CityPricing:
    """Return the pricing profile for ``city``, defaulting to Chicago."""
    if city in CITY_PRICING:
        return CITY_PRICING[city]
    return CITY_PRICING[DEFAULT_CITY]


VEHICLE_CLASS_MAP = {
    "classic_v2": "classic",
    "cosmo": "ebike",
    "electric_v2": "ebike",
}


def vehicle_class(bike_type: str | None) -> str:
    """Map a parsed bike image type to classic, ebike, or unknown."""
    return VEHICLE_CLASS_MAP.get(bike_type or "", "unknown")


def _finite_nonnegative(value: float, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric.") from exc
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label} must be a non-negative number.")
    return number


def _validate_tier(tier: str) -> None:
    if tier not in TIERS:
        raise ValueError(f"Unknown membership tier '{tier}'.")


def unlock_fee(pricing: CityPricing, tier: str) -> float:
    _validate_tier(tier)
    if tier == "non_member":
        return pricing.non_member_unlock_fee
    return pricing.member_unlock_fee


def parking_fee(pricing: CityPricing, tier: str, waived: bool = False) -> float:
    """Parking fee for an e-bike ride; waiver reduces the fee to $0."""
    _validate_tier(tier)
    if waived:
        return 0.0
    if tier == "non_member":
        return pricing.non_member_parking_fee
    return pricing.member_parking_fee


def classic_breakdown(
    pricing: CityPricing,
    tier: str,
    minutes: float,
    annual_classic_free_minutes: float | None = None,
) -> dict[str, float]:
    """Piecewise classic cost.

    Non-members pay the per-minute rate from the first minute minus whatever
    ride time their unlock includes (Citi Bike single rides include 30
    minutes; Divvy and Capital Bikeshare include none). Annual members get the
    configured free window, then the member overage rate.
    """
    _validate_tier(tier)
    duration = _finite_nonnegative(minutes, "Duration")
    if tier == "non_member":
        included = pricing.non_member_classic_included_minutes
        covered = min(duration, included)
        charged = max(duration - included, 0.0)
        fee = charged * pricing.classic_rate_per_minute
    else:
        if annual_classic_free_minutes is None:
            annual_classic_free_minutes = pricing.member_default_free_minutes
        free_minutes = _finite_nonnegative(
            annual_classic_free_minutes, "Classic free minutes"
        )
        covered = min(duration, free_minutes)
        charged = max(duration - free_minutes, 0.0)
        fee = charged * pricing.member_classic_rate_per_minute
    return {
        "charged_minutes": charged,
        "covered_minutes": covered,
        "fee": fee,
    }


def classic_ride_fee(
    pricing: CityPricing,
    tier: str,
    minutes: float,
    annual_classic_free_minutes: float | None = None,
) -> float:
    return classic_breakdown(
        pricing, tier, minutes, annual_classic_free_minutes
    )["fee"]


def ebike_breakdown(pricing: CityPricing, tier: str, minutes: float) -> dict[str, float]:
    """Piecewise e-bike cost, including member fare caps.

    Chicago uses a window cap (minutes 31-45 covered by the flat $6.00 fee,
    the per-minute rate resuming beyond minute 45); Citi Bike uses a ceiling
    cap (rides of 45 minutes or less pay the lesser of the per-minute charge
    and $3.65, longer rides pay the plain rate). Capital Bikeshare has no
    member cap and charges the member e-bike rate from the first minute.
    """
    _validate_tier(tier)
    duration = _finite_nonnegative(minutes, "Duration")
    if tier == "non_member":
        return {
            "charged_minutes": duration,
            "covered_minutes": 0.0,
            "fee": duration * pricing.ebike_non_member_rate_per_minute,
        }

    rate = pricing.ebike_member_rate_per_minute
    if pricing.ebike_cap_fee is None:
        return {
            "charged_minutes": duration,
            "covered_minutes": 0.0,
            "fee": duration * rate,
        }

    cap_end = pricing.ebike_cap_end_minute
    if pricing.ebike_cap_start_minute is None:
        # Ceiling shape: rides up to the cap end minute pay the lesser of the
        # per-minute charge and the cap; the published rule caps only those
        # rides, so longer rides pay the plain member rate with no carryover.
        cap_fee = pricing.ebike_cap_fee
        if duration <= cap_end:
            charged = min(duration, cap_fee / rate)
            covered = duration - charged
            fee = min(duration * rate, cap_fee)
        else:
            charged = duration
            covered = 0.0
            fee = duration * rate
        return {
            "charged_minutes": charged,
            "covered_minutes": covered,
            "fee": fee,
        }

    cap_start = pricing.ebike_cap_start_minute
    # Window shape: minutes 1..cap_start-1 charge at the member rate (which
    # totals exactly the cap fee at cap_start-1 minutes); minutes
    # cap_start..cap_end are covered by the flat cap; beyond cap_end the rate
    # resumes on top of the cap.
    rate_window_end = float(cap_start - 1)
    if duration <= rate_window_end:
        charged = duration
        covered = 0.0
        fee = duration * rate
    elif duration <= cap_end:
        charged = rate_window_end
        covered = duration - rate_window_end
        fee = pricing.ebike_cap_fee
    else:
        charged = duration - float(cap_end - cap_start + 1)
        covered = float(cap_end - cap_start + 1)
        fee = pricing.ebike_cap_fee + (duration - cap_end) * rate
    return {
        "charged_minutes": charged,
        "covered_minutes": covered,
        "fee": fee,
    }


def ebike_ride_fee(pricing: CityPricing, tier: str, minutes: float) -> float:
    return ebike_breakdown(pricing, tier, minutes)["fee"]


def tax_amount(
    pricing: CityPricing, vehicle: str, subtotal: float, tax_rate_percent: float
) -> float:
    """Tax on a ride subtotal, scoped per the city profile.

    Chicago's transaction tax applies only to e-bike rides; DC's sales tax
    applies to every modeled ride. Unknown vehicles are never taxed because
    the model never prices them.
    """
    if pricing.tax_scope == TAX_SCOPE_EBIKE_ONLY:
        if vehicle != "ebike":
            return 0.0
    elif vehicle not in ("classic", "ebike"):
        return 0.0
    rate = _finite_nonnegative(tax_rate_percent, "Tax rate")
    if rate > 100:
        raise ValueError("Tax rate must be between 0 and 100.")
    return _finite_nonnegative(subtotal, "Tax subtotal") * rate / 100.0


def expected_ride_cost(
    pricing: CityPricing,
    tier: str,
    classic_share: float,
    ebike_share: float,
    classic_minutes: float,
    ebike_minutes: float,
    parking_share_percent: float,
    parking_waiver: bool = False,
    tax_rate_percent: float | None = None,
    annual_classic_free_minutes: float | None = None,
) -> dict[str, float]:
    """Expected modeled cost for one ride under a vehicle mix and duration mode.

    Parking is applied probabilistically to e-bikes at ``parking_share_percent``
    (Chicago's out-of-station fee and DC's lock-to-rack fee; Citi Bike
    charges none). Tax follows the city scope: e-bike-only for Chicago, every
    modeled ride for DC. Unknown vehicles are not modeled as classic bikes, so
    shares may sum below 1.
    """
    _validate_tier(tier)
    classic = _finite_nonnegative(classic_share, "Classic share")
    ebike = _finite_nonnegative(ebike_share, "E-bike share")
    if classic > 1 or ebike > 1 or classic + ebike > 1:
        raise ValueError("Vehicle shares must each be between 0 and 1 and sum to at most 1.")

    parking_share = _finite_nonnegative(parking_share_percent, "Parking share")
    if parking_share > 100:
        raise ValueError("Parking share must be between 0 and 100.")
    if tax_rate_percent is None:
        tax_rate_percent = pricing.default_tax_rate_percent
    tax_rate = _finite_nonnegative(tax_rate_percent, "Tax rate")
    if tax_rate > 100:
        raise ValueError("Tax rate must be between 0 and 100.")

    classic_fee = classic_ride_fee(
        pricing, tier, classic_minutes, annual_classic_free_minutes
    )
    ebike_fee = ebike_ride_fee(pricing, tier, ebike_minutes)

    modeled_share = classic + ebike
    unlock = modeled_share * unlock_fee(pricing, tier)
    parking_probability = parking_share / 100.0
    parking = (
        ebike * parking_probability * parking_fee(pricing, tier, waived=parking_waiver)
    )
    ride_fee = classic * classic_fee + ebike * ebike_fee
    if pricing.tax_scope == TAX_SCOPE_ALL_RIDES:
        # Sales tax applies to the full modeled ride charge (fees, unlock,
        # and expected parking) across the vehicle mix.
        tax = (ride_fee + unlock + parking) * tax_rate / 100.0
    else:
        tax = (
            ebike
            * tax_rate
            / 100.0
            * (
                ebike_fee
                + unlock_fee(pricing, tier)
                + parking_probability * parking_fee(pricing, tier, waived=parking_waiver)
            )
        )

    return {
        "classic_ride_fee": classic_fee,
        "ebike_ride_fee": ebike_fee,
        "ride_fee": ride_fee,
        "unlock_fee": unlock,
        "parking_fee": parking,
        "tax": tax,
        "total": ride_fee + unlock + parking + tax,
    }
