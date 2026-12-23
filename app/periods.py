"""Statistical detection of unusually frequent route windows.

The scanner uses a Poisson scan statistic over daily windows. Windows are
compared with each route's long-term baseline rate, and significance is
controlled across all candidate windows and routes. Results are independent of
the configurable routes pivot date.
"""

from __future__ import annotations

import bisect
import math
import sqlite3
from datetime import date, datetime, time, timedelta

from app.routes import (
    _alias_station_map,
    _endpoint_key_for_station,
    canonical_endpoint_pair,
    endpoint_label,
    parse_endpoint_key,
    parse_ride_start_datetime,
)

DEFAULT_WINDOW_LENGTHS = (3, 7, 14, 30, 60, 90, 180, 365)
MIN_WINDOW_RIDES = 5
MIN_EFFECT_RATIO = 1.5
DEFAULT_ALPHA = 0.05


def poisson_tail(k: int, lam: float) -> float:
    """Probability of observing at least ``k`` events under Poisson(lam).

    Small rates use an exact log-space recurrence; large rates use a
    continuity-corrected normal approximation so exp(-lam) underflow does not
    produce false p-values.
    """
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    if lam > 100:
        z = (k - 0.5 - lam) / math.sqrt(lam)
        return 0.5 * math.erfc(z / math.sqrt(2))

    log_term = -lam
    cdf = math.exp(log_term)
    for i in range(1, k):
        log_term += math.log(lam) - math.log(i)
        cdf += math.exp(log_term)
    return max(0.0, min(1.0, 1.0 - cdf))


def log_likelihood_ratio(k: int, lam: float) -> float:
    """Poisson log-likelihood ratio for an observed count above expectation."""
    if lam <= 0 or k <= lam:
        return 0.0
    return k * math.log(k / lam) - (k - lam)


def benjamini_hochberg_threshold(p_values: list[float], alpha: float) -> float:
    """Largest p-value satisfying Benjamini-Hochberg FDR control."""
    if not p_values:
        return 0.0
    total = len(p_values)
    threshold = 0.0
    for rank, p_value in enumerate(sorted(p_values), 1):
        if p_value <= alpha * rank / total:
            threshold = p_value
    return threshold


def _significant_windows(
    candidates: list[dict[str, object]], threshold: float
) -> list[dict[str, object]]:
    """Keep windows that pass FDR and the minimum effect ratio."""
    return [
        candidate
        for candidate in candidates
        if candidate["p_value"] <= threshold
        and candidate["rides"] / candidate["expected"] >= MIN_EFFECT_RATIO
    ]


def _count_between(timestamps: list[datetime], start: date, end: date) -> int:
    start_dt = datetime.combine(start, time.min)
    end_dt = datetime.combine(end, time.min)
    return bisect.bisect_left(timestamps, end_dt) - bisect.bisect_left(timestamps, start_dt)


def _window_stats(
    timestamps: list[datetime], start: date, length_days: int, baseline_rate: float
) -> dict[str, object]:
    end = start + timedelta(days=length_days)
    rides = _count_between(timestamps, start, end)
    expected = baseline_rate * length_days
    return {
        "start": start,
        "end": end,
        "length": length_days,
        "rides": rides,
        "expected": expected,
        "p_value": poisson_tail(rides, expected),
        "llr": log_likelihood_ratio(rides, expected),
    }


def _candidate_windows(
    timestamps: list[datetime],
    archive_days: int,
    active_start: date,
    active_end: date,
    lengths: tuple[int, ...],
    min_rides: int,
) -> tuple[list[dict[str, object]], int]:
    """Daily candidate windows for one route or the whole archive."""
    count = len(timestamps)
    baseline = count / archive_days if archive_days > 0 else 0.0
    candidates: list[dict[str, object]] = []
    tested = 0
    active_days = (active_end - active_start).days
    for length in lengths:
        if active_days < length:
            continue
        start = active_start
        last_start = active_end - timedelta(days=length)
        while start <= last_start:
            stats = _window_stats(timestamps, start, length, baseline)
            tested += 1
            if stats["rides"] >= min_rides:
                candidates.append(stats)
            start += timedelta(days=1)
    return candidates, tested


def _merge_same_length(
    candidates: list[dict[str, object]],
    timestamps: list[datetime],
    baseline_rate: float,
) -> list[dict[str, object]]:
    """Merge adjacent significant windows of the same length.

    Unions are recomputed from the original timestamps, so overlapping windows
    are not double-counted. Different lengths are kept separate to avoid broad
    cross-length unions.
    """
    by_length: dict[int, list[dict[str, object]]] = {}
    for candidate in candidates:
        by_length.setdefault(candidate["length"], []).append(candidate)

    merged: list[dict[str, object]] = []
    for length, windows in by_length.items():
        windows.sort(key=lambda window: window["start"])
        unions: list[dict[str, date]] = []
        for window in windows:
            if unions and window["start"] <= unions[-1]["end"]:
                unions[-1]["end"] = max(unions[-1]["end"], window["end"])
            else:
                unions.append({"start": window["start"], "end": window["end"]})
        for union in unions:
            union_length = (union["end"] - union["start"]).days
            stats = _window_stats(timestamps, union["start"], union_length, baseline_rate)
            stats["length"] = union_length
            merged.append(stats)
    return merged


def _select_windows(merged: list[dict[str, object]]) -> list[dict[str, object]]:
    """Top three non-overlapping windows, ranked by Poisson log-likelihood."""
    merged.sort(key=lambda window: (-window["llr"], -window["length"]))
    selected: list[dict[str, object]] = []
    for window in merged:
        overlaps = any(
            not (window["end"] <= chosen["start"] or window["start"] >= chosen["end"])
            for chosen in selected
        )
        if overlaps:
            continue
        selected.append(window)
        if len(selected) >= 3:
            break
    return selected


