"""Pure parsers and helpers for the World of Hyatt site."""

from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any

from esum import ArgumentError, one_line

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SPIRIT_RE = re.compile(r"^[a-zA-Z0-9]{4,8}$")

CALENDAR_BUCKET_ALIASES: dict[str, tuple[str, ...]] = {
    "all": ("STANDARD_ROOM", "CLUB", "STANDARD_SUITE", "PREMIUM_SUITE"),
    "standard": ("STANDARD_ROOM",),
    "club": ("CLUB",),
    "suite": ("STANDARD_SUITE",),
    "premium-suite": ("PREMIUM_SUITE",),
}


def validate_stay_params(
    *,
    adults: int = 1,
    kids: int = 0,
    rooms: int = 1,
    max_points: int | None = None,
    max_cash: float | None = None,
) -> None:
    if adults < 1 or adults > 20:
        raise ArgumentError(
            f"--adults must be between 1 and 20 (got {adults})",
            help="Pass --adults between 1 and 20",
        )
    if kids < 0 or kids > 10:
        raise ArgumentError(
            f"--kids must be between 0 and 10 (got {kids})",
            help="Pass --kids between 0 and 10",
        )
    if rooms < 1 or rooms > 9:
        raise ArgumentError(
            f"--rooms must be between 1 and 9 (got {rooms})",
            help="Pass --rooms between 1 and 9",
        )
    if max_points is not None and max_points < 0:
        raise ArgumentError(
            f"--max-points must be >= 0 (got {max_points})",
            help="Pass a non-negative integer such as --max-points 35000",
        )
    if max_cash is not None and (not math.isfinite(max_cash) or max_cash < 0):
        raise ArgumentError(
            f"--max-cash must be a finite number >= 0 (got {max_cash})",
            help="Pass a non-negative finite number such as --max-cash 400",
        )


def apply_fx(rows: list[dict[str, Any]], fx_rates: dict[str, float] | None) -> None:
    """Backfill cash_usd (and award_cash_usd/cpp_usd when distinct) from local cash & currency."""
    if not fx_rates:
        return
    for r in rows:
        cur = r.get("currency")
        if "award_cash" in r:
            if r.get("cash_usd") is None and r.get("cash") is not None:
                cash_usd, _ = _cpp_usd(r["cash"], None, cur, fx_rates=fx_rates)
                r["cash_usd"] = cash_usd
            if r.get("award_cash_usd") is None and r.get("award_cash") is not None:
                aw_usd, aw_cpp = _cpp_usd(r["award_cash"], r.get("points"), cur, fx_rates=fx_rates)
                r["award_cash_usd"] = aw_usd
                if aw_cpp is not None:
                    r["cpp_usd"] = aw_cpp
        else:
            if r.get("cash_usd") is not None or r.get("cash") is None:
                continue
            cash_usd, cpp_usd = _cpp_usd(r["cash"], r.get("points"), cur, fx_rates=fx_rates)
            r["cash_usd"] = cash_usd
            if cpp_usd is not None:
                r["cpp_usd"] = cpp_usd


def needs_fx(rows: list[dict[str, Any]]) -> bool:
    for r in rows:
        cur = (r.get("currency") or "").upper()
        if cur in ("", "USD"):
            continue
        if r.get("cash") is not None and r.get("cash_usd") is None:
            return True
        if r.get("award_cash") is not None and r.get("award_cash_usd") is None:
            return True
    return False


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


def format_cheapest_cash(row: dict[str, Any], label: str) -> str:
    local = f"{row['cash']} {row.get('currency') or ''}".strip()
    if row.get("cash_usd") is not None and (row.get("currency") or "").upper() != "USD":
        return f"${row['cash_usd']}/nt ({local}, {label})"
    if row.get("cash_usd") is not None:
        return f"${row['cash_usd']}/nt ({label})"
    return f"{local}/nt ({label})"


