"""Pure parsers and helpers for the IHG One Rewards site."""

from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any

from esum import ArgumentError, one_line

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HOTEL_CODE_RE = re.compile(r"^[A-Za-z0-9]{4,7}$")

RATE_PLAN_CATEGORY: dict[str, str] = {
    "IGCOR": "cash",
    "IDAS1": "cash_advance",
    "IDME0": "cash_member",
    "IDME2": "cash_member_advance",
    "IGBBB": "cash_breakfast",
    "IKAS1": "cash_advance_breakfast",
    "IKME0": "cash_member_breakfast",
    "IKME2": "cash_member_advance_breakfast",
    "IKME3": "cash_bonus_pts",
    "IKME4": "cash_bonus_pts",
    "IKME6": "cash_bonus_pts",
    "IKME7": "cash_bonus_pts",
    "IKME8": "cash_bonus_pts",
    "IKME9": "cash_bonus_pts",
    "IKM5K": "cash_bonus_pts",
    "IKPCM": "cash_bonus_pts",
    "IKBB1": "cash_bonus_pts",
    "IBDNG": "cash_package",
    "IVANI": "points",
    "IVAN1": "points_member",
    "IVAN3": "points_member",
    "IVAN5": "points_member",
    "IVAN6": "points_member",
    "IVAN7": "points_member",
}


def categorize_rate_plan(code: str | None) -> str:
    if not code:
        return "unknown"
    if code in RATE_PLAN_CATEGORY:
        return RATE_PLAN_CATEGORY[code]
    if code.startswith("IVAN"):
        return "points_member"
    return "unknown"


