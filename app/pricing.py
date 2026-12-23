"""Divvy pricing model derived from ``pricing.md``.

The model keeps the two supported tiers only (non-member single ride and annual
member). Vehicle identity comes from the parsed bike image type; unknown bike
types are never silently treated as classic bikes.
"""

from __future__ import annotations

import math

TIERS = ("non_member", "annual_member")
TIER_LABELS = {
    "non_member": "Non-member single ride",
    "annual_member": "Annual member",
}

# Non-member single ride rates from pricing.md.
NON_MEMBER_UNLOCK_FEE = 1.00
CLASSIC_RATE_PER_MINUTE = 0.20
EBike_NON_MEMBER_RATE_PER_MINUTE = 0.44
NON_MEMBER_PARKING_FEE = 3.00

# Annual member rates from pricing.md, plus the classic free-window default.
ANNUAL_MEMBER_UNLOCK_FEE = 0.00
ANNUAL_MEMBER_EBIKE_RATE_PER_MINUTE = 0.20
ANNUAL_MEMBER_EBIKE_CAP_FEE = 6.00
ANNUAL_MEMBER_EBIKE_CAP_START_MINUTE = 31
ANNUAL_MEMBER_EBIKE_CAP_END_MINUTE = 45
ANNUAL_MEMBER_PARKING_FEE = 2.00

# Configurable defaults; each is overridable in the cost settings UI.
# The Chicago transaction tax applies only to e-bike rides.
DEFAULT_TAX_RATE_PERCENT = 15.0
DEFAULT_PARKING_SHARE_PERCENT = 18.75
DEFAULT_ANNUAL_CLASSIC_FREE_MINUTES = 60.0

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


def unlock_fee(tier: str) -> float:
    _validate_tier(tier)
    return NON_MEMBER_UNLOCK_FEE if tier == "non_member" else ANNUAL_MEMBER_UNLOCK_FEE


def parking_fee(tier: str, waived: bool = False) -> float:
    """Parking fee for an e-bike ride; waiver reduces the fee to $0."""
    _validate_tier(tier)
    if waived:
        return 0.0
    return NON_MEMBER_PARKING_FEE if tier == "non_member" else ANNUAL_MEMBER_PARKING_FEE


def classic_breakdown(
    tier: str,
    minutes: float,
    annual_classic_free_minutes: float = DEFAULT_ANNUAL_CLASSIC_FREE_MINUTES,
) -> dict[str, float]:
    """Piecewise classic cost; annual members get the configured free window."""
    _validate_tier(tier)
    duration = _finite_nonnegative(minutes, "Duration")
    free_minutes = _finite_nonnegative(annual_classic_free_minutes, "Classic free minutes")
    if tier == "non_member":
        charged = duration
        covered = 0.0
        fee = duration * CLASSIC_RATE_PER_MINUTE
    else:
        covered = min(duration, free_minutes)
        charged = max(duration - free_minutes, 0.0)
        fee = charged * CLASSIC_RATE_PER_MINUTE
    return {
        "charged_minutes": charged,
        "covered_minutes": covered,
        "fee": fee,
    }


def classic_ride_fee(
    tier: str,
    minutes: float,
    annual_classic_free_minutes: float = DEFAULT_ANNUAL_CLASSIC_FREE_MINUTES,
) -> float:
    return classic_breakdown(tier, minutes, annual_classic_free_minutes)["fee"]


