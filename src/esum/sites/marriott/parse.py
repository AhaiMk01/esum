"""Pure parsers and helpers for the Marriott Bonvoy site."""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from typing import Any

from esum import ArgumentError, one_line

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MARSHA_RE = re.compile(r"^[A-Za-z0-9]{5,8}$")
NEXT_DATA_RE = re.compile(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.S | re.I)


def validate_stay_params(
    *,
    adults: int = 1,
    rooms: int = 1,
    max_points: int | None = None,
    max_cash_usd: float | None = None,
) -> None:
    if adults < 1 or adults > 20:
        raise ArgumentError(
            f"--adults must be between 1 and 20 (got {adults})",
            help="Pass --adults between 1 and 20",
        )
    if rooms < 1 or rooms > 9:
        raise ArgumentError(
            f"--rooms must be between 1 and 9 (got {rooms})",
            help="Pass --rooms between 1 and 9",
        )
    if max_points is not None and max_points < 0:
        raise ArgumentError(
            f"--max-points must be >= 0 (got {max_points})",
            help="Pass a non-negative integer such as --max-points 100000",
        )
    if max_cash_usd is not None and (not math.isfinite(max_cash_usd) or max_cash_usd < 0):
        raise ArgumentError(
            f"--max-cash-usd must be a finite number >= 0 (got {max_cash_usd})",
            help="Pass a non-negative finite number such as --max-cash-usd 500",
        )


def pick_cheapest_cash(
    rows: list[dict[str, Any]],
    *,
    cash_key: str = "cash",
    usd_key: str = "cash_usd",
    currency_key: str = "currency",
) -> tuple[dict[str, Any] | None, bool]:
    """Pick the lowest cash row only across comparable currencies.

    Returns (cheapest_row, fx_missing). If any priced row lacks USD conversion and
    priced rows span multiple/unknown currencies, returns (None, True).
    """
    with_cash = [r for r in rows if r.get(cash_key) is not None or r.get(usd_key) is not None]
    if not with_cash:
        return None, False
    missing_fx = any(r.get(cash_key) is not None and r.get(usd_key) is None for r in with_cash)
    if not missing_fx:
        with_usd = [r for r in with_cash if r.get(usd_key) is not None]
        return (min(with_usd, key=lambda r: r[usd_key]) if with_usd else None), False
    currencies = {(r.get(currency_key) or "").upper() for r in with_cash if r.get(cash_key) is not None}
    if len(currencies) == 1 and "" not in currencies:
        with_local = [r for r in with_cash if r.get(cash_key) is not None]
        return min(with_local, key=lambda r: r[cash_key]), True
    return None, True


def needs_fx(rows: list[dict[str, Any]]) -> bool:
    return any(
        r.get("cash") is not None
        and r.get("cash_usd") is None
        and (r.get("currency") or "").upper() not in ("", "USD")
        for r in rows
    )


def apply_fx(rows: list[dict[str, Any]], fx_rates: dict[str, float] | None) -> None:
    """Backfill cash_usd and cpp_usd in place from each row's parsed cash & currency."""
    if not fx_rates:
        return
    for r in rows:
        if r.get("cash_usd") is not None or r.get("cash") is None:
            continue
        cur = (r.get("currency") or "").upper()
        if cur == "USD":
            cash_usd = round(float(r["cash"]), 2)
        elif cur in fx_rates and fx_rates[cur] > 0:
            cash_usd = round(float(r["cash"]) / fx_rates[cur], 2)
        else:
            continue
        r["cash_usd"] = cash_usd
        cpp = _cpp_usd(cash_usd, r.get("points"))
        if cpp is not None:
            r["cpp_usd"] = cpp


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
            help='Pass a city, destination, or hotel name such as --query "Tokyo"',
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