def _date_label(value: date) -> str:
    return f"{value.strftime('%B')} {value.day}, {value.year}"


def _format_window(window: dict[str, object]) -> dict[str, object]:
    expected = float(window["expected"])
    rides = int(window["rides"])
    ratio = rides / expected if expected > 0 else 0.0
    p_value = float(window["p_value"])
    if p_value < 0.001:
        p_label = "p < 0.001"
    else:
        p_label = f"p = {p_value:.3g}"
    return {
        "start_label": _date_label(window["start"]),
        "end_label": _date_label(window["end"]),
        "length": int(window["length"]),
        "rides": rides,
        "expected": round(expected, 1),
        "ratio": round(ratio, 2),
        "p_label": p_label,
        "llr": round(float(window["llr"]), 1),
    }


def _route_timestamps(
    conn: sqlite3.Connection,
) -> tuple[dict[tuple[str, str], list[datetime]], list[datetime]]:
    alias_map = _alias_station_map(conn)
    rows = conn.execute(
        """
        SELECT date_raw, start_time_raw, start_station_raw, end_station_raw
        FROM rides
        WHERE start_station_raw IS NOT NULL AND end_station_raw IS NOT NULL
        """
    ).fetchall()

    routes: dict[tuple[str, str], list[datetime]] = {}
    all_timestamps: list[datetime] = []
    for row in rows:
        seen_at = parse_ride_start_datetime(row["date_raw"], row["start_time_raw"])
        if seen_at is None:
            continue
        pair = canonical_endpoint_pair(
            _endpoint_key_for_station(row["start_station_raw"], alias_map),
            _endpoint_key_for_station(row["end_station_raw"], alias_map),
        )
        routes.setdefault(pair, []).append(seen_at)
        all_timestamps.append(seen_at)

    for timestamps in routes.values():
        timestamps.sort()
    all_timestamps.sort()
    return routes, all_timestamps


def detect_route_windows(
    conn: sqlite3.Connection,
    lengths: tuple[int, ...] = DEFAULT_WINDOW_LENGTHS,
    min_rides: int = MIN_WINDOW_RIDES,
    alpha: float = DEFAULT_ALPHA,
) -> list[dict[str, object]]:
    """Detect statistically significant frequency windows per endpoint pair."""
    routes, all_timestamps = _route_timestamps(conn)
    if not all_timestamps:
        return []

    archive_start = min(all_timestamps).date()
    archive_end = max(all_timestamps).date()
    archive_days = max((archive_end - archive_start).days, 1)

    candidate_data: dict[tuple[str, str], list[dict[str, object]]] = {}
    all_candidates: list[dict[str, object]] = []
    for pair, timestamps in routes.items():
        if len(timestamps) < min_rides:
            candidate_data[pair] = []
            continue
        active_start = timestamps[0].date()
        active_end = timestamps[-1].date()
        candidates, _ = _candidate_windows(
            timestamps, archive_days, active_start, active_end, lengths, min_rides
        )
        candidate_data[pair] = candidates
        all_candidates.extend(candidates)

    threshold = benjamini_hochberg_threshold(
        [candidate["p_value"] for candidate in all_candidates], alpha
    )
    results: list[dict[str, object]] = []
    for pair, timestamps in routes.items():
        candidates = candidate_data[pair]
        baseline = len(timestamps) / archive_days
        significant = _significant_windows(candidates, threshold)
        merged = _merge_same_length(significant, timestamps, baseline)
        windows = _select_windows(merged)

        endpoint_a_kind, _ = parse_endpoint_key(pair[0])
        endpoint_b_kind, _ = parse_endpoint_key(pair[1])
        formatted = [_format_window(window) for window in windows]
        results.append(
            {
                "endpoint_a_key": pair[0],
                "endpoint_b_key": pair[1],
                "endpoint_a_kind": endpoint_a_kind,
                "endpoint_b_kind": endpoint_b_kind,
                "endpoint_a_name": endpoint_label(conn, pair[0]),
                "endpoint_b_name": endpoint_label(conn, pair[1]),
                "ride_count": len(timestamps),
                "eligible": len(timestamps) >= min_rides,
                "windows": formatted,
                "best_llr": formatted[0]["llr"] if formatted else 0.0,
            }
        )

    results.sort(
        key=lambda result: (
            -result["best_llr"],
            -result["ride_count"],
            result["endpoint_a_name"].casefold(),
            result["endpoint_b_name"].casefold(),
        )
    )
    return results


def global_frequency_windows(
    conn: sqlite3.Connection,
    lengths: tuple[int, ...] = DEFAULT_WINDOW_LENGTHS,
    min_rides: int = MIN_WINDOW_RIDES,
    alpha: float = DEFAULT_ALPHA,
) -> list[dict[str, object]]:
    """Detect significant frequency windows across all rides combined."""
    _, all_timestamps = _route_timestamps(conn)
    if not all_timestamps:
        return []

    archive_start = min(all_timestamps).date()
    archive_end = max(all_timestamps).date()
    archive_days = max((archive_end - archive_start).days, 1)
    baseline = len(all_timestamps) / archive_days
    candidates, _ = _candidate_windows(
        all_timestamps, archive_days, archive_start, archive_end, lengths, min_rides
    )
    threshold = benjamini_hochberg_threshold(
        [candidate["p_value"] for candidate in candidates], alpha
    )
    significant = _significant_windows(candidates, threshold)
    merged = _merge_same_length(significant, all_timestamps, baseline)
    return [_format_window(window) for window in _select_windows(merged)]
