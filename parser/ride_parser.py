"""Parse bike-share ride-history HTML into structured ride records.

The three supported portals (Divvy, Citi Bike, Capital Bikeshare) all serve
the same Lyft ride-history SPA, so one parser covers every city. It prefers
stable ``data-testid`` anchors and keeps styled-components class fallbacks for
older markup. It never writes CSV or prints rows; callers receive structured
dictionaries and can decide how to normalize/quarantine them.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

WRAPPER_CLASS = "Components__Wrapper"
CARD_TESTID = "DATA_TESTID_RIDE_OVERVIEW_CARD"
CARD_CLASS = "Components__CardContainer"
DETAILS_CONTAINER_TESTID = "DATA_TESTID_RIDE_DETAILS_CONTAINER"
DETAILS_CONTAINER_CLASS = "Components__DetailsCard"
DETAILS_INFO_TESTID = "DATA_TESTID_RIDE_DETAILS_INFO"
DETAILS_ERROR_TESTID = "DATA_TESTID_RIDE_DETAILS_ERROR"
SHOW_MORE_TESTID = "DATA_TESTID_SHOW_MORE"

# Rideable image asset names differ per Lyft system, observed in real captures:
# Divvy uses divvy_bike_classic_v2 / divvy_bike_cosmo / divvy_bike_electric_v2,
# Citi Bike uses motivate_bike_classic_v2 (classic) and citi_bike_cosmo
# (ebike), and Capital Bikeshare uses capital_bike_classic_v2 (classic) and
# cabi_cosmo (ebike). The captured suffix (classic_v2, cosmo, electric_v2) is
# what matters; app.pricing.VEHICLE_CLASS_MAP maps it to a vehicle class.
BIKE_ASSET_PREFIXES = (
    "divvy_bike",
    "citi_bike",
    "capital_bike",
    "capital_bikeshare",
    "motivate_bike",
    "cabi",
)
BIKE_ASSET_RE = re.compile(
    r"(?:%s)_([A-Za-z0-9_]+)" % "|".join(BIKE_ASSET_PREFIXES)
)


def _normalize(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = " ".join(text.split())
    return cleaned or None


def _find_by_testid(node, testid: str):
    return node.find(attrs={"data-testid": testid})


def _find_by_class(node, class_fragment: str):
    return node.find(class_=re.compile(class_fragment))


def _direct_text(node) -> str | None:
    """Text directly owned by a node, excluding nested child text."""
    if node is None:
        return None
    pieces = [str(child) for child in node.find_all(string=True, recursive=False)]
    return _normalize(" ".join(pieces))


def _parse_duration(raw: str | None) -> float | None:
    if not raw:
        return None
    minutes = 0.0
    found = False
    for match in re.finditer(r"(\d+(?:\.\d+)?)\s*(min|minute|minutes)", raw, re.IGNORECASE):
        minutes += float(match.group(1))
        found = True
    for match in re.finditer(r"(\d+(?:\.\d+)?)\s*(hr|hour|hours)", raw, re.IGNORECASE):
        minutes += float(match.group(1)) * 60
        found = True
    return minutes if found else None


def _parse_money(raw: str | None) -> float | None:
    if not raw:
        return None
    match = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)", raw)
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def _parse_signed_money(raw: str | None) -> float | None:
    """Parse a price amount while preserving negative waiver adjustments."""
    if not raw:
        return None
    match = re.search(r"(-?)\s*\$?\s*([\d,]+(?:\.\d+)?)", raw)
    if not match:
        return None
    amount = float(match.group(2).replace(",", ""))
    return -amount if match.group(1) == "-" else amount


def _parse_summary_details(card) -> dict[str, str]:
    summary: dict[str, str] = {}
    details = _find_by_class(card, "Components__Details")
    if details is None:
        return summary
    for detail in details.find_all(class_=re.compile("Components__Detail")):
        label_node = detail.find(class_=re.compile("Components__TextMuted"))
        label = _normalize(label_node.get_text()) if label_node else None
        if label:
            label = label.rstrip(":").strip()
        full_text = _normalize(detail.get_text(" ", strip=True))
        if not full_text:
            continue
        value = full_text
        if label and value.startswith(label):
            value = value[len(label):]
        value = value.lstrip(": ").strip()
        if label:
            summary[label] = value
    return summary


def _parse_bike(card) -> tuple[str | None, str | None]:
    rideable = _find_by_class(card, "Components__RideableInfo")
    if rideable is None:
        return None, None

    bike_id_node = _find_by_testid(rideable, "core-ui-text")
    if bike_id_node is None:
        bike_id_node = rideable.find("span")
    bike_id = _normalize(bike_id_node.get_text()) if bike_id_node else None

    image = rideable.find("img")
    src = image.get("src") if image else None
    bike_type = None
    if src:
        match = BIKE_ASSET_RE.search(src)
        if match:
            bike_type = match.group(1)

    return bike_id, bike_type


def _parse_route(info_node) -> dict[str, str | None]:
    route = _find_by_class(info_node, "Components__Route")
    if route is None:
        route = info_node

    start = _find_by_class(route, "Components__Start")
    end = _find_by_class(route, "Components__End")

    def parse_endpoint(endpoint):
        if endpoint is None:
            return None, None
        station_node = _find_by_testid(endpoint, "core-ui-text")
        if station_node is None:
            station_node = endpoint.find(class_=re.compile("sc-cx1xxi"))
        station = _direct_text(station_node)

        time_node = endpoint.find(class_=re.compile("Components__TextMuted"))
        if time_node is None and station_node is not None:
            time_node = station_node.find(class_=re.compile("Components__TextMuted"))
        time_raw = _normalize(time_node.get_text()) if time_node else None
        return station, time_raw

    start_station, start_time = parse_endpoint(start)
    end_station, end_time = parse_endpoint(end)
    return {
        "start_station_raw": start_station,
        "start_time_raw": start_time,
        "end_station_raw": end_station,
        "end_time_raw": end_time,
    }


def _parse_price_items(info_node) -> list[dict[str, str | float | None]]:
    """Extract price-breakdown line items (label, raw amount, signed amount)."""
    breakdown = _find_by_class(info_node, "Components__PriceBreakdown")
    price_node = _find_by_class(breakdown, "Components__Price") if breakdown else None
    if price_node is None:
        return []

    titles = price_node.find_all(class_=re.compile("Components__PriceTitle"))
    amounts = price_node.find_all(class_=re.compile("Components__PriceAmount"))
    items: list[dict[str, str | float | None]] = []
    for title, amount in zip(titles, amounts):
        label = _normalize(title.get_text()) or ""
        amount_raw = _normalize(amount.get_text())
        if not label:
            continue
        items.append(
            {
                "label": label,
                "amount_raw": amount_raw,
                "amount": _parse_signed_money(amount_raw),
            }
        )
    return items


def _has_parking_fee(items: list[dict[str, str | float | None]]) -> bool:
    """Historical parking-use indicator from positive parking-fee line items."""
    for item in items:
        label = str(item["label"]).casefold()
        amount = item["amount"]
        if label.startswith("parking fee") and amount is not None and amount > 0:
            return True
    return False


def _parse_price(info_node, summary_price: str | None) -> tuple[str | None, float | None]:
    breakdown = _find_by_class(info_node, "Components__PriceBreakdown")
    price_node = _find_by_class(breakdown, "Components__Price") if breakdown else None

    total_raw = None
    if price_node is not None:
        titles = price_node.find_all(class_=re.compile("Components__PriceTitle"))
        amounts = price_node.find_all(class_=re.compile("Components__PriceAmount"))
        for title, amount in zip(titles, amounts):
            title_text = _normalize(title.get_text()) or ""
            classes = title.get("class", [])
            is_total = title_text.lower() == "total" or any(
                "StrongPriceTitle" in cls for cls in classes
            )
            if is_total:
                total_raw = _normalize(amount.get_text())
                break

    if total_raw is None:
        total_raw = summary_price
    return total_raw, _parse_money(total_raw)


def _error_text(wrapper) -> str | None:
    node = wrapper.find(attrs={"data-testid": DETAILS_ERROR_TESTID})
    if node is None:
        return None
    return _normalize(node.get_text()) or "Ride details failed"


def parse_rides(html: str) -> list[dict[str, Any]]:
    """Parse every ride card and return structured records."""
    soup = BeautifulSoup(html, "html.parser")

    cards = soup.select(f'[data-testid="{CARD_TESTID}"]')
    if not cards:
        cards = soup.select(f'div[class*="{CARD_CLASS}"]')
    if not cards:
        cards = soup.select(f'div[class*="{WRAPPER_CLASS}"]')

    records: list[dict[str, Any]] = []
    for card in cards:
        try:
            wrapper = card.find_parent("div", class_=re.compile(WRAPPER_CLASS)) or card
            details_container = _find_by_testid(wrapper, DETAILS_CONTAINER_TESTID)
            if details_container is None:
                details_container = _find_by_class(wrapper, DETAILS_CONTAINER_CLASS)
            info_node = (
                _find_by_testid(details_container, DETAILS_INFO_TESTID)
                if details_container is not None
                else None
            )
            error_node = _find_by_testid(wrapper, DETAILS_ERROR_TESTID)

            date_node = _find_by_testid(card, "core-ui-text") or card.find("h2")
            date_raw = _normalize(date_node.get_text()) if date_node else None
            summary = _parse_summary_details(card)
            bike_id, bike_type = _parse_bike(card)

            parse_errors: list[str] = []
            if not date_raw:
                parse_errors.append("Missing ride date")

            endpoints = {
                "start_station_raw": None,
                "start_time_raw": None,
                "end_station_raw": None,
                "end_time_raw": None,
            }
            price_total_raw = summary.get("Price")
            price_total = _parse_money(price_total_raw)

            price_items: list[dict[str, str | float | None]] = []
            has_parking_fee = False

            if error_node is not None:
                details_status = "error"
            elif info_node is not None:
                details_status = "complete"
                endpoints = _parse_route(info_node)
                price_total_raw, price_total = _parse_price(info_node, summary.get("Price"))
                price_items = _parse_price_items(info_node)
                has_parking_fee = _has_parking_fee(price_items)
                for field in (
                    "start_station_raw",
                    "start_time_raw",
                    "end_station_raw",
                    "end_time_raw",
                ):
                    if not endpoints[field]:
                        parse_errors.append(f"Missing {field.replace('_raw', '').replace('_', ' ')}")
            else:
                details_status = "collapsed"

            record = {
                "date_raw": date_raw,
                "price_summary_raw": summary.get("Price"),
                "start_time_summary_raw": summary.get("Start Time"),
                "duration_raw": summary.get("Duration"),
                "duration_minutes": _parse_duration(summary.get("Duration")),
                "price_total_raw": price_total_raw,
                "price_total": price_total,
                "price_items": price_items,
                "has_parking_fee": has_parking_fee,
                "bike_id": bike_id,
                "bike_type": bike_type,
                **endpoints,
                "details_status": details_status,
                "parse_error": "; ".join(parse_errors) if parse_errors else None,
                "raw_html": str(wrapper),
            }
            if details_status == "error":
                record["error_reason"] = _error_text(wrapper)
            elif details_status == "collapsed":
                record["error_reason"] = "Ride details collapsed or not expanded"
            elif parse_errors:
                record["error_reason"] = "; ".join(parse_errors)
            else:
                record["error_reason"] = None

            records.append(record)
        except Exception as exc:  # structured failure, never a crash
            records.append(
                {
                    "date_raw": None,
                    "price_summary_raw": None,
                    "start_time_summary_raw": None,
                    "duration_raw": None,
                    "duration_minutes": None,
                    "price_total_raw": None,
                    "price_total": None,
                    "price_items": [],
                    "has_parking_fee": False,
                    "bike_id": None,
                    "bike_type": None,
                    "start_station_raw": None,
                    "start_time_raw": None,
                    "end_station_raw": None,
                    "end_time_raw": None,
                    "details_status": "error",
                    "parse_error": f"Parse failure: {exc}",
                    "error_reason": f"Parse failure: {exc}",
                    "raw_html": str(card),
                }
            )
    return records


def parse_report(records: list[dict[str, Any]]) -> dict[str, int]:
    """Count parsed cards by details status."""
    return {
        "total": len(records),
        "complete": sum(1 for r in records if r["details_status"] == "complete"),
        "error": sum(1 for r in records if r["details_status"] == "error"),
        "collapsed": sum(1 for r in records if r["details_status"] == "collapsed"),
    }


def markup_signature(html: str) -> str:
    """Optional diagnostics: first wrapper/card class signature."""
    soup = BeautifulSoup(html, "html.parser")
    wrappers = soup.select(f'div[class*="{WRAPPER_CLASS}"]')
    cards = soup.select(f'[data-testid="{CARD_TESTID}"]')
    wrapper_classes = wrappers[0].get("class", []) if wrappers else []
    card_classes = cards[0].get("class", []) if cards else []
    return "|".join(wrapper_classes + card_classes) or "unknown"