def ebike_breakdown(tier: str, minutes: float) -> dict[str, float]:
    """Piecewise e-bike cost, including the annual member 31–45 minute cap."""
    _validate_tier(tier)
    duration = _finite_nonnegative(minutes, "Duration")
    if tier == "non_member":
        return {
            "charged_minutes": duration,
            "covered_minutes": 0.0,
            "fee": duration * EBike_NON_MEMBER_RATE_PER_MINUTE,
        }

    if duration <= 30:
        charged = duration
        covered = 0.0
        fee = duration * ANNUAL_MEMBER_EBIKE_RATE_PER_MINUTE
    elif duration <= ANNUAL_MEMBER_EBIKE_CAP_END_MINUTE:
        charged = 30.0
        covered = duration - 30.0
        fee = ANNUAL_MEMBER_EBIKE_CAP_FEE
    else:
        charged = duration - (ANNUAL_MEMBER_EBIKE_CAP_END_MINUTE - 30.0)
        covered = ANNUAL_MEMBER_EBIKE_CAP_END_MINUTE - 30.0
        fee = ANNUAL_MEMBER_EBIKE_CAP_FEE + (
            duration - ANNUAL_MEMBER_EBIKE_CAP_END_MINUTE
        ) * ANNUAL_MEMBER_EBIKE_RATE_PER_MINUTE
    return {
        "charged_minutes": charged,
        "covered_minutes": covered,
        "fee": fee,
    }


def ebike_ride_fee(tier: str, minutes: float) -> float:
    return ebike_breakdown(tier, minutes)["fee"]


def tax_amount(vehicle: str, subtotal: float, tax_rate_percent: float) -> float:
    """Chicago transaction tax applies only to e-bike rides."""
    if vehicle != "ebike":
        return 0.0
    rate = _finite_nonnegative(tax_rate_percent, "Tax rate")
    if rate > 100:
        raise ValueError("Tax rate must be between 0 and 100.")
    return _finite_nonnegative(subtotal, "Tax subtotal") * rate / 100.0


def expected_ride_cost(
    tier: str,
    classic_share: float,
    ebike_share: float,
    classic_minutes: float,
    ebike_minutes: float,
    parking_share_percent: float,
    parking_waiver: bool = False,
    tax_rate_percent: float = DEFAULT_TAX_RATE_PERCENT,
    annual_classic_free_minutes: float = DEFAULT_ANNUAL_CLASSIC_FREE_MINUTES,
) -> dict[str, float]:
    """Expected modeled cost for one ride under a vehicle mix and duration mode.

    Parking is applied probabilistically to e-bikes at ``parking_share_percent``;
    tax applies only to e-bike ride fees, parking, and unlock fees. Unknown
    vehicles are not modeled as classic bikes, so shares may sum below 1.
    """
    _validate_tier(tier)
    classic = _finite_nonnegative(classic_share, "Classic share")
    ebike = _finite_nonnegative(ebike_share, "E-bike share")
    if classic > 1 or ebike > 1 or classic + ebike > 1:
        raise ValueError("Vehicle shares must each be between 0 and 1 and sum to at most 1.")

    parking_share = _finite_nonnegative(parking_share_percent, "Parking share")
    if parking_share > 100:
        raise ValueError("Parking share must be between 0 and 100.")
    tax_rate = _finite_nonnegative(tax_rate_percent, "Tax rate")
    if tax_rate > 100:
        raise ValueError("Tax rate must be between 0 and 100.")

    classic_fee = classic_ride_fee(tier, classic_minutes, annual_classic_free_minutes)
    ebike_fee = ebike_ride_fee(tier, ebike_minutes)

    modeled_share = classic + ebike
    unlock = modeled_share * unlock_fee(tier)
    parking_probability = parking_share / 100.0
    parking = (
        ebike * parking_probability * parking_fee(tier, waived=parking_waiver)
    )
    tax = (
        ebike
        * tax_rate
        / 100.0
        * (
            ebike_fee
            + unlock_fee(tier)
            + parking_probability * parking_fee(tier, waived=parking_waiver)
        )
    )

    ride_fee = classic * classic_fee + ebike * ebike_fee
    return {
        "classic_ride_fee": classic_fee,
        "ebike_ride_fee": ebike_fee,
        "ride_fee": ride_fee,
        "unlock_fee": unlock,
        "parking_fee": parking,
        "tax": tax,
        "total": ride_fee + unlock + parking + tax,
    }