def validate_stay_params(
    *,
    adults: int = 1,
    rooms: int = 1,
    max_points: int | None = None,
    max_cash: float | None = None,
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
            help="Pass a non-negative integer such as --max-points 60000",
        )
    if max_cash is not None and (not math.isfinite(max_cash) or max_cash < 0):
        raise ArgumentError(
            f"--max-cash must be a finite number >= 0 (got {max_cash})",
            help="Pass a non-negative finite number such as --max-cash 300",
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
    priced rows span multiple/unknown currencies, returns (None, True) rather than
    comparing incomparable raw numbers.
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


def apply_fx(rows: list[dict[str, Any]], fx_rates: dict[str, float] | None) -> None:
    """Backfill cash_usd and cpp_usd in place from each row's parsed cash & currency."""
    if not fx_rates:
        return
    for r in rows:
        if r.get("cash_usd") is not None or r.get("cash") is None:
            continue
        cash_usd, cpp_usd = _cpp_usd(r["cash"], r.get("points"), r.get("currency"), fx_rates=fx_rates)
        r["cash_usd"] = cash_usd
        if cpp_usd is not None:
            r["cpp_usd"] = cpp_usd


def needs_fx(rows: list[dict[str, Any]]) -> bool:
    return any(
        r.get("cash") is not None
        and r.get("cash_usd") is None
        and (r.get("currency") or "").upper() not in ("", "USD")
        for r in rows
    )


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


def normalize_hotel_code(code: str) -> str:
    cleaned = code.strip().upper()
    if not HOTEL_CODE_RE.match(cleaned):
        raise ArgumentError(
            f"invalid IHG hotel code: {code!r} (expected 5-letter mnemonic like 'TYOHC')",
            help='Run `esum ihg hotels --query "<city or hotel>"` to find hotel codes',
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


def _cpp_usd(
    cash: float | None,
    points: int | None,
    currency: str | None,
    fx_rates: dict[str, float] | None = None,
) -> tuple[float | None, float | None]:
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


def _format_hotel_name(brand_name: str | None, profile_name: str | None, code: str) -> str:
    brand = one_line(brand_name or "").strip()
    name = one_line(profile_name or "").strip()
    if brand and name:
        if name.lower().startswith(brand.lower()):
            return name
        return f"{brand} {name}"
    return name or brand or code


def parse_destination(data: Any) -> dict[str, Any] | None:
    """Pick the top destination match from /locations/v2/destinations."""
    if not isinstance(data, list) or not data:
        return None
    for item in data:
        if isinstance(item, dict) and item.get("searchContext"):
            return {
                "label": one_line(item.get("clarifiedLocation") or ""),
                "latitude": _to_float(item.get("latitude")),
                "longitude": _to_float(item.get("longitude")),
                "search_context": item["searchContext"],
                "radius_km": _to_float((item.get("searchRadius") or {}).get("distance")),
            }
    return None


def parse_hotels(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse /graphql/v1/hotels GetHotelDetails response into normalized hotel rows."""
    infos = ((data.get("data") or {}).get("getHotels") or {}).get("hotelInfo") or []
    rows: list[dict[str, Any]] = []
    for h in infos:
        if not isinstance(h, dict) or not h.get("hotelCode"):
            continue
        code = str(h["hotelCode"]).upper()
        brand_info = h.get("brandInfo") or {}
        brand_name = one_line(brand_info.get("brandName") or "")
        brand_code = one_line(brand_info.get("brandCode") or "")
        profile = h.get("profile") or {}
        name = _format_hotel_name(brand_name, profile.get("name"), code)
        addr = h.get("address") or {}
        city = one_line(addr.get("city") or "")
        country = one_line((addr.get("country") or {}).get("name") or "")
        country_code = one_line((addr.get("country") or {}).get("code") or "")
        street = one_line(addr.get("street1") or "")
        dist = h.get("distanceFrom") or {}
        dist_km = _to_float(dist.get("kilometers"))
        rating_raw = _to_float(profile.get("averageReview"))
        rating = round(rating_raw, 2) if rating_raw is not None else None
        reviews = _to_int(profile.get("totalReviews"))
        rows.append({
            "code": code,
            "name": name,
            "brand": brand_name or brand_code,
            "brand_code": brand_code,
            "city": city,
            "country": country,
            "country_code": country_code,
            "address": street,
            "distance_km": round(dist_km, 2) if dist_km is not None else None,
            "rating": rating,
            "reviews": reviews,
        })
    return rows


def parse_summary(
    data: dict[str, Any],
    nights: int = 1,
    *,
    fx_rates: dict[str, float] | None = None,
) -> dict[str, dict[str, Any]]:
    """Parse /availability/v3/hotels/offers?fieldset=summary,summary.rateRanges by hotelMnemonic."""
    out: dict[str, dict[str, Any]] = {}
    for h in data.get("hotels") or []:
        if not isinstance(h, dict) or not h.get("hotelMnemonic"):
            continue
        code = str(h["hotelMnemonic"]).upper()
        status = str(h.get("availabilityStatus") or "").upper()
        currency = h.get("propertyCurrency") or None
        pts_obj = h.get("lowestPointsOnlyCost") or {}
        # IHG summary lowestPointsOnlyCost.points is per-night average points for the stay.
        pts = _to_int(pts_obj.get("points"))
        pts_total = pts * nights if pts is not None else None
        cash_obj = h.get("lowestCashOnlyCost") or {}
        cash_after_tax = _to_float(cash_obj.get("amountAfterTax"))
        cash_base = _to_float(cash_obj.get("baseAmount"))
        cash = cash_after_tax if cash_after_tax is not None else cash_base
        cash_usd, cpp_usd = _cpp_usd(cash, pts, currency, fx_rates=fx_rates)
        out[code] = {
            "code": code,
            "status": status or ("OPEN" if (pts is not None or cash is not None) else "SOLD_OUT"),
            "reward_available": bool(h.get("rewardNightAvailable")) or (pts is not None),
            "points": pts,
            "points_total": pts_total,
            "cash": round(cash, 2) if cash is not None else None,
            "cash_base": round(cash_base, 2) if cash_base is not None else None,
            "cash_usd": cash_usd,
            "currency": currency,
            "cpp_usd": cpp_usd,
            "available_rooms": _to_int(cash_obj.get("numberOfAvailableProducts")),
        }
    return out


def merge_hotel_search(
    hotels: list[dict[str, Any]],
    summary_by_code: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Combine hotel metadata with dated award/cash summary."""
    rows: list[dict[str, Any]] = []
    for h in hotels:
        code = h["code"]
        s = summary_by_code.get(code)
        rows.append({
            **h,
            "status": s["status"] if s else "SOLD_OUT",
            "points": s["points"] if s else None,
            "points_total": s["points_total"] if s else None,
            "cash": s["cash"] if s else None,
            "cash_usd": s["cash_usd"] if s else None,
            "currency": s["currency"] if s else None,
            "cpp_usd": s["cpp_usd"] if s else None,
            "available_rooms": s["available_rooms"] if s else 0,
        })
    return rows


def parse_stay_rates(
    data: dict[str, Any],
    checkin: str,
    checkout: str,
    nights: int,
    *,
    fx_rates: dict[str, float] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse /availability/v3/hotels/offers?fieldset=rateDetails,... into metadata + room rows."""
    hotels = data.get("hotels") or []
    if not hotels or not isinstance(hotels[0], dict):
        return {
            "hotel": None,
            "brand_code": None,
            "currency": None,
            "nights": nights,
            "status": "sold_out",
        }, []

    hotel = hotels[0]
    code = str(hotel.get("hotelMnemonic") or "").upper()
    currency = hotel.get("propertyCurrency") or None
    brand_code = hotel.get("brandCode") or None

    room_defs: dict[str, dict[str, Any]] = {}
    for p in hotel.get("productDefinitions") or []:
        if not isinstance(p, dict) or not p.get("inventoryTypeCode"):
            continue
        rc = str(p["inventoryTypeCode"])
        desc = one_line(p.get("description") or "")
        prev = room_defs.get(rc)
        if prev and len(prev.get("description") or "") >= len(desc):
            continue
        room_defs[rc] = {
            "room": one_line(p.get("inventoryTypeName") or p.get("productName") or rc),
            "description": desc or None,
            "max_adults": _to_int(p.get("maxAdultOcc")),
            "premium": p.get("isPremium") if isinstance(p.get("isPremium"), bool) else None,
        }

    plan_names: dict[str, str] = {}
    for rp in hotel.get("ratePlanDefinitions") or []:
        if isinstance(rp, dict) and rp.get("code"):
            plan_names[str(rp["code"])] = one_line(rp.get("name") or str(rp["code"]))

    offers = (hotel.get("rateDetails") or {}).get("offers") or []
    offers_by_room: dict[str, list[dict[str, Any]]] = {}
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        uses = offer.get("productUses") or []
        if not uses or not isinstance(uses[0], dict):
            continue
        pu = uses[0]
        period = pu.get("period") or {}
        if period.get("start") != checkin or period.get("end") != checkout:
            continue
        avail = offer.get("availableStatus")
        if avail and avail != "AVAILABLE":
            continue
        rc = pu.get("inventoryTypeCode")
        if not rc:
            continue
        offers_by_room.setdefault(str(rc), []).append(offer)

    rows: list[dict[str, Any]] = []
    for rc, room_offers in offers_by_room.items():
        rdef = room_defs.get(rc, {})
        best_points: dict[str, Any] | None = None
        best_cash: dict[str, Any] | None = None
        points_cash_opts: list[tuple[int, float]] = []
        avail_qty: int | None = None

        for offer in room_offers:
            pu = (offer.get("productUses") or [{}])[0]
            q = _to_int(pu.get("numberOfAvailableProducts"))
            if q is not None and (avail_qty is None or q > avail_qty):
                avail_qty = q

            rp_code = str(offer.get("ratePlanCode") or "")
            cat = categorize_rate_plan(rp_code)
            avg_cash = _to_float(
                ((offer.get("totalRate") or {}).get("average") or {}).get("amountAfterTax")
            )
            if avg_cash is None:
                avg_cash = _to_float(
                    (((pu.get("rates") or {}).get("totalRate") or {}).get("average") or {}).get(
                        "amountAfterTax"
                    )
                )

            if cat in ("points", "points_member"):
                rn = offer.get("rewardNights") or {}
                po = rn.get("pointsOnly") or {}
                pts_avg = _to_int(po.get("averageDailyPoints"))
                pts_tot = _to_int(po.get("totalPoints"))
                if pts_avg is not None:
                    if best_points is None or pts_avg < best_points["points"]:
                        best_points = {
                            "points": pts_avg,
                            "points_total": pts_tot if pts_tot is not None else pts_avg * nights,
                            "points_plan": rp_code,
                            "award_taxes": round(avg_cash, 2) if avg_cash is not None else None,
                            "award_qty": q,
                        }
                for opt in (rn.get("pointsCash") or {}).get("options") or []:
                    if not isinstance(opt, dict):
                        continue
                    pc_pts = _to_int(opt.get("averageDailyPoints"))
                    pc_cash = _to_float(opt.get("averageDailyCash"))
                    if pc_pts is not None and pc_cash is not None:
                        points_cash_opts.append((pc_pts, pc_cash))
            else:
                if avg_cash is not None and (best_cash is None or avg_cash < best_cash["cash"]):
                    policies = offer.get("policies") or {}
                    ref = policies.get("isRefundable")
                    best_cash = {
                        "cash": round(avg_cash, 2),
                        "cash_total": round(avg_cash * nights, 2),
                        "rate_plan": rp_code,
                        "rate_plan_name": plan_names.get(rp_code, rp_code),
                        "rate_category": cat,
                        "refundable": ref if isinstance(ref, bool) else None,
                        "cash_qty": q,
                    }

        points_cash_opts.sort(key=lambda x: x[0])
        pc_str = (
            f"{points_cash_opts[0][0]:,}+${points_cash_opts[0][1]:g}"
            if points_cash_opts
            else None
        )
        pts_val = best_points["points"] if best_points else None
        cash_val = best_cash["cash"] if best_cash else None
        award_qty = best_points["award_qty"] if best_points else None
        cash_qty = best_cash["cash_qty"] if best_cash else None
        selected_qty = award_qty if award_qty is not None else (cash_qty if cash_qty is not None else avail_qty)
        cash_usd, cpp_usd = _cpp_usd(cash_val, pts_val, currency, fx_rates=fx_rates)
        rows.append({
            "code": rc,
            "room": rdef.get("room") or rc,
            "points": pts_val,
            "points_total": best_points["points_total"] if best_points else None,
            "cash": cash_val,
            "cash_total": best_cash["cash_total"] if best_cash else None,
            "cash_usd": cash_usd,
            "currency": currency,
            "cpp_usd": cpp_usd,
            "refundable": best_cash["refundable"] if best_cash else None,
            "rate_plan": best_cash["rate_plan"] if best_cash else None,
            "rate_plan_name": best_cash["rate_plan_name"] if best_cash else None,
            "rate_category": best_cash["rate_category"] if best_cash else None,
            "points_cash": pc_str,
            "premium": rdef.get("premium"),
            "max_adults": rdef.get("max_adults"),
            "qty": selected_qty,
            "award_qty": award_qty,
            "cash_qty": cash_qty,
            "room_max_qty": avail_qty,
        })

    rows.sort(
        key=lambda r: (
            r["points"] is None,
            r["points"] if r["points"] is not None else 10**12,
            r["cash"] if r["cash"] is not None else 10**12,
        )
    )
    meta = {
        "hotel": code,
        "brand_code": brand_code,
        "currency": currency,
        "nights": nights,
        "status": "ok" if rows else "sold_out",
    }
    return meta, rows
