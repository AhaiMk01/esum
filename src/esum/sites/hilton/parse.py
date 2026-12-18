"""Pure parsers and helpers for the Hilton Honors site."""

from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any

from esum import ArgumentError, one_line

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CTYHOCN_RE = re.compile(r"^[A-Za-z0-9]{5,7}$")


def validate_stay_params(
    *,
    adults: int = 1,
    children: int = 0,
    rooms: int = 1,
    max_points: int | None = None,
    max_cash_usd: float | None = None,
) -> None:
    if adults < 1 or adults > 20:
        raise ArgumentError(
            f"--adults must be between 1 and 20 (got {adults})",
            help="Pass --adults between 1 and 20",
        )
    if children < 0 or children > 10:
        raise ArgumentError(
            f"--children must be between 0 and 10 (got {children})",
            help="Pass --children between 0 and 10",
        )
    if rooms < 1 or rooms > 9:
        raise ArgumentError(
            f"--rooms must be between 1 and 9 (got {rooms})",
            help="Pass --rooms between 1 and 9",
        )
    if max_points is not None and max_points < 0:
        raise ArgumentError(
            f"--max-points must be >= 0 (got {max_points})",
            help="Pass a non-negative integer such as --max-points 95000",
        )
    if max_cash_usd is not None and (not math.isfinite(max_cash_usd) or max_cash_usd < 0):
        raise ArgumentError(
            f"--max-cash-usd must be a finite number >= 0 (got {max_cash_usd})",
            help="Pass a non-negative finite number such as --max-cash-usd 500",
        )


def format_cheapest_cash(row: dict[str, Any], label: str) -> str:
    cur = (row.get("currency") or "").upper()
    local = f"{row['cash']} {row.get('currency') or ''}".strip() if row.get("cash") is not None else ""
    if row.get("cash_usd") is not None and cur and cur != "USD" and local:
        return f"${row['cash_usd']}/nt ({local}, {label})"
    if row.get("cash_usd") is not None:
        return f"${row['cash_usd']}/nt ({label})"
    return f"{local}/nt ({label})"


def validate_query(query: str) -> str:
    cleaned = (query or "").strip()
    if not cleaned:
        raise ArgumentError(
            "--query must not be empty",
            help='Pass a city, destination, or hotel name such as --query "Tokyo, Japan"',
        )
    return cleaned


def parse_iso_date(value: str, label: str = "date") -> dt.date:
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ArgumentError(
            f"invalid --{label}: {value!r} (expected YYYY-MM-DD)",
            help=f"Pass --{label} in YYYY-MM-DD format (e.g. 2027-03-10)",
        )
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ArgumentError(
            f"invalid --{label}: {value!r} ({exc})",
            help=f"Pass a valid calendar date for --{label} in YYYY-MM-DD format",
        ) from exc


def normalize_ctyhocn(code: str) -> str:
    cleaned = code.strip().upper()
    if not CTYHOCN_RE.match(cleaned):
        raise ArgumentError(
            f"invalid Hilton ctyhocn code: {code!r} (expected 5-7 char code like 'TYOHITW')",
            help='Run `esum hilton hotels --query "<city or hotel>"` to find Hilton codes',
        )
    return cleaned


def nights_between(checkin: str, checkout: str) -> int:
    ci = parse_iso_date(checkin, "checkin")
    co = parse_iso_date(checkout, "checkout")
    nights = (co - ci).days
    if nights <= 0:
        raise ArgumentError(
            f"--checkout ({checkout}) must be after --checkin ({checkin})",
            help="Set --checkout to a date after --checkin",
        )
    return nights


def date_range(start: str, end: str, *, max_days: int = 31) -> list[dt.date]:
    s = parse_iso_date(start, "start")
    e = parse_iso_date(end, "end")
    if e < s:
        raise ArgumentError(
            f"--end ({end}) must be on or after --start ({start})",
            help="Set --end to a date on or after --start",
        )
    span = (e - s).days + 1
    if span > max_days:
        raise ArgumentError(
            f"date range {start}..{end} spans {span} days (max {max_days} days per call)",
            help=f"Split the scan into chunks of at most {max_days} days",
        )
    return [s + dt.timedelta(days=i) for i in range(span)]


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _to_int(val: Any) -> int | None:
    num = _to_float(val)
    return int(round(num)) if num is not None else None


def _cpp_usd(cash_usd: float | None, points: int | None) -> float | None:
    if cash_usd is None or not points or points <= 0:
        return None
    return round(cash_usd * 100.0 / points, 2)


def _extract_points(point_details: Any) -> tuple[int | None, str | None]:
    """Hilton's GraphQL returns pointDetails as a list (or occasionally a dict)."""
    if isinstance(point_details, list):
        candidates = [d for d in point_details if isinstance(d, dict) and d.get("pointsRate") is not None]
        if not candidates:
            return None, None
        best = min(candidates, key=lambda d: _to_int(d.get("pointsRate")) or 10**12)
        return _to_int(best.get("pointsRate")), best.get("pointsRateFmt")
    if isinstance(point_details, dict):
        return _to_int(point_details.get("pointsRate")), point_details.get("pointsRateFmt")
    return None, None


