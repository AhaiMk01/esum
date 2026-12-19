"""World of Hyatt: hotel directory, dated award search, room rates, and native points calendar."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from esum import ArgumentError, HttpError, Listing, Next, NoSuchItem, Tier, Transport, action, site

from .parse import (
    apply_fx,
    date_range,
    format_cheapest_cash,
    needs_fx,
    nights_between,
    normalize_spirit_code,
    parse_avail_days,
    parse_hotels_directory,
    parse_roomrates,
    pick_cheapest_cash,
    validate_query,
    validate_stay_params,
)

FORMAT = 1
EXTRAS = ()
PORTED_FROM = "xgoose skills/hyatt-awards.xgs.js (github.com/xGoose-dev/xgoose)"

hyatt = site(
    name="hyatt",
    base_url="https://www.hyatt.com",
    transport=Transport.IN_PAGE,
    label={
        "en": (
            "World of Hyatt: search the global hotel directory for spirit codes and award categories, "
            "compare dated award & cash rates across a city, inspect room-by-room points/cash rates, "
            "and scan up to 3 months with Hyatt's native points calendar (anonymous, via browser)"
        ),
        "zh": (
            "凯悦 World of Hyatt：查全球酒店 spiritCode 与奖励等级、对比同城多家酒店积分与现金价、"
            "查单店各房型积分/现金明细、调用原生积分日历一次扫描数月（免登录、走 T3 浏览器）"
        ),
    },
    headers={"Accept": "application/json"},
    extras={
        "browser_home": "/en-US/explore-hotels",
        "min_interval": 1.0,
    },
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


def _fetch_directory(ctx) -> dict[str, Any]:
    data = ctx.http.get_json("/explore-hotels/service/hotels")
    if not isinstance(data, dict):
        raise RuntimeError("unexpected Hyatt hotel directory payload")
    return data


def _fetch_roomrates(
    ctx,
    *,
    code: str,
    checkin: str,
    checkout: str,
    adults: int,
    kids: int,
    rooms: int,
    mode: str = "points",
) -> dict[str, Any]:
    params = {
        "spiritCode": code,
        "rooms": rooms,
        "adults": adults,
        "kids": kids,
        "checkinDate": checkin,
        "checkoutDate": checkout,
        "accessibilityCheck": "false",
        "suiteUpgrade": "false",
        "rate": "Standard" if mode == "cash" else "Points",
    }
    if mode != "cash":
        params["rateFilter"] = "woh"
    resp = ctx.http.get(f"/shop/service/rooms/roomrates/{code}", params=params, check=False)
    if resp.status == 404:
        raise NoSuchItem(f"Hyatt property {code!r} not found")
    if not resp.ok:
        raise resp.http_error()
    return resp.json()


@action(hyatt, tier=Tier.READ)
def hotels(
    ctx,
    query: str,
    brand: str | None = None,
    category: int | None = None,
    limit: int = 30,
):
    """Search Hyatt's global hotel directory to find spirit codes and award categories.

    Args:
        query: City, country, or hotel name (e.g. "Tokyo", "Kyoto", "Park Hyatt").
        brand: Optional brand filter substring (e.g. "Park Hyatt", "Andaz", "Alila").
        category: Optional World of Hyatt award category (1-8).
        limit: Max hotels to show (max 100).
    """
    query = validate_query(query)
    if category is not None and not (1 <= category <= 8):
        raise ArgumentError(
            f"--category must be between 1 and 8 (got {category})",
            help="Pass --category between 1 and 8",
        )
    directory = _fetch_directory(ctx)
    rows = parse_hotels_directory(directory, query=query, brand=brand, category=category)
    next_steps = [
        Next("calendar", {"hotel": "<code>", "start": "<start>", "end": "<end>"},
             "scan native award points calendar for a hotel"),
        Next("rates", {"hotel": "<code>", "checkin": "<checkin>", "checkout": "<checkout>"},
             "check room-by-room points and cash rates"),
        Next("search", {"query": query, "checkin": "<checkin>", "checkout": "<checkout>"},
             "compare dated award availability across matching hotels"),
    ]
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("hotels", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} matched hotels"))
    if not rows and (brand or category is not None):
        next_steps.append(Next("hotels", {"brand": None, "category": None}, "search without brand/category filters", when_empty=True))
    return Listing(
        name="hotels",
        rows=rows[:limit],
        fields=("code", "name", "brand", "category", "city"),
        about={"query": query, "category": category or "all"},
        total=len(rows),
        empty=f"no Hyatt hotels matched {query!r}"
        + (f" (brand={brand!r})" if brand else "")
        + (f" (category={category})" if category is not None else ""),
        next=next_steps,
    )


@action(hyatt, tier=Tier.READ)
def search(
    ctx,
    query: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    kids: int = 0,
    rooms: int = 1,
    brand: str | None = None,
    category: int | None = None,
    points_only: bool = False,
    max_points: int | None = None,
    sort: Literal["points", "cash", "cpp", "category"] = "points",
    max_hotels: int = 12,
    limit: int = 30,
):
    """Compare award points and cash prices across Hyatt hotels in a city for specific dates.

    Finds matching hotels from the directory, then queries roomrates for up to `--max-hotels`
    properties (one request per hotel).

    Args:
        query: City or destination (e.g. "Tokyo", "Kyoto", "Paris").
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of adults.
        kids: Number of children.
        rooms: Number of rooms.
        brand: Optional brand filter substring.
        category: Optional World of Hyatt award category (1-8).
        points_only: Only show hotels with award rooms available.
        max_points: Maximum points per night.
        sort: Sort order: points, cash, cpp (highest cpp first), or category.
        max_hotels: Max matching hotels to fetch live rates for (max 25; each costs 1 request).
        limit: Max rows to display (max 50).
    """
    query = validate_query(query)
    validate_stay_params(adults=adults, kids=kids, rooms=rooms, max_points=max_points)
    if max_hotels < 1 or max_hotels > 25:
        raise ArgumentError(
            f"--max-hotels must be between 1 and 25 (got {max_hotels})",
            help="Pass --max-hotels between 1 and 25",
        )
    if category is not None and not (1 <= category <= 8):
        raise ArgumentError(
            f"--category must be between 1 and 8 (got {category})",
            help="Pass --category between 1 and 8",
        )

    nights = nights_between(checkin, checkout)
    directory = _fetch_directory(ctx)
    matched = parse_hotels_directory(directory, query=query, brand=brand, category=category)
    # Prefer currently open properties if status is present.
    open_matched = [h for h in matched if (h.get("open_status") or "").upper() != "COMING_SOON"]
    eligible = open_matched or matched
    candidates = eligible[:max_hotels]

    search_fields = ("code", "name", "category", "points", "cash_usd", "cpp_usd", "status")
    if not candidates:
        return Listing(
            name="hotels",
            rows=[],
            fields=search_fields,
            about={"query": query, "checkin": checkin, "checkout": checkout, "nights": nights},
            total=0,
            empty=f"no Hyatt hotels matched {query!r}"
            + (f" (brand={brand!r})" if brand else "")
            + (f" (category={category})" if category is not None else ""),
            next=[Next("search", {"brand": None, "category": None}, "search without brand/category filters", when_empty=True)]
            if (brand or category is not None)
            else [],
        )

    rows: list[dict[str, Any]] = []
    failed = 0
    last_err: Exception | None = None
    for h in candidates:
        code = h["code"]
        err_msg: str | None = None
        try:
            raw = _fetch_roomrates(
                ctx, code=code, checkin=checkin, checkout=checkout,
                adults=adults, kids=kids, rooms=rooms, mode="points",
            )
            meta, room_rows = parse_roomrates(raw, nights=nights)
            if (
                not room_rows
                and meta.get("response_info") != "soldOutHotel"
                and not points_only
                and max_points is None
            ):
                raw_cash = _fetch_roomrates(
                    ctx, code=code, checkin=checkin, checkout=checkout,
                    adults=adults, kids=kids, rooms=rooms, mode="cash",
                )
                meta_cash, room_rows_cash = parse_roomrates(raw_cash, nights=nights)
                if room_rows_cash:
                    meta, room_rows = meta_cash, room_rows_cash
        except (HttpError, NoSuchItem) as exc:
            # Never swallow bot challenges or rate-limit/WAF blocks.
            if type(exc).__name__ == "ChallengeError" or getattr(exc, "status", None) in (401, 403, 429):
                raise
            failed += 1
            last_err = exc
            err_msg = str(exc)
            meta, room_rows = {"status": "error", "currency": None}, []

        pts_rooms = [r for r in room_rows if r["points"] is not None]
        cash_rooms = [r for r in room_rows if r["cash"] is not None]
        best_pts = min(pts_rooms, key=lambda r: r["points"]) if pts_rooms else None
        best_cash = min(cash_rooms, key=lambda r: r["cash"]) if cash_rooms else None

        row = {
            "code": code,
            "name": h["name"],
            "brand": h["brand"],
            "category": h["category"],
            "city": h["city"],
            "points": best_pts["points"] if best_pts else None,
            "points_total": best_pts["points_total"] if best_pts else None,
            "award_room": best_pts["room"] if best_pts else None,
            "award_cash": best_pts["cash"] if best_pts else None,
            "award_cash_usd": best_pts["cash_usd"] if best_pts else None,
            "cash": best_cash["cash"] if best_cash else None,
            "cash_usd": best_cash["cash_usd"] if best_cash else None,
            "currency": meta["currency"],
            "cpp_usd": best_pts["cpp_usd"] if best_pts else None,
            "status": (
                "AVAILABLE"
                if best_pts
                else ("CASH_ONLY" if best_cash else ("ERROR" if meta["status"] == "error" else "SOLD_OUT"))
            ),
            "error": err_msg,
        }
        rows.append(row)

    if failed == len(candidates) and last_err is not None:
        raise last_err

    if needs_fx(rows):
        apply_fx(rows, _fetch_fx_rates(ctx))

    if points_only:
        rows = [r for r in rows if r["points"] is not None]
    if max_points is not None:
        rows = [r for r in rows if r["points"] is not None and r["points"] <= max_points]

    if sort == "points":
        rows.sort(
            key=lambda r: (
                r["points"] is None,
                r["points"] if r["points"] is not None else 10**12,
                r["cash_usd"] if r["cash_usd"] is not None else 10**12,
            )
        )
    elif sort == "cash":
        currencies = {(r["currency"] or "").upper() for r in rows if r["cash"] is not None}
        all_local_same = (
            any(r["cash"] is not None and r["cash_usd"] is None for r in rows)
            and len(currencies) == 1
            and "" not in currencies
        )
        if all_local_same:
            rows.sort(
                key=lambda r: (
                    r["cash"] is None,
                    r["cash"] if r["cash"] is not None else 10**12,
                    r["points"] if r["points"] is not None else 10**12,
                )
            )
        else:
            rows.sort(
                key=lambda r: (
                    r["cash_usd"] is None,
                    r["cash_usd"] if r["cash_usd"] is not None else 10**12,
                    r["points"] if r["points"] is not None else 10**12,
                )
            )
    elif sort == "cpp":
        rows.sort(key=lambda r: (r["cpp_usd"] is None, -(r["cpp_usd"] if r["cpp_usd"] is not None else 0.0)))
    elif sort == "category":
        rows.sort(key=lambda r: (not isinstance(r["category"], int), r["category"] if isinstance(r["category"], int) else 99))

    with_pts = [r for r in rows if r["points"] is not None]
    cheapest = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash, fx_missing = pick_cheapest_cash(rows)
    best_cpp = max((r for r in with_pts if r["cpp_usd"] is not None), key=lambda r: r["cpp_usd"], default=None)
    about: dict[str, Any] = {
        "query": query,
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "checked": len(candidates),
        "matched_total": len(matched),
        "with_points": len(with_pts),
    }
    if failed:
        about["errors"] = failed
    if fx_missing:
        about["fx_unavailable"] = True
    if cheapest:
        about["cheapest_points"] = f"{cheapest['points']:,} pts/nt ({cheapest['code']} {cheapest['name']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])
    if best_cpp:
        about["best_cpp"] = f"{best_cpp['cpp_usd']} cpp ({best_cpp['code']}, {best_cpp['points']:,} pts vs ${best_cpp['award_cash_usd']})"

    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": checkin, "checkout": checkout, "adults": adults, "kids": kids, "rooms": rooms},
             "inspect all room types & cash rates for one hotel"),
    ]
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": "<code>", "start": checkin, "end": checkout, "nights": nights, "adults": adults, "kids": kids, "rooms": rooms},
                 "scan the native points calendar for one hotel")
        )
    if len(eligible) > len(candidates) and max_hotels < 25:
        next_steps.append(
            Next("search", {"max_hotels": min(len(eligible), 25)},
                 f"check up to {min(len(eligible), 25)} matched hotels", when_empty=True)
        )
    if len(rows) > limit and limit < 50:
        next_steps.append(Next("search", {"limit": min(len(rows), 50)}, f"show all {min(len(rows), 50)} rows"))
    if not rows and (points_only or max_points is not None or brand or category is not None):
        next_steps.append(
            Next("search", {"points_only": False, "max_points": None, "brand": None, "category": None},
                 "show all hotels without filters", when_empty=True)
        )

    return Listing(
        name="hotels",
        rows=rows[:limit],
        fields=search_fields,
        about=about,
        total=len(rows),
        empty=f"no Hyatt hotels in {query!r} for {checkin}..{checkout} matched active filters",
        next=next_steps,
    )


@action(hyatt, tier=Tier.READ)
def rates(
    ctx,
    hotel: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    kids: int = 0,
    rooms: int = 1,
    mode: Literal["points", "cash"] = "points",
    room_category: str | None = None,
    points_only: bool = False,
    cash_only: bool = False,
    max_points: int | None = None,
    max_cash: float | None = None,
    limit: int = 50,
):
    """Room-by-room World of Hyatt award points and cash rates for one stay.

    Args:
        hotel: Hyatt spirit code (e.g. "tyogh", "tyoph", from `esum hyatt hotels`).
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of adults.
        kids: Number of children.
        rooms: Number of rooms.
        mode: Rate mode sent to Hyatt ("points" queries award rooms with rateFilter=woh and falls back to cash if no awards exist; "cash" queries all Standard cash room types).
        room_category: Optional roomCategory filter (e.g. "STANDARD", "PREMIUM").
        points_only: Only show room types bookable with points.
        cash_only: Only show room types with cash rates.
        max_points: Maximum points per night.
        max_cash: Maximum member cash rate per night (in property currency).
        limit: Max room types to display (max 100).
    """
    validate_stay_params(adults=adults, kids=kids, rooms=rooms, max_points=max_points, max_cash=max_cash)
    code = normalize_spirit_code(hotel)
    nights = nights_between(checkin, checkout)
    effective_mode = "cash" if cash_only and mode == "points" else mode
    raw = _fetch_roomrates(
        ctx, code=code, checkin=checkin, checkout=checkout,
        adults=adults, kids=kids, rooms=rooms, mode=effective_mode,
    )
    meta, rows = parse_roomrates(raw, nights=nights)
    fallback_used = False
    if (
        effective_mode == "points"
        and not rows
        and meta.get("response_info") != "soldOutHotel"
        and not points_only
        and max_points is None
    ):
        raw_cash = _fetch_roomrates(
            ctx, code=code, checkin=checkin, checkout=checkout,
            adults=adults, kids=kids, rooms=rooms, mode="cash",
        )
        meta_cash, rows_cash = parse_roomrates(raw_cash, nights=nights)
        if rows_cash:
            meta, rows = meta_cash, rows_cash
            fallback_used = True
    if needs_fx(rows):
        apply_fx(rows, _fetch_fx_rates(ctx))

    if room_category:
        needle = room_category.strip().upper()
        rows = [r for r in rows if r["category"].upper() == needle]
    if points_only:
        rows = [r for r in rows if r["points"] is not None]
    if cash_only:
        rows = [r for r in rows if r["cash"] is not None]
    if max_points is not None:
        rows = [r for r in rows if r["points"] is not None and r["points"] <= max_points]
    if max_cash is not None:
        rows = [r for r in rows if r["cash"] is not None and r["cash"] <= max_cash]

    with_pts = [r for r in rows if r["points"] is not None]
    cheapest_pts = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash, fx_missing = pick_cheapest_cash(rows)

    about: dict[str, Any] = {
        "hotel": code,
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "currency": meta["currency"],
        "award_rooms": len(with_pts),
    }
    if fx_missing:
        about["fx_unavailable"] = True
    if fallback_used:
        about["rate_mode"] = "cash_fallback"
    if cheapest_pts:
        about["cheapest_points"] = f"{cheapest_pts['points']:,} pts/nt ({cheapest_pts['points_total']:,} total, {cheapest_pts['code']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])

    rate_fields = (
        ("code", "room", "category", "points", "points_total", "cash_usd", "cpp_usd", "qty")
        if nights > 1
        else ("code", "room", "category", "points", "cash_usd", "cpp_usd", "qty")
    )
    next_steps: list[Next] = []
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": code, "start": checkin, "end": checkout, "nights": nights, "adults": adults, "kids": kids, "rooms": rooms},
                 "scan award calendar around these dates")
        )
    if effective_mode == "points" and not fallback_used and not cash_only:
        next_steps.append(
            Next("rates", {"mode": "cash"}, "show all cash room types (including non-award rooms)")
        )
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("rates", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} rooms"))
    if not rows and (room_category or points_only or cash_only or max_points is not None or max_cash is not None):
        next_steps.append(
            Next("rates", {"room_category": None, "points_only": False, "cash_only": False,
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


@action(hyatt, tier=Tier.READ)
def calendar(
    ctx,
    hotel: str,
    start: str,
    end: str,
    nights: int = 1,
    adults: int = 1,
    kids: int = 0,
    rooms: int = 1,
    room_type: Literal["all", "standard", "club", "suite", "premium-suite"] = "all",
    points_only: bool = False,
    max_points: int | None = None,
    weekdays_only: bool = False,
    weekends_only: bool = False,
    limit: int = 62,
):
    """Scan World of Hyatt's native points calendar across up to 92 days.

    Uses `/explore-hotels/service/avail/days` (one request per ~35-day window), returning
    OFF_PEAK / STANDARD / PEAK award pricing across Standard, Club, Standard Suite, and Premium Suite.

    Args:
        hotel: Hyatt spirit code (e.g. "tyogh", "tyoph").
        start: First check-in date inclusive (YYYY-MM-DD).
        end: Last check-in date inclusive (YYYY-MM-DD).
        nights: Length of stay in nights (`los`).
        adults: Number of adults.
        kids: Number of children.
        rooms: Number of rooms.
        room_type: Room tier to pick cheapest points from: all, standard, club, suite, or premium-suite.
        points_only: Only show dates with matching award availability.
        max_points: Only show dates at or below this points-per-night cap.
        weekdays_only: Keep only Sun-Thu check-ins (skip Fri/Sat).
        weekends_only: Keep only Fri/Sat check-ins.
        limit: Max dates to display (max 92).
    """
    validate_stay_params(adults=adults, kids=kids, rooms=rooms, max_points=max_points)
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

    code = normalize_spirit_code(hotel)
    dates = date_range(start, end, max_days=92)

    # Hyatt's avail/days endpoint returns ~35-day windows cleanly per request.
    merged_days: dict[str, Any] = {}
    idx = 0
    while idx < len(dates):
        chunk = dates[idx : idx + 35]
        params = {
            "spiritCode": code,
            "startDate": chunk[0].isoformat(),
            "endDate": chunk[-1].isoformat(),
            "roomCategory": "STANDARD_ROOM",
            "numAdults": adults,
            "numChildren": kids,
            "roomQuantity": rooms,
            "los": nights,
            "isMock": "false",
        }
        resp = ctx.http.get("/explore-hotels/service/avail/days", params=params, check=False)
        if resp.status == 404:
            raise NoSuchItem(f"Hyatt property {code!r} not found")
        if not resp.ok:
            raise resp.http_error()
        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("days"), dict):
            merged_days.update(payload["days"])
        idx += 35

    rows = parse_avail_days(merged_days, dates, nights=nights, room_type=room_type)
    if weekdays_only:
        rows = [r for r in rows if dt.date.fromisoformat(r["date"]).weekday() not in (4, 5)]
    elif weekends_only:
        rows = [r for r in rows if dt.date.fromisoformat(r["date"]).weekday() in (4, 5)]
    scanned = len(rows)
    if points_only:
        rows = [r for r in rows if r["points"] is not None]
    if max_points is not None:
        rows = [r for r in rows if r["points"] is not None and r["points"] <= max_points]

    avail = [r for r in rows if r["points"] is not None]
    cheapest = min(avail, key=lambda r: r["points"]) if avail else None
    about: dict[str, Any] = {
        "hotel": code,
        "range": f"{start}..{end}",
        "nights": nights,
        "room_type": room_type,
        "scanned": scanned,
        "available_days": len(avail),
    }
    if weekdays_only or weekends_only:
        about["fetched_days"] = len(dates)
    if cheapest:
        tot_suffix = f", {cheapest['points_total']:,} total" if nights > 1 else ""
        about["cheapest_points"] = f"{cheapest['points']:,} pts/nt ({cheapest['best_type']}{tot_suffix}) on {cheapest['date']}"

    if room_type == "all":
        cal_fields = (
            ("date", "day", "level", "points", "points_total", "standard_pts", "suite_pts", "status")
            if nights > 1
            else ("date", "day", "level", "points", "standard_pts", "club_pts", "suite_pts", "status")
        )
    else:
        cal_fields = (
            ("date", "day", "level", "points", "points_total", "status")
            if nights > 1
            else ("date", "day", "level", "points", "status")
        )

    next_steps = [
        Next("rates", {"hotel": code, "checkin": "<checkin>", "checkout": "<checkout>", "adults": adults, "kids": kids, "rooms": rooms},
             "inspect exact room types & cash rates for a date"),
    ]
    if len(rows) > limit and limit < 92:
        next_steps.append(Next("calendar", {"limit": min(len(rows), 92)}, f"show all {min(len(rows), 92)} dates"))
    if not rows and (points_only or max_points is not None or weekdays_only or weekends_only or room_type != "all"):
        next_steps.append(
            Next("calendar", {"room_type": "all", "points_only": False, "max_points": None,
                              "weekdays_only": False, "weekends_only": False},
                 "show all dates without filters", when_empty=True)
        )

    return Listing(
        name="dates",
        rows=rows[:limit],
        fields=cal_fields,
        about=about,
        total=len(rows),
        empty=f"no matching award dates at {code} in {start}..{end} (room_type={room_type})",
        next=next_steps,
    )