def normalize_marsha(code: str) -> str:
    cleaned = code.strip().upper()
    if not MARSHA_RE.match(cleaned):
        raise ArgumentError(
            f"invalid Marriott MARSHA code: {code!r} (expected 5-letter code like 'TYOLC')",
            help='Run `esum marriott hotels --query "<city or hotel>"` to find MARSHA codes',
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


def _decode_money(m: Any) -> tuple[float | None, str | None]:
    if not isinstance(m, dict) or m.get("amount") is None:
        return None, None
    amt = _to_float(m.get("amount"))
    if amt is None:
        return None, None
    dp = m.get("decimalPoint")
    if dp is None:
        dp = m.get("valueDecimalPoint")
    dp_int = _to_int(dp) or 0
    val = amt / (10 ** dp_int) if dp_int else amt
    cur = m.get("currency")
    return round(val, 2), str(cur) if cur else None


def _cpp_usd(cash_usd: float | None, points: int | None) -> float | None:
    if cash_usd is None or not points or points <= 0:
        return None
    return round(cash_usd * 100.0 / points, 2)


def parse_operation_signatures(html: str) -> dict[str, str]:
    """Extract persisted-query SHA signatures from Marriott's __NEXT_DATA__ script."""
    m = NEXT_DATA_RE.search(html or "")
    if not m:
        return {}
    try:
        page = json.loads(m.group(1))
    except json.JSONDecodeError:
        return {}
    sigs = ((page.get("props") or {}).get("pageProps") or {}).get("operationSignatures") or []
    out: dict[str, str] = {}
    for item in sigs:
        if isinstance(item, dict) and item.get("operationName") and item.get("signature"):
            out[str(item["operationName"])] = str(item["signature"])
    return out


def parse_suggested_places(data: dict[str, Any]) -> list[dict[str, str]]:
    edges = (((data.get("data") or {}).get("suggestedPlaces") or {}).get("edges")) or []
    out: list[dict[str, str]] = []
    for edge in edges:
        node = (edge or {}).get("node") or {}
        if node.get("placeId"):
            out.append({
                "place_id": str(node["placeId"]),
                "description": one_line(node.get("description") or ""),
            })
    return out


def parse_suggested_place(data: dict[str, Any]) -> dict[str, str] | None:
    places = parse_suggested_places(data)
    return places[0] if places else None


def parse_place_details(data: dict[str, Any]) -> dict[str, Any] | None:
    d = (data.get("data") or {}).get("suggestedPlaceDetails") or {}
    loc = d.get("location") or {}
    lat = _to_float(loc.get("latitude"))
    lon = _to_float(loc.get("longitude"))
    if lat is None or lon is None:
        return None
    return {
        "label": one_line(loc.get("address") or d.get("description") or ""),
        "latitude": lat,
        "longitude": lon,
        "country": loc.get("country"),
    }


def parse_nondated_hotels(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse phoenixShopSearchPropertiesByGeoLocation response."""
    edges = (
        ((((data.get("data") or {}).get("search") or {}).get("properties") or {})
         .get("searchByGeolocation") or {})
        .get("edges")
        or []
    )
    rows: list[dict[str, Any]] = []
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        node = edge.get("node") or {}
        code = str(node.get("id") or "").upper()
        if not code:
            continue
        bi = node.get("basicInformation") or {}
        brand = bi.get("brand") or {}
        dist_m = _to_float(edge.get("distance"))
        reviews = node.get("reviews") or {}
        stars = _to_float((reviews.get("stars") or {}).get("count"))
        rev_count = _to_int((reviews.get("numberOfReviews") or {}).get("count"))
        rows.append({
            "code": code,
            "name": one_line(bi.get("name") or code),
            "brand": one_line(brand.get("name") or brand.get("id") or ""),
            "brand_id": str(brand.get("id") or ""),
            "currency": bi.get("currency"),
            "distance_km": round(dist_m / 1000.0, 2) if dist_m is not None else None,
            "rating": round(stars, 2) if stars is not None else None,
            "reviews": rev_count,
            "bookable": bi.get("bookable") if isinstance(bi.get("bookable"), bool) else True,
        })
    return rows


def _extract_dated_rates(
    rate_list: list[Any],
    nights: int,
    *,
    fx_rates: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Extract lowest points & cash rates from Marriott's lowestAvailableRates.rates[] list."""
    points_total: int | None = None
    cash_nightly: float | None = None
    cash_total: float | None = None
    currency: str | None = None

    for rt in rate_list or []:
        if not isinstance(rt, dict):
            continue
        st_code = (rt.get("status") or {}).get("code")
        if st_code and st_code != "AvailableForSale":
            continue
        rm = rt.get("rateModes") or {}
        pts_obj = rm.get("pointsPerUnit") or rm.get("pointsPerQuantity") or {}
        pts = _to_int(pts_obj.get("points"))
        if pts is not None and pts > 0:
            if points_total is None or pts < points_total:
                points_total = pts

        lar = rm.get("lowestAverageRate") or {}
        if isinstance(lar, dict) and lar:
            tot_val, tot_cur = _decode_money(lar.get("totalAmount"))
            base_val, base_cur = _decode_money(lar.get("amount"))
            val = tot_val if tot_val is not None else base_val
            cur = tot_cur or base_cur
            if val is not None:
                if cash_nightly is None or val < cash_nightly:
                    cash_nightly = val
                    currency = cur or currency
                    # For 1-night stays totalAmount == nightly after tax; for multi-night, scale if needed.
                    cash_total = round(val * nights, 2)

    pts_per_night = int(round(points_total / nights)) if points_total is not None else None
    cur_up = (currency or "").upper()
    cash_usd: float | None = None
    if cash_nightly is not None:
        if cur_up == "USD":
            cash_usd = round(cash_nightly, 2)
        elif fx_rates and cur_up in fx_rates and fx_rates[cur_up] > 0:
            cash_usd = round(cash_nightly / fx_rates[cur_up], 2)
    return {
        "points": pts_per_night,
        "points_total": points_total,
        "cash": cash_nightly,
        "cash_total": cash_total,
        "cash_usd": cash_usd,
        "currency": currency,
        "cpp_usd": _cpp_usd(cash_usd, pts_per_night),
    }


def parse_dated_search_edges(
    edges: list[Any],
    nights: int = 1,
    *,
    fx_rates: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Parse edges from searchByGeolocation or searchByPropertyIds."""
    rows: list[dict[str, Any]] = []
    for edge in edges or []:
        if not isinstance(edge, dict):
            continue
        node = edge.get("node") or {}
        prop = node.get("property") or {}
        code = str(prop.get("id") or "").upper()
        if not code:
            continue
        bi = prop.get("basicInformation") or {}
        brand = bi.get("brand") or {}
        dist_m = _to_float(node.get("distance"))
        reviews = prop.get("reviews") or {}
        stars = _to_float((reviews.get("stars") or {}).get("count"))
        rev_count = _to_int((reviews.get("numberOfReviews") or {}).get("count"))
        rates = _extract_dated_rates(node.get("rates") or [], nights=nights, fx_rates=fx_rates)
        status = (
            "AVAILABLE"
            if rates["points"] is not None
            else ("CASH_ONLY" if rates["cash"] is not None else "SOLD_OUT")
        )
        rows.append({
            "code": code,
            "name": one_line(bi.get("name") or code),
            "brand": one_line(brand.get("name") or brand.get("id") or ""),
            "brand_id": str(brand.get("id") or ""),
            "distance_km": round(dist_m / 1000.0, 2) if dist_m is not None else None,
            "rating": round(stars, 2) if stars is not None else None,
            "reviews": rev_count,
            "points": rates["points"],
            "points_total": rates["points_total"],
            "cash": rates["cash"],
            "cash_total": rates["cash_total"],
            "cash_usd": rates["cash_usd"],
            "currency": rates["currency"] or bi.get("currency"),
            "cpp_usd": rates["cpp_usd"],
            "status": status,
        })
    return rows


def parse_property_rooms(
    data: dict[str, Any],
    nights: int = 1,
    rooms: int = 1,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse phoenixShopSearchProductsByProperty into room-by-room award + cash rows.

    Returns per-room points (`points`, `points_total`) and per-room nightly cash (`cash`, `cash_usd`)
    so `cpp_usd` remains like-for-like even when `--rooms > 1`. Cash + Points hybrid offers are kept
    separate in `cash_plus_points` so they never overwrite pure-points redemptions.
    """
    edges = (((data.get("data") or {}).get("searchProductsByProperty") or {}).get("edges")) or []
    by_room: dict[str, dict[str, Any]] = {}
    currency_seen: str | None = None
    room_divisor = max(rooms, 1)

    for edge in edges:
        node = (edge or {}).get("node") or {}
        bi = node.get("basicInformation") or {}
        room_name = one_line(bi.get("name") or "")
        if not room_name:
            continue
        entry = by_room.setdefault(
            room_name,
            {
                "room": room_name,
                "points": None,
                "points_total": None,
                "points_saved": None,
                "award_type": None,
                "cash_plus_points": None,
                "cash": None,
                "cash_usd": None,
                "currency": None,
                "cpp_usd": None,
                "cash_plan": None,
            },
        )

        rates = node.get("rates") or {}
        rate_name = one_line(rates.get("name") or "")
        tp = ((node.get("totalPricing") or {}).get("rateAmountsByMode") or {})
        ppq = tp.get("pointsPerQuantity") or {}
        ppu = (rates.get("rateAmountsByMode") or {}).get("pointsPerUnit") or {}

        # Prefer per-unit (1-room) points; fall back to pointsPerQuantity divided by requested rooms.
        pts_total = _to_int(ppu.get("points"))
        pts_saved = _to_int(ppu.get("pointsSaved"))
        if not pts_total:
            for ra in rates.get("rateAmounts") or []:
                if not isinstance(ra, dict) or not ra.get("points"):
                    continue
                mode_code = (ra.get("rateMode") or {}).get("code")
                if mode_code == "points-per-unit":
                    pts_total = _to_int(ra.get("points"))
                    if pts_saved is None:
                        pts_saved = _to_int(ra.get("pointsSaved"))
                    break
        if not pts_total:
            raw_ppq = _to_int(ppq.get("points"))
            if raw_ppq and raw_ppq > 0:
                pts_total = int(round(raw_ppq / room_divisor))
        if pts_saved is None:
            raw_saved = _to_int(ppq.get("pointsSaved"))
            if raw_saved is not None:
                pts_saved = int(round(raw_saved / room_divisor))
        if not pts_total:
            for ra in rates.get("rateAmounts") or []:
                if isinstance(ra, dict) and ra.get("points"):
                    raw_pts = _to_int(ra.get("points"))
                    if raw_pts and raw_pts > 0:
                        mode_code = (ra.get("rateMode") or {}).get("code")
                        pts_total = (
                            int(round(raw_pts / room_divisor))
                            if mode_code == "points-per-quantity"
                            else raw_pts
                        )
                        break

        # Inspect nightly cash component on this offer as well (to detect Cash + Points hybrids).
        avg_obj = ((rates.get("rateAmountsByMode") or {}).get("averageNightlyRatePerUnit") or {})
        amt_vals = avg_obj.get("amount") or {}
        if not amt_vals:
            for ra in rates.get("rateAmounts") or []:
                if not isinstance(ra, dict):
                    continue
                mode_code = (ra.get("rateMode") or {}).get("code")
                if mode_code in ("average-nightly-rate-per-unit", "first-night-per-unit") and ra.get("amount"):
                    amt_vals = ra["amount"]
                    break
        orig_val, orig_cur = _decode_money(amt_vals.get("origin"))
        loc_val, loc_cur = _decode_money(amt_vals.get("locale"))
        if orig_cur and not currency_seen:
            currency_seen = orig_cur
        usd_val = loc_val if (loc_cur or "").upper() == "USD" else (orig_val if (orig_cur or "").upper() == "USD" else None)

        has_cash_copay = (orig_val is not None and orig_val > 0) or (usd_val is not None and usd_val > 0)
        is_cash_plus_points = bool(pts_total and pts_total > 0 and (has_cash_copay or "cash" in rate_name.lower()))

        if is_cash_plus_points:
            copay_str = f"${usd_val:g}" if usd_val is not None else (f"{orig_val:g} {orig_cur or ''}".strip() if orig_val is not None else "")
            label = f"{int(round(pts_total / nights)):,} pts/nt + {copay_str}".strip(" +")
            if entry["cash_plus_points"] is None:
                entry["cash_plus_points"] = label
        elif pts_total and pts_total > 0:
            if entry["points_total"] is None or pts_total < entry["points_total"]:
                entry["points_total"] = pts_total
                entry["points"] = int(round(pts_total / nights))
                entry["points_saved"] = pts_saved if pts_saved else 0
                entry["award_type"] = rate_name or "Redemption"
        else:
            if orig_val is not None:
                if entry["cash"] is None or orig_val < entry["cash"]:
                    entry["cash"] = orig_val
                    entry["currency"] = orig_cur
                    entry["cash_usd"] = usd_val
                    entry["cash_plan"] = rate_name or None
            elif usd_val is not None:
                if entry["cash_usd"] is None or usd_val < entry["cash_usd"]:
                    entry["cash_usd"] = usd_val
                    entry["cash"] = usd_val
                    entry["currency"] = "USD"
                    entry["cash_plan"] = rate_name or None

    rows = list(by_room.values())
    for r in rows:
        if r["currency"] is None and currency_seen:
            r["currency"] = currency_seen
        r["cpp_usd"] = _cpp_usd(r["cash_usd"], r["points"])

    rows.sort(
        key=lambda r: (
            r["points"] is None,
            r["points"] if r["points"] is not None else 10**12,
            r["cash_usd"] if r["cash_usd"] is not None else (r["cash"] if r["cash"] is not None else 10**12),
        )
    )
    return {"status": "ok" if rows else "sold_out", "currency": currency_seen}, rows