def parse_geocode_hotels(data: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse geocode_hotelSummaryOptions GraphQL response."""
    geo = (data.get("data") or {}).get("geocode") or {}
    match = geo.get("match") or {}
    dest_name = one_line(match.get("name") or "")
    opts = geo.get("hotelSummaryOptions") or {}
    brands_map = {
        str(b.get("code") or "").upper(): one_line(b.get("name") or "")
        for b in (opts.get("brands") or [])
        if isinstance(b, dict) and b.get("code")
    }
    raw_hotels = opts.get("hotels") or []
    rows: list[dict[str, Any]] = []
    for h in raw_hotels:
        if not isinstance(h, dict) or not h.get("ctyhocn"):
            continue
        code = str(h["ctyhocn"]).upper()
        bcode = str(h.get("brandCode") or "").upper()
        addr = h.get("address") or {}
        hh = ((h.get("leadRate") or {}).get("hhonors") or {})
        lead_pts = _to_int((hh.get("lead") or {}).get("dailyRmPointsRate"))
        min_pts = _to_int((hh.get("min") or {}).get("dailyRmPointsRate"))
        max_pts = _to_int((hh.get("max") or {}).get("dailyRmPointsRate"))
        ta = h.get("tripAdvisorLocationSummary") or {}
        gr = h.get("guestReviewsSummary") or {}
        rating = _to_float(ta.get("ratingFmt")) or _to_float((gr.get("overallRating") or {}).get("value"))
        reviews = _to_int(ta.get("numReviews")) or _to_int(gr.get("totalReviewCount"))
        dist = _to_float(h.get("distance"))
        disp = h.get("display") or {}
        rows.append({
            "code": code,
            "name": one_line(h.get("name") or code),
            "brand": brands_map.get(bcode) or bcode,
            "brand_code": bcode,
            "city": one_line(addr.get("city") or ""),
            "country": one_line(addr.get("country") or ""),
            "address": one_line(addr.get("addressLine1") or ""),
            "distance": round(dist, 2) if dist is not None else None,
            "distance_fmt": one_line(h.get("distanceFmt") or "") or None,
            "rating": round(rating, 2) if rating is not None else None,
            "reviews": reviews,
            "min_pts": min_pts,
            "lead_pts": lead_pts,
            "max_pts": max_pts,
            "open": disp.get("open") if isinstance(disp.get("open"), bool) else True,
        })
    return {"destination": dest_name}, rows


def parse_prop_avail(data: dict[str, Any], nights: int = 1) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse hotel_shopAvailOptions_shopPropAvail GraphQL response into metadata + room rows."""
    hotel = ((data.get("data") or {}).get("hotel") or {})
    sa = hotel.get("shopAvail") or {}
    if not sa:
        return {"status": "sold_out", "currency": None, "award_room_count": 0}, []

    currency = sa.get("currencyCode") or None
    status_code = sa.get("statusCode")
    special = (sa.get("summary") or {}).get("specialRates") or []
    award_count = next(
        (_to_int(s.get("roomCount")) for s in special if isinstance(s, dict) and s.get("specialRateType") == "hhonors"),
        None,
    )
    room_types = sa.get("roomTypes") or []
    if (status_code not in (None, 0)) or not room_types:
        return {"status": "sold_out", "currency": currency, "award_room_count": award_count or 0}, []

    rows: list[dict[str, Any]] = []
    for rt in room_types:
        if not isinstance(rt, dict):
            continue
        qb = rt.get("quickBookRate") or {}
        reds = rt.get("redemptionRoomRates") or []
        red0 = reds[0] if isinstance(reds, list) and reds else (reds if isinstance(reds, dict) else {})

        pts, pts_fmt = _extract_points(qb.get("pointDetails"))
        if pts is None:
            pts, pts_fmt = _extract_points(red0.get("pointDetails"))

        cash = _to_float(qb.get("rateAmount"))
        cash_usd = _to_float(qb.get("rateAmountUSD"))
        more = rt.get("moreRatesFromRate") or {}
        more_cash = _to_float(more.get("rateAmount"))
        more_usd = _to_float(more.get("rateAmountUSD"))

        # Pick local cash and USD from the same offer (quickBookRate preferred, else moreRatesFromRate).
        if cash is not None or cash_usd is not None:
            best_cash, best_usd = cash, cash_usd
        else:
            best_cash, best_usd = more_cash, more_usd
        if best_usd is None and best_cash is not None and (currency or "").upper() == "USD":
            best_usd = best_cash
        if best_cash is None and best_usd is not None and (currency or "").upper() == "USD":
            best_cash = best_usd
        qty = _to_int(more.get("numRoomsAvail"))
        if qty is None:
            qty = _to_int(qb.get("numRoomsAvail"))
        rp = qb.get("ratePlan") or {}
        red_plan = ((red0.get("pamEligibleRoomRate") or {}).get("ratePlan") or {})

        rows.append({
            "code": str(rt.get("roomTypeCode") or ""),
            "room": one_line(rt.get("roomTypeName") or rt.get("roomTypeCode") or ""),
            "suite": bool(rt.get("suite")),
            "executive": bool(rt.get("executive")),
            "beds": _to_int(rt.get("numBeds")),
            "qty": qty,
            "points": pts,
            "points_total": pts * nights if pts is not None else None,
            "cash": round(best_cash, 2) if best_cash is not None else None,
            "cash_usd": round(best_usd, 2) if best_usd is not None else None,
            "cash_after_tax": one_line(qb.get("amountAfterTaxFmt") or "") or None,
            "currency": currency,
            "cpp_usd": _cpp_usd(best_usd, pts),
            "rate_plan": qb.get("ratePlanCode"),
            "rate_plan_name": one_line(rp.get("ratePlanName") or "") or None,
            "redemption_type": red_plan.get("redemptionType") or rp.get("redemptionType"),
        })

    rows.sort(
        key=lambda r: (
            r["points"] is None,
            r["points"] if r["points"] is not None else 10**12,
            r["cash_usd"] if r["cash_usd"] is not None else 10**12,
        )
    )
    return {
        "status": "ok" if rows else "sold_out",
        "currency": currency,
        "award_room_count": award_count,
        "lowest_points_inc": _to_int(sa.get("lowestPointsInc")),
    }, rows
