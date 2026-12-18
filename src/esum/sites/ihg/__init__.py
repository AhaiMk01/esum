"""IHG One Rewards: hotel search, award & cash rates, and date-range availability scan."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Literal

from esum import ArgumentError, Listing, Next, NoSuchItem, SiteRefused, Tier, Transport, action, site

from .parse import (
    apply_fx,
    date_range,
    format_cheapest_cash,
    merge_hotel_search,
    needs_fx,
    nights_between,
    normalize_hotel_code,
    parse_destination,
    parse_hotels,
    parse_stay_rates,
    parse_summary,
    pick_cheapest_cash,
    validate_query,
    validate_stay_params,
)

FORMAT = 1
EXTRAS = ()
PORTED_FROM = "xgoose skills/ihg-awards.xgs.js (github.com/xGoose-dev/xgoose)"

IHG_API_KEY = "se9ym5iAzaW8pxfBjkmgbuGjJcr3Pj6Y"
DEFAULT_RATE_PLANS = [{"internal": c} for c in ("IVAN1", "IVAN3", "IVAN5", "IVAN6", "IVAN7", "IVANI")]

HOTELS_GQL_QUERY = (
    "query GetHotelDetails($detailsInput:HotelArgs){"
    "getHotels(input:$detailsInput){"
    "hotelInfo{"
    "hotelCode "
    "address{street1 city state{name} country{name code}} "
    "distanceFrom{kilometers miles} "
    "brandInfo{brandCode brandName chainCode} "
    "profile{name averageReview totalReviews}"
    "}}}"
)

ihg = site(
    name="ihg",
    base_url="https://apis.ihg.com",
    transport=Transport.BROWSER_HTTP,
    label={
        "en": (
            "IHG One Rewards: search hotels by city/name, compare dated award & cash rates across "
            "a destination, inspect room-by-room points/cash pricing, and scan multi-date availability "
            "(anonymous, no login or browser needed)"
        ),
        "zh": (
            "洲际 IHG One Rewards：按城市/酒店名搜酒店代码、对比同城多家酒店积分与现金价、"
            "查单店各房型积分/现金明细、按日期范围扫描积分房（免登录、无需浏览器）"
        ),
    },
    headers={"Accept": "application/json"},
    extras={"browser_cookies": False, "min_interval": 0.4},
)


FX_URL = "https://api.exchangerate-api.com/v4/latest/USD"


def _fetch_fx_rates(ctx) -> dict[str, float]:
    try:
        data = ctx.http_for(Transport.DIRECT).get_json(FX_URL)
        rates = data.get("rates") if isinstance(data, dict) else None
        if isinstance(rates, dict):
            return {str(k).upper(): float(v) for k, v in rates.items() if isinstance(v, (int, float)) and v > 0}
    except Exception:
        pass
    return {}


def _ihg_headers(*, json_body: bool = True) -> dict[str, str]:
    headers = {
        "x-ihg-api-key": IHG_API_KEY,
        "ihg-language": "en-US",
        "Accept": "application/json, text/plain, */*",
        "origin": "https://www.ihg.com",
        "referer": "https://www.ihg.com/",
        "ihg-sessionid": str(uuid.uuid4()),
        "ihg-transactionid": str(uuid.uuid4()),
    }
    if json_body:
        headers["Content-Type"] = "application/json; charset=UTF-8"
    return headers


def _resolve_hotels(ctx, query: str, *, ref_date: str, size: int = 60) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    dest_resp = ctx.http.request(
        "GET",
        "/locations/v2/destinations",
        params={"ihg-language": "en-US", "destination": query, "chainCode": "6c"},
        headers=_ihg_headers(json_body=False),
    )
    dest = parse_destination(dest_resp.json())
    if not dest:
        raise NoSuchItem(f"no IHG destination matched {query!r}")

    gql_body = {
        "operationName": "GetHotelDetails",
        "variables": {
            "detailsInput": {
                "rebrandStartDate": ref_date,
                "destinationsSearchContext": dest["search_context"],
                "geoLocationDistance": {"distanceType": "STRAIGHT_LINE", "distanceUnit": "KM"},
                "size": size,
                "fallbackSearch": {"minHotels": 1, "maxRadius": 100, "incrementRadiusBy": 70},
                "sortBy": "DISTANCE",
            }
        },
        "query": HOTELS_GQL_QUERY,
    }
    resp = ctx.http.request("POST", "/graphql/v1/hotels", headers=_ihg_headers(), json=gql_body)
    payload = resp.json()
    if isinstance(payload, dict) and payload.get("errors") and not ((payload.get("data") or {}).get("getHotels")):
        err0 = payload["errors"][0] if isinstance(payload["errors"], list) and payload["errors"] else payload["errors"]
        msg = err0.get("message") if isinstance(err0, dict) else str(err0)
        raise SiteRefused(f"IHG directory GraphQL error: {msg}")
    return dest, parse_hotels(payload)


def _post_offers(
    ctx,
    *,
    fieldset: str,
    hotel_codes: list[str],
    checkin: str,
    checkout: str,
    adults: int,
    rooms: int,
    detailed: bool,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "hotelMnemonics": hotel_codes,
        "startDate": checkin,
        "endDate": checkout,
        "rates": {"ratePlanCodes": DEFAULT_RATE_PLANS},
        "products": [
            {
                "productCode": "SR",
                "startDate": checkin,
                "endDate": checkout,
                "quantity": rooms,
                "guestCounts": [{"otaCode": "AQC10", "count": adults}],
            }
        ],
    }
    if detailed:
        body["options"] = {
            "disabilityMode": "ACCESSIBLE_AND_NON_ACCESSIBLE",
            "returnAdditionalRatePlanDescriptions": True,
            "rateDetails": {"includePackageDetails": True, "returnDetailedTaxDescriptions": True},
        }
    else:
        body["options"] = {"summary": {"includeTaxDetails": True}}

    resp = ctx.http.request(
        "POST",
        "/availability/v3/hotels/offers",
        params={"fieldset": fieldset},
        headers=_ihg_headers(),
        json=body,
        check=False,
    )
    if resp.status == 400:
        try:
            err = resp.json()
        except Exception:
            err = {}
        errs = (err.get("errors") if isinstance(err, dict) else None) or []
        if any(e.get("code") == "CRS_50010" for e in errs if isinstance(e, dict)):
            raise NoSuchItem(f"invalid IHG hotel code(s): {', '.join(hotel_codes)}")
        raise resp.http_error()
    if not resp.ok:
        raise resp.http_error()
    return resp.json()


@action(ihg, tier=Tier.READ)
def hotels(
    ctx,
    query: str,
    brand: str | None = None,
    limit: int = 30,
):
    """Find IHG hotel codes (mnemonics) by city, destination, or hotel name.

    Args:
        query: City, destination, or hotel name (e.g. "Tokyo", "Shanghai", "InterContinental Paris").
        brand: Optional brand filter substring (e.g. "InterContinental", "Kimpton", "Indigo").
        limit: Max hotels to show (max 100).
    """
    query = validate_query(query)
    ref_date = (dt.date.today() + dt.timedelta(days=30)).isoformat()
    dest, rows = _resolve_hotels(ctx, query, ref_date=ref_date, size=max(limit, 60))
    if brand:
        needle = brand.lower()
        rows = [r for r in rows if needle in (r["brand"] or "").lower() or needle in (r["brand_code"] or "").lower()]
    total = len(rows)
    shown = rows[:limit]
    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": "<checkin>", "checkout": "<checkout>"},
             "check room-by-room points & cash rates for one hotel"),
        Next("calendar", {"hotel": "<code>", "start": "<start>", "end": "<end>"},
             "scan award availability across a date range"),
        Next("search", {"query": query, "checkin": "<checkin>", "checkout": "<checkout>"},
             "compare dated award prices across hotels in this destination"),
    ]
    if total > limit and limit < 100:
        next_steps.append(Next("hotels", {"limit": min(total, 100)}, f"show all {min(total, 100)} matched hotels"))
    if not shown and brand:
        next_steps.append(Next("hotels", {"brand": None}, "search without the brand filter", when_empty=True))
    return Listing(
        name="hotels",
        rows=shown,
        fields=("code", "name", "brand", "city", "rating"),
        about={"query": query, "destination": dest["label"]},
        total=total,
        empty=f"no IHG hotels found for {query!r}" + (f" with brand {brand!r}" if brand else ""),
        next=next_steps,
    )


@action(ihg, tier=Tier.READ)
def search(
    ctx,
    query: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    rooms: int = 1,
    brand: str | None = None,
    points_only: bool = False,
    max_points: int | None = None,
    sort: Literal["points", "cash", "cpp", "distance", "rating"] = "points",
    limit: int = 30,
):
    """Compare award points and cash prices across all IHG hotels in a destination for specific dates.

    Args:
        query: City or destination (e.g. "Tokyo", "New York", "Kyoto").
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of adults per room.
        rooms: Number of rooms.
        brand: Optional brand filter substring (e.g. "InterContinental", "Kimpton").
        points_only: Only show hotels with award nights available.
        max_points: Keep only hotels at or below this points-per-night cap.
        sort: Sort order: points (cheapest award first), cash, cpp (highest cpp first), distance, or rating.
        limit: Max hotels to show (max 100).
    """
    query = validate_query(query)
    validate_stay_params(adults=adults, rooms=rooms, max_points=max_points)
    nights = nights_between(checkin, checkout)
    dest, hotel_rows = _resolve_hotels(ctx, query, ref_date=checkin, size=max(limit, 50))
    if brand:
        needle = brand.lower()
        hotel_rows = [
            r for r in hotel_rows
            if needle in (r["brand"] or "").lower() or needle in (r["brand_code"] or "").lower()
        ]

    if sort == "distance":
        search_fields = ("code", "name", "distance_km", "points", "cash_usd", "cpp_usd", "status")
    elif sort == "rating":
        search_fields = ("code", "name", "rating", "points", "cash_usd", "cpp_usd", "status")
    else:
        search_fields = ("code", "name", "brand", "points", "cash_usd", "cpp_usd", "status")
    if not hotel_rows:
        return Listing(
            name="hotels",
            rows=[],
            fields=search_fields,
            about={"query": query, "destination": dest["label"], "checkin": checkin, "checkout": checkout, "nights": nights},
            total=0,
            empty=f"no IHG hotels matched {query!r}" + (f" with brand {brand!r}" if brand else ""),
            next=[Next("search", {"brand": None}, "search all brands in this destination", when_empty=True)] if brand else [],
        )

    # Batch availability calls in chunks of 50 mnemonics.
    summary_by_code: dict[str, dict[str, Any]] = {}
    codes = [r["code"] for r in hotel_rows]
    for i in range(0, len(codes), 50):
        chunk = codes[i : i + 50]
        raw = _post_offers(
            ctx,
            fieldset="summary,summary.rateRanges",
            hotel_codes=chunk,
            checkin=checkin,
            checkout=checkout,
            adults=adults,
            rooms=rooms,
            detailed=False,
        )
        summary_by_code.update(parse_summary(raw, nights=nights))

    merged = merge_hotel_search(hotel_rows, summary_by_code)
    if needs_fx(merged):
        apply_fx(merged, _fetch_fx_rates(ctx))

    if points_only:
        merged = [r for r in merged if r["points"] is not None]
    if max_points is not None:
        merged = [r for r in merged if r["points"] is not None and r["points"] <= max_points]

    if sort == "points":
        merged.sort(
            key=lambda r: (
                r["points"] is None,
                r["points"] if r["points"] is not None else 10**12,
                r["cash_usd"] if r["cash_usd"] is not None else 10**12,
            )
        )
    elif sort == "cash":
        currencies = {(r["currency"] or "").upper() for r in merged if r["cash"] is not None}
        all_local_same = (
            any(r["cash"] is not None and r["cash_usd"] is None for r in merged)
            and len(currencies) == 1
            and "" not in currencies
        )
        if all_local_same:
            merged.sort(
                key=lambda r: (
                    r["cash"] is None,
                    r["cash"] if r["cash"] is not None else 10**12,
                    r["points"] if r["points"] is not None else 10**12,
                )
            )
        else:
            merged.sort(
                key=lambda r: (
                    r["cash_usd"] is None,
                    r["cash_usd"] if r["cash_usd"] is not None else 10**12,
                    r["points"] if r["points"] is not None else 10**12,
                )
            )
    elif sort == "cpp":
        merged.sort(key=lambda r: (r["cpp_usd"] is None, -(r["cpp_usd"] if r["cpp_usd"] is not None else 0.0)))
    elif sort == "distance":
        merged.sort(key=lambda r: (r["distance_km"] is None, r["distance_km"] if r["distance_km"] is not None else 10**9))
    elif sort == "rating":
        merged.sort(key=lambda r: (r["rating"] is None, -(r["rating"] if r["rating"] is not None else 0.0)))

    with_pts = [r for r in merged if r["points"] is not None]
    cheapest_pts = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash, fx_missing = pick_cheapest_cash(merged)
    best_cpp = max((r for r in with_pts if r["cpp_usd"] is not None), key=lambda r: r["cpp_usd"], default=None)

    about: dict[str, Any] = {
        "destination": dest["label"],
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "with_points": len(with_pts),
    }
    if fx_missing:
        about["fx_unavailable"] = True
    if cheapest_pts:
        about["cheapest_points"] = f"{cheapest_pts['points']:,} pts/nt ({cheapest_pts['code']} {cheapest_pts['name']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])
    if best_cpp:
        about["best_cpp"] = f"{best_cpp['cpp_usd']} cpp ({best_cpp['code']}, {best_cpp['points']:,} pts vs ${best_cpp['cash_usd']})"

    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": checkin, "checkout": checkout, "adults": adults, "rooms": rooms},
             "see all room types, points & cash breakdown for a hotel"),
    ]
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": "<code>", "start": checkin, "end": checkout, "nights": nights, "adults": adults, "rooms": rooms},
                 "scan nearby dates for a hotel")
        )
    if len(merged) > limit and limit < 100:
        next_steps.append(Next("search", {"limit": min(len(merged), 100)}, f"show all {min(len(merged), 100)} matched hotels"))
    if not merged and (points_only or max_points is not None or brand):
        next_steps.append(Next("search", {"points_only": False, "max_points": None, "brand": None},
                               "show all hotels without filters", when_empty=True))

    return Listing(
        name="hotels",
        rows=merged[:limit],
        fields=search_fields,
        about=about,
        total=len(merged),
        empty=f"no IHG hotels in {dest['label']} for {checkin}..{checkout} matched active filters",
        next=next_steps,
    )


@action(ihg, tier=Tier.READ)
def rates(
    ctx,
    hotel: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    rooms: int = 1,
    points_only: bool = False,
    cash_only: bool = False,
    refundable_only: bool = False,
    max_points: int | None = None,
    max_cash: float | None = None,
    limit: int = 50,
):
    """Room-by-room award points and cash rates for one IHG hotel and stay window.

    Args:
        hotel: 5-letter IHG hotel mnemonic (e.g. "TYOHC", from `esum ihg hotels`).
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of adults per room.
        rooms: Number of rooms.
        points_only: Only show room types bookable with points.
        cash_only: Only show room types with a cash rate.
        refundable_only: Keep only rooms whose lowest cash rate is refundable.
        max_points: Maximum points per night.
        max_cash: Maximum nightly cash rate (in property currency).
        limit: Max room types to display (max 100).
    """
    validate_stay_params(adults=adults, rooms=rooms, max_points=max_points, max_cash=max_cash)
    code = normalize_hotel_code(hotel)
    nights = nights_between(checkin, checkout)
    raw = _post_offers(
        ctx,
        fieldset="rateDetails,rateDetails.policies,rateDetails.bonusRates,rateDetails.upsells,alternatePayments",
        hotel_codes=[code],
        checkin=checkin,
        checkout=checkout,
        adults=adults,
        rooms=rooms,
        detailed=True,
    )
    meta, rows = parse_stay_rates(raw, checkin=checkin, checkout=checkout, nights=nights)
    if needs_fx(rows):
        apply_fx(rows, _fetch_fx_rates(ctx))

    if points_only:
        rows = [r for r in rows if r["points"] is not None]
    if cash_only:
        rows = [r for r in rows if r["cash"] is not None]
    if refundable_only:
        rows = [r for r in rows if r["refundable"] is True]
    if max_points is not None:
        rows = [r for r in rows if r["points"] is not None and r["points"] <= max_points]
    if max_cash is not None:
        rows = [r for r in rows if r["cash"] is not None and r["cash"] <= max_cash]

    with_pts = [r for r in rows if r["points"] is not None]
    cheapest_pts = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash, fx_missing = pick_cheapest_cash(rows)

    about: dict[str, Any] = {
        "hotel": code,
        "brand_code": meta["brand_code"],
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "currency": meta["currency"],
        "award_rooms": len(with_pts),
    }
    if fx_missing:
        about["fx_unavailable"] = True
    if cheapest_pts:
        about["cheapest_points"] = f"{cheapest_pts['points']:,} pts/nt ({cheapest_pts['points_total']:,} total, {cheapest_pts['code']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])

    rate_fields = (
        ("code", "room", "points", "points_total", "cash_usd", "cpp_usd", "qty", "refundable")
        if nights > 1
        else ("code", "room", "points", "cash_usd", "cpp_usd", "qty", "refundable")
    )
    next_steps: list[Next] = []
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": code, "start": checkin, "end": checkout, "nights": nights, "adults": adults, "rooms": rooms},
                 "scan nearby check-in dates for this hotel")
        )
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("rates", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} rooms"))
    if not rows and (points_only or cash_only or refundable_only or max_points is not None or max_cash is not None):
        next_steps.append(
            Next("rates", {"points_only": False, "cash_only": False, "refundable_only": False,
                           "max_points": None, "max_cash": None},
                 "show all rooms without filters", when_empty=True)
        )

    return Listing(
        name="rooms",
        rows=rows[:limit],
        fields=rate_fields,
        about=about,
        total=len(rows),
        empty=f"no available rooms at {code} for {checkin}..{checkout} matching active filters",
        next=next_steps,
    )


@action(ihg, tier=Tier.READ)
def calendar(
    ctx,
    hotel: str,
    start: str,
    end: str,
    nights: int = 1,
    adults: int = 1,
    rooms: int = 1,
    points_only: bool = False,
    max_points: int | None = None,
    weekdays_only: bool = False,
    weekends_only: bool = False,
    limit: int = 31,
):
    """Scan award and cash availability across a range of check-in dates for one IHG hotel.

    Makes one lightweight summary call per check-in date (max 31 days per call).

    Args:
        hotel: 5-letter IHG hotel mnemonic (e.g. "TYOHC").
        start: First check-in date inclusive (YYYY-MM-DD).
        end: Last check-in date inclusive (YYYY-MM-DD).
        nights: Length of stay in nights per check-in date.
        adults: Number of adults per room.
        rooms: Number of rooms.
        points_only: Only list dates with award nights available.
        max_points: Only list dates at or below this points-per-night cap.
        weekdays_only: Keep only Sun-Thu check-ins (skip Fri/Sat nights).
        weekends_only: Keep only Fri/Sat check-in nights.
        limit: Max rows to display (max 31).
    """
    validate_stay_params(adults=adults, rooms=rooms, max_points=max_points)
    if nights < 1 or nights > 30:
        raise ArgumentError(
            f"--nights must be between 1 and 30 (got {nights})",
            help="Pass --nights between 1 and 30",
        )
    if weekdays_only and weekends_only:
        raise ArgumentError(
            "cannot set both --weekdays-only and --weekends-only",
            help="Pass only one of --weekdays-only or --weekends-only",
        )

    code = normalize_hotel_code(hotel)
    dates = date_range(start, end, max_days=31)
    rows: list[dict[str, Any]] = []
    currency: str | None = None
    scanned = 0

    for d in dates:
        dow = d.weekday()  # Mon=0 .. Fri=4, Sat=5, Sun=6
        is_weekend = dow in (4, 5)
        if weekdays_only and is_weekend:
            continue
        if weekends_only and not is_weekend:
            continue
        scanned += 1
        ci = d.isoformat()
        co = (d + dt.timedelta(days=nights)).isoformat()
        raw = _post_offers(
            ctx,
            fieldset="summary,summary.rateRanges",
            hotel_codes=[code],
            checkin=ci,
            checkout=co,
            adults=adults,
            rooms=rooms,
            detailed=False,
        )
        s = parse_summary(raw, nights=nights).get(code)
        if s and s["currency"] and not currency:
            currency = s["currency"]
        row = {
            "date": ci,
            "day": d.strftime("%a"),
            "checkout": co,
            "nights": nights,
            "status": s["status"] if s else "SOLD_OUT",
            "points": s["points"] if s else None,
            "points_total": s["points_total"] if s else None,
            "cash": s["cash"] if s else None,
            "cash_usd": s["cash_usd"] if s else None,
            "currency": s["currency"] if s else currency,
            "cpp_usd": s["cpp_usd"] if s else None,
        }
        if points_only and row["points"] is None:
            continue
        if max_points is not None and (row["points"] is None or row["points"] > max_points):
            continue
        rows.append(row)

    if needs_fx(rows):
        apply_fx(rows, _fetch_fx_rates(ctx))

    with_pts = [r for r in rows if r["points"] is not None]
    cheapest_pts = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash, fx_missing = pick_cheapest_cash(rows)

    about: dict[str, Any] = {
        "hotel": code,
        "range": f"{start}..{end}",
        "nights": nights,
        "scanned": scanned,
        "with_points": len(with_pts),
    }
    if fx_missing:
        about["fx_unavailable"] = True
    if cheapest_pts:
        tot_suffix = f" ({cheapest_pts['points_total']:,} total)" if nights > 1 else ""
        about["cheapest_points"] = f"{cheapest_pts['points']:,} pts/nt{tot_suffix} on {cheapest_pts['date']}"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["date"])

    cal_fields = (
        ("date", "day", "points", "points_total", "cash_usd", "cpp_usd", "status")
        if nights > 1
        else ("date", "day", "points", "cash_usd", "cpp_usd", "status")
    )
    next_steps = [
        Next("rates", {"hotel": code, "checkin": "<checkin>", "checkout": "<checkout>", "adults": adults, "rooms": rooms},
             "inspect all room types for one check-in date"),
    ]
    if len(rows) > limit and limit < 31:
        next_steps.append(Next("calendar", {"limit": min(len(rows), 31)}, f"show all {min(len(rows), 31)} dates"))
    if not rows and (points_only or max_points is not None or weekdays_only or weekends_only):
        next_steps.append(
            Next("calendar", {"points_only": False, "max_points": None, "weekdays_only": False, "weekends_only": False},
                 "show all dates without filters", when_empty=True)
        )

    return Listing(
        name="dates",
        rows=rows[:limit],
        fields=cal_fields,
        about=about,
        total=len(rows),
        empty=f"no matching dates at {code} in {start}..{end} ({scanned} scanned)",
        next=next_steps,
    )