def validate_query(query: str) -> str:
    cleaned = (query or "").strip()
    if not cleaned:
        raise ArgumentError(
            "--query must not be empty",
            help='Pass a city, country, or hotel name such as --query "Tokyo"',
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


def normalize_spirit_code(code: str) -> str:
    cleaned = code.strip().lower()
    if not SPIRIT_RE.match(cleaned):
        raise ArgumentError(
            f"invalid Hyatt spirit code: {code!r} (expected 5-char code like 'tyogh' or 'tyoph')",
            help='Run `esum hyatt hotels --query "<city or hotel>"` to find spirit codes',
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


def date_range(start: str, end: str, *, max_days: int = 92) -> list[dt.date]:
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


def _cpp_usd(
    cash: float | None,
    points: int | None,
    currency: str | None,
    fx_rates: dict[str, float] | None = None,
) -> tuple[float | None, float | None]:
    """Return (cash_usd, cpp_usd) using live USD->currency fx_rates when currency != USD."""
    if cash is None:
        return None, None
    cur = (currency or "").upper()
    cash_usd: float | None = None
    if cur == "USD":
        cash_usd = round(cash, 2)
    elif fx_rates and cur in fx_rates and fx_rates[cur] > 0:
        cash_usd = round(cash / fx_rates[cur], 2)
    if cash_usd is None or not points or points <= 0:
        return cash_usd, None
    return cash_usd, round(cash_usd * 100.0 / points, 2)


def _str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, dict):
        val = val.get("displayName") or val.get("label") or val.get("name") or val.get("key") or ""
    return one_line(str(val)).strip()


def _cat_int(val: Any) -> int | None:
    if isinstance(val, dict):
        val = val.get("key") or val.get("label")
    if val is None:
        return None
    m = re.search(r"\d+", str(val))
    return int(m.group(0)) if m else None


def parse_hotels_directory(
    data: dict[str, Any],
    *,
    query: str | None = None,
    brand: str | None = None,
    category: int | None = None,
) -> list[dict[str, Any]]:
    """Filter and normalize /explore-hotels/service/hotels directory."""
    if not isinstance(data, dict):
        return []
    q_tokens = [t for t in re.split(r"[\s,]+", (query or "").strip().lower()) if t]
    brand_needle = (brand or "").strip().lower()

    scored: list[tuple[int, dict[str, Any]]] = []
    for raw_code, h in data.items():
        if not isinstance(h, dict):
            continue
        code = str(h.get("spiritCode") or raw_code).lower()
        name = _str(h.get("name")) or code
        brand_obj = h.get("brand") or {}
        brand_label = _str(brand_obj)
        brand_key = str(brand_obj.get("key") or "").lower() if isinstance(brand_obj, dict) else brand_label.lower()
        cat_num = _cat_int(h.get("awardCategory"))
        cat_label = str(cat_num) if cat_num is not None else (_str(h.get("awardCategory")) or None)
        loc = h.get("location") or {}
        city = _str(loc.get("city"))
        state = _str(loc.get("stateProvince"))
        addr1 = _str(loc.get("addressLine1"))
        country_obj = loc.get("country") or {}
        country = _str(country_obj)
        country_code = str(country_obj.get("key") or "").upper() if isinstance(country_obj, dict) else None
        region = _str(loc.get("region"))
        open_status = _str(h.get("openStatus"))
        rating_obj = h.get("rating") or {}
        rating = _to_float(rating_obj.get("rating") if isinstance(rating_obj, dict) else rating_obj)

        if brand_needle and brand_needle not in brand_label.lower() and brand_needle not in brand_key:
            continue
        if category is not None and cat_num != category:
            continue

        rank = 0
        if q_tokens:
            primary_hay = " ".join([code, name, city, state, country]).lower()
            full_hay = " ".join([primary_hay, addr1, region, brand_label]).lower()
            if not all(tok in full_hay for tok in q_tokens):
                continue
            # Prefer exact code / city / hotel name matches over incidental address matches.
            q_full = (query or "").strip().lower()
            if code == q_full:
                rank = 0
            elif q_full in city.lower() or q_full in name.lower():
                rank = 1
            elif all(tok in primary_hay for tok in q_tokens):
                rank = 2
            else:
                rank = 3

        scored.append((
            rank,
            {
                "code": code,
                "name": name,
                "brand": brand_label,
                "category": cat_num if cat_num is not None else cat_label,
                "city": city,
                "state": state or None,
                "country": country,
                "country_code": country_code,
                "region": region or None,
                "rating": round(rating, 2) if rating is not None else None,
                "open_status": open_status or None,
                "url": h.get("url") or None,
            },
        ))

    scored.sort(key=lambda pair: (pair[0], pair[1]["name"].lower()))
    return [row for _, row in scored]


def _is_suite_upgrade_plan(plan: Any) -> bool:
    """Return True if a ratePlan requires a Suite Upgrade Award voucher (e.g. STEXLP)."""
    if not isinstance(plan, dict):
        return False
    flags = plan.get("rateFlags")
    if isinstance(flags, list) and any(str(f).upper() == "SUITE_UPGRADE" for f in flags):
        return True
    pid = str(plan.get("id") or plan.get("ratePlanCode") or "").upper()
    return pid.startswith("STEX")


def _extract_standalone_points(room: dict[str, Any]) -> tuple[int | None, str | None]:
    """Return (points_per_night, plan_code), ignoring voucher-only Suite Upgrade Award plans."""
    pts = _to_int(room.get("lowestPointValue"))
    plan_code = room.get("lowestPointRatePlanCode")
    if pts is None or pts <= 0:
        return None, None

    raw_plans = room.get("ratePlans")
    plans = [p for p in raw_plans if isinstance(p, dict)] if isinstance(raw_plans, list) else []
    code_upper = str(plan_code or "").upper()

    is_sua = code_upper.startswith("STEX")
    if not is_sua and code_upper and plans:
        for p in plans:
            pid = str(p.get("id") or p.get("ratePlanCode") or "").upper()
            if pid == code_upper and _is_suite_upgrade_plan(p):
                is_sua = True
                break
    if not is_sua:
        return pts, str(plan_code) if plan_code else None

    # Lowest advertised points plan requires a Suite Upgrade certificate; check if any
    # standalone points plan exists in ratePlans before discarding points for this room.
    best_pts: int | None = None
    best_code: str | None = None
    for p in plans:
        if _is_suite_upgrade_plan(p):
            continue
        p_pts = _to_int(p.get("points") if p.get("points") is not None else p.get("avgPoints"))
        if p_pts is not None and p_pts > 0 and (best_pts is None or p_pts < best_pts):
            best_pts = p_pts
            pid = p.get("id") or p.get("ratePlanCode")
            best_code = str(pid) if pid else None
    return best_pts, best_code


def parse_roomrates(
    data: dict[str, Any],
    nights: int = 1,
    *,
    fx_rates: dict[str, float] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse /shop/service/rooms/roomrates/{spiritCode} JSON into metadata + room rows."""
    if not isinstance(data, dict):
        return {"status": "sold_out", "currency": None, "response_info": None}, []

    response_info = data.get("responseInfo")
    raw_rooms = data.get("roomRates")
    room_list = list(raw_rooms.values()) if isinstance(raw_rooms, dict) else []
    if not room_list or response_info == "soldOutHotel":
        return {"status": "sold_out", "currency": None, "response_info": response_info}, []

    currency: str | None = None
    rows: list[dict[str, Any]] = []
    for r in room_list:
        if not isinstance(r, dict):
            continue
        cur = r.get("currencyCode") or None
        if cur and not currency:
            currency = cur
        pts, points_plan = _extract_standalone_points(r)
        cash = _to_float(r.get("lowestCashRate"))
        pub_cash = _to_float(r.get("lowestPublicRate"))
        cash_usd, cpp_usd = _cpp_usd(cash, pts, cur, fx_rates=fx_rates)
        rt = r.get("roomType") or {}
        title = one_line(rt.get("title") or r.get("roomTypeCode") or "")
        rows.append({
            "code": str(r.get("roomTypeCode") or ""),
            "room": title,
            "category": str(r.get("roomCategory") or ""),
            "points": pts,
            "points_total": pts * nights if pts is not None else None,
            "cash": round(cash, 2) if cash is not None else None,
            "cash_total": round(cash * nights, 2) if cash is not None else None,
            "cash_usd": cash_usd,
            "public_cash": round(pub_cash, 2) if pub_cash is not None else None,
            "currency": cur,
            "cpp_usd": cpp_usd,
            "qty": _to_int(r.get("roomQuantity")),
            "points_plan": points_plan,
            "cash_plan": r.get("lowestCashRatePlanCode"),
        })

    rows.sort(
        key=lambda r: (
            r["points"] is None,
            r["points"] if r["points"] is not None else 10**12,
            r["cash"] if r["cash"] is not None else 10**12,
        )
    )
    return {
        "status": "ok" if rows else "sold_out",
        "currency": currency,
        "response_info": response_info,
    }, rows


def _extract_bucket_points(entry: Any, nights: int = 1) -> tuple[int | None, int | None, str | None]:
    """Return (avg_per_night, total_points, points_level) for one avail/days room bucket.

    For multi-night stays (`los = nights`), Hyatt returns `pointsValue` as a per-night array
    of length `nights` (e.g. [55000, 65000, 65000]). If fewer than `nights` values are present,
    the stay is not bookable across all nights.
    """
    if not isinstance(entry, dict):
        return None, None, None
    vals = entry.get("pointsValue")
    avg_pts: int | None = None
    tot_pts: int | None = None
    if isinstance(vals, list):
        if len(vals) >= nights:
            window = [_to_int(v) for v in vals[:nights]]
            if all(n is not None and n > 0 for n in window):
                tot_pts = sum(n for n in window if n is not None)
                avg_pts = int(round(tot_pts / nights))
    elif vals is not None and nights == 1:
        v = _to_int(vals)
        if v is not None and v > 0:
            tot_pts = v
            avg_pts = v
    level = entry.get("pointsLevel")
    return avg_pts, tot_pts, str(level) if level else None


def parse_avail_days(
    days_map: dict[str, Any],
    dates: list[dt.date],
    *,
    nights: int = 1,
    room_type: str = "all",
) -> list[dict[str, Any]]:
    """Parse /explore-hotels/service/avail/days into per-date calendar rows."""
    allowed_buckets = CALENDAR_BUCKET_ALIASES.get(room_type, CALENDAR_BUCKET_ALIASES["all"])
    rows: list[dict[str, Any]] = []
    for d in dates:
        ds = d.isoformat()
        day_obj = days_map.get(ds) if isinstance(days_map, dict) else None
        day_obj = day_obj if isinstance(day_obj, dict) else {}

        std_avg, std_tot, std_lvl = _extract_bucket_points(day_obj.get("STANDARD_ROOM"), nights)
        club_avg, club_tot, club_lvl = _extract_bucket_points(day_obj.get("CLUB"), nights)
        suite_avg, suite_tot, suite_lvl = _extract_bucket_points(day_obj.get("STANDARD_SUITE"), nights)
        prem_avg, prem_tot, prem_lvl = _extract_bucket_points(day_obj.get("PREMIUM_SUITE"), nights)

        bucket_map = {
            "STANDARD_ROOM": (std_avg, std_tot, std_lvl),
            "CLUB": (club_avg, club_tot, club_lvl),
            "STANDARD_SUITE": (suite_avg, suite_tot, suite_lvl),
            "PREMIUM_SUITE": (prem_avg, prem_tot, prem_lvl),
        }
        chosen_avg: int | None = None
        chosen_tot: int | None = None
        chosen_bucket: str | None = None
        chosen_level: str | None = None
        for b in allowed_buckets:
            avg_p, tot_p, lvl = bucket_map[b]
            if avg_p is not None and (chosen_tot is None or (tot_p is not None and tot_p < chosen_tot)):
                chosen_avg = avg_p
                chosen_tot = tot_p
                chosen_bucket = b
                chosen_level = lvl

        level = chosen_level or std_lvl or club_lvl or suite_lvl or prem_lvl
        rows.append({
            "date": ds,
            "day": d.strftime("%a"),
            "checkout": (d + dt.timedelta(days=nights)).isoformat(),
            "nights": nights,
            "level": level,
            "points": chosen_avg,
            "points_total": chosen_tot,
            "best_type": chosen_bucket,
            "standard_pts": std_avg,
            "club_pts": club_avg,
            "suite_pts": suite_avg,
            "premium_suite_pts": prem_avg,
            "status": "AVAILABLE" if chosen_avg is not None else "SOLD_OUT",
        })
    return rows
