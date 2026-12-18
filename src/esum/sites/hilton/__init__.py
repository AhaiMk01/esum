"""Hilton Honors: hotel search, dated award & cash rates, and date-range availability scan."""

from __future__ import annotations

import datetime as dt
import time
import uuid
from typing import Any, Literal

from esum import ArgumentError, HttpError, Listing, Next, NoSuchItem, SiteRefused, Tier, Transport, action, site

from .parse import (
    date_range,
    format_cheapest_cash,
    nights_between,
    normalize_ctyhocn,
    parse_geocode_hotels,
    parse_prop_avail,
    validate_query,
    validate_stay_params,
)

FORMAT = 1
EXTRAS = ()
PORTED_FROM = "xgoose skills/hilton-awards.xgs.js (github.com/xGoose-dev/xgoose)"

GEOCODE_OP = "geocode_hotelSummaryOptions"
GEOCODE_QUERY = """query geocode_hotelSummaryOptions($address: String, $distanceUnit: HotelDistanceUnit, $language: String!, $location: GeocodeCoordinateInput, $placeId: String, $queryLimit: Int!, $sessionToken: String) {
  geocode(language: $language, address: $address, location: $location, placeId: $placeId, sessionToken: $sessionToken) {
    match {
      id
      name
      type
      address { city country state postalCode }
    }
    hotelSummaryOptions(distanceUnit: $distanceUnit, sortBy: distance) {
      brands { code name }
      hotels(first: $queryLimit) {
        _id: ctyhocn
        brandCode
        ctyhocn
        distance
        distanceFmt
        name
        display { open openDate resEnabled }
        address { addressLine1 city country state }
        tripAdvisorLocationSummary { numReviews ratingFmt(decimal: 1) }
        guestReviewsSummary { totalReviewCount overallRating { value starRating } }
        leadRate {
          hhonors {
            lead {
              dailyRmPointsRate
              dailyRmPointsRateNumFmt: dailyRmPointsRateFmt(hint: number)
              ratePlan { ratePlanName }
            }
            max {
              rateAmount
              rateAmountFmt
              dailyRmPointsRate
              ratePlan { ratePlanCode }
            }
            min {
              rateAmount(decimal: 1)
              rateAmountFmt
              dailyRmPointsRate
              ratePlan { ratePlanCode }
            }
          }
        }
      }
    }
  }
}"""

PROP_AVAIL_OP = "hotel_shopAvailOptions_shopPropAvail"
PROP_AVAIL_QUERY = """query hotel_shopAvailOptions_shopPropAvail($arrivalDate: String!, $ctyhocn: String!, $departureDate: String!, $language: String!, $guestLocationCountry: String, $numAdults: Int!, $numChildren: Int!, $numRooms: Int!, $displayCurrency: String, $guestId: BigInt, $specialRates: ShopSpecialRateInput, $rateCategoryTokens: [String], $selectedRoomRateCodes: [ShopRoomRateCodeInput!], $ratePlanCodes: [String], $pnd: String, $offerId: BigInt, $cacheId: String!, $knownGuest: Boolean, $modifyingReservation: Boolean, $childAges: [Int], $adjoiningRoomStay: Boolean, $programAccountId: BigInt, $roomTypeSortInput: [ShopRoomTypeSortInput!], $includeCUCEligibility: Boolean) {
  hotel(ctyhocn: $ctyhocn, language: $language) {
    ctyhocn
    roomTypes(filter: {accommodationCode_in: ["STD", "EXEC", "STE", "ACCS"]}) {
      roomTypeCode
      adaAccessibleRoom
      numBeds
      roomTypeName
      roomTypeDesc
      roomOccupancy: maxOccupancy
      executive
      suite
      code: roomTypeCode
      name: roomTypeName
    }
    shopAvailOptions(input: {offerId: $offerId, pnd: $pnd}) {
      maxNumChildren
      altCorporateAccount { corporateId name }
      contentOffer { name }
    }
    shopAvail(
      cacheId: $cacheId
      input: {guestLocationCountry: $guestLocationCountry, arrivalDate: $arrivalDate, departureDate: $departureDate, displayCurrency: $displayCurrency, numAdults: $numAdults, numChildren: $numChildren, numRooms: $numRooms, guestId: $guestId, specialRates: $specialRates, rateCategoryTokens: $rateCategoryTokens, selectedRoomRateCodes: $selectedRoomRateCodes, ratePlanCodes: $ratePlanCodes, knownGuest: $knownGuest, modifyingReservation: $modifyingReservation, childAges: $childAges, adjoiningRoomStay: $adjoiningRoomStay, programAccountId: $programAccountId, includeCUCEligibility: $includeCUCEligibility, includeGuests: true}
    ) {
      statusCode
      summary {
        specialRates { specialRateType roomCount }
        requestedRates { ratePlanCode ratePlanName roomCount }
      }
      currencyCode
      roomTypes(sort: $roomTypeSortInput) {
        roomTypeCode
        adaAccessibleRoom
        numBeds
        roomTypeName
        roomOccupancy
        executive
        suite
        code: roomTypeCode
        name: roomTypeName
        quickBookRate {
          cashRatePlan
          roomTypeCode
          rateAmount
          numRoomsAvail
          rateAmountUSD: rateAmount(currencyCode: "USD")
          ratePlanCode
          rateAmountFmt(decimal: 0, strategy: ceiling)
          amountAfterTaxFmt(decimal: 0, strategy: ceiling)
          fullAmountAfterTax: amountAfterTaxFmt
          ratePlan {
            ratePlanName
            specialRateType
            hhonorsMembershipRequired
            redemptionType
          }
          pointDetails(perNight: true) {
            pointsRate
            pointsRateFmt
          }
        }
        moreRatesFromRate {
          roomTypeCode
          rateAmount
          numRoomsAvail
          rateAmountFmt(decimal: 0, strategy: ceiling)
          rateAmountUSD: rateAmount(currencyCode: "USD")
          amountAfterTaxFmt(decimal: 0, strategy: ceiling)
          ratePlanCode
        }
        redemptionRoomRates(first: 1) {
          rateChangeIndicator
          pointDetails(perNight: true) {
            pointsRate
            pointsRateFmt
          }
          sufficientPoints
          pamEligibleRoomRate {
            ratePlan {
              ratePlanCode
              rateCategoryToken
              redemptionType
            }
            roomTypeCode
            sufficientPoints
          }
        }
      }
      lowestPointsInc
    }
  }
}"""

hilton = site(
    name="hilton",
    base_url="https://www.hilton.com",
    transport=Transport.IN_PAGE,
    label={
        "en": (
            "Hilton Honors: search hotels by city/destination with indicative points ranges, "
            "compare dated award points & USD cash rates across a city, inspect room-by-room "
            "points/cash pricing with cpp, and scan multi-date availability (anonymous, via browser)"
        ),
        "zh": (
            "希尔顿 Hilton Honors：按城市/目的地搜酒店 ctyhocn 代码及参考积分区间、对比同城多家酒店"
            "实时积分与美元现金价、查单店各房型积分/现金/cpp、按日期范围扫描积分房（免登录、走 T3 浏览器）"
        ),
    },
    headers={"Accept": "*/*"},
    extras={
        "browser_home": "/en/",
        "min_interval": 0.8,
    },
)


def _resolve_path(obj: Any, path: tuple[str, ...]) -> Any:
    cur = obj
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _gql_post(
    ctx,
    *,
    app_name: str,
    op: str,
    query: str,
    variables: dict[str, Any],
    extra_params: dict[str, str] | None = None,
    expected_path: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    params = {"appName": app_name, "operationName": op, "bl": "en"}
    if extra_params:
        params.update(extra_params)
    resp = ctx.http.request(
        "POST",
        "/graphql/customer",
        params=params,
        json={"operationName": op, "query": query, "variables": variables},
        check=False,
    )
    if not resp.ok:
        try:
            err = resp.json()
            msg = ((err.get("errors") or [{}])[0]).get("message") or ""
            if resp.status == 403 and "Invalid operation" in msg:
                raise SiteRefused(f"Hilton GraphQL rejected operation {op}: {msg}")
        except SiteRefused:
            raise
        except Exception:
            pass
        raise resp.http_error()
    payload = resp.json()
    if not isinstance(payload, dict):
        raise HttpError(
            resp.status,
            getattr(resp, "url", None) or f"https://www.hilton.com/graphql/customer?operationName={op}",
            f"Hilton GraphQL returned non-object payload for {op}",
        )
    if payload.get("errors"):
        errs = payload["errors"]
        err0 = errs[0] if isinstance(errs, list) and errs else errs
        msg = (err0.get("message") or str(err0)) if isinstance(err0, dict) else str(err0)
        ext_code = str(((err0.get("extensions") or {}).get("code") or "")).upper() if isinstance(err0, dict) else ""
        if (
            ext_code in ("FORBIDDEN", "UNAUTHENTICATED")
            or any(tok in msg for tok in ("Invalid operation", "Unauthorized", "Forbidden", "Access Denied"))
        ):
            raise SiteRefused(f"Hilton GraphQL rejected operation {op}: {msg}")
        data_root = payload.get("data")
        target = _resolve_path(data_root, expected_path) if expected_path else data_root
        if not isinstance(target, (dict, list)):
            if ext_code == "NOT_FOUND" or "not found" in msg.lower():
                cty = (extra_params or {}).get("ctyhocn")
                label = f"Hilton property {cty!r}" if cty else f"Hilton resource in {op}"
                raise NoSuchItem(f"{label} not found")
            raise HttpError(
                resp.status,
                getattr(resp, "url", None) or f"https://www.hilton.com/graphql/customer?operationName={op}",
                f"Hilton GraphQL error in {op}: {msg}",
            )
    return payload


def _query_geocode(ctx, query: str, *, limit: int = 50) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = _gql_post(
        ctx,
        app_name="dx_shop_search_app",
        op=GEOCODE_OP,
        query=GEOCODE_QUERY,
        variables={
            "address": query,
            "language": "en",
            "placeId": None,
            "queryLimit": min(max(limit, 20), 100),
            "distanceUnit": "mi",
            "sessionToken": None,
        },
        expected_path=("geocode", "hotelSummaryOptions"),
    )
    meta, rows = parse_geocode_hotels(data)
    if not rows and not meta.get("destination"):
        raise NoSuchItem(f"no Hilton destination matched {query!r}")
    return meta, rows


def _query_prop_avail(
    ctx,
    *,
    ctyhocn: str,
    checkin: str,
    checkout: str,
    adults: int,
    children: int,
    rooms: int,
) -> dict[str, Any]:
    cache_id = f"esum-{uuid.uuid4().hex[:10]}{int(time.time())}"
    variables: dict[str, Any] = {
        "arrivalDate": checkin,
        "departureDate": checkout,
        "ctyhocn": ctyhocn,
        "language": "en",
        "guestLocationCountry": "US",
        "numAdults": adults,
        "numChildren": children,
        "numRooms": rooms,
        "displayCurrency": None,
        "guestId": None,
        "specialRates": {
            "aaa": False,
            "governmentMilitary": False,
            "hhonors": True,
            "lta": False,
            "pnd": "",
            "senior": False,
            "teamMember": False,
            "owner": False,
            "ownerHGV": False,
            "familyAndFriends": False,
            "travelAgent": False,
            "smb": False,
            "specialOffer": False,
            "specialOfferName": None,
        },
        "pnd": None,
        "cacheId": cache_id,
        "offerId": None,
        "knownGuest": False,
        "modifyingReservation": False,
        "childAges": None,
        "adjoiningRoomStay": False,
        "includeCUCEligibility": False,
        "roomTypeSortInput": [],
        "rateCategoryTokens": None,
        "selectedRoomRateCodes": None,
        "ratePlanCodes": None,
        "programAccountId": None,
    }
    return _gql_post(
        ctx,
        app_name="dx-res-ui",
        op=PROP_AVAIL_OP,
        query=PROP_AVAIL_QUERY,
        variables=variables,
        extra_params={"ctyhocn": ctyhocn},
        expected_path=("hotel", "shopAvail"),
    )


@action(hilton, tier=Tier.READ)
def hotels(
    ctx,
    query: str,
    brand: str | None = None,
    limit: int = 30,
):
    """Find Hilton hotel ctyhocn codes and indicative award points ranges near a destination.

    Args:
        query: City, destination, or hotel name (e.g. "Tokyo, Japan", "Kyoto", "Waldorf Astoria Osaka").
        brand: Optional brand filter substring or code (e.g. "Conrad", "Waldorf", "LXR", "SLH", "HI").
        limit: Max hotels to show (max 100).
    """
    query = validate_query(query)
    meta, rows = _query_geocode(ctx, query, limit=max(limit, 50))
    if brand:
        needle = brand.lower()
        rows = [
            r for r in rows
            if needle in (r["brand"] or "").lower()
            or needle in (r["brand_code"] or "").lower()
            or needle in (r["name"] or "").lower()
        ]
    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": "<checkin>", "checkout": "<checkout>"},
             "check room-by-room points, cash & cpp for one hotel"),
        Next("calendar", {"hotel": "<code>", "start": "<start>", "end": "<end>"},
             "scan award points across a date range"),
        Next("search", {"query": query, "checkin": "<checkin>", "checkout": "<checkout>"},
             "compare live dated award prices across hotels in this destination"),
    ]
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("hotels", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} hotels"))
    if not rows and brand:
        next_steps.append(Next("hotels", {"brand": None}, "show all brands in this destination", when_empty=True))

    return Listing(
        name="hotels",
        rows=rows[:limit],
        fields=("code", "name", "brand", "min_pts", "lead_pts", "rating"),
        about={"query": query, "destination": meta["destination"] or query},
        total=len(rows),
        empty=f"no Hilton hotels matched {query!r}" + (f" with brand {brand!r}" if brand else ""),
        next=next_steps,
    )


@action(hilton, tier=Tier.READ)
def search(
    ctx,
    query: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    children: int = 0,
    rooms: int = 1,
    brand: str | None = None,
    points_only: bool = False,
    max_points: int | None = None,
    sort: Literal["points", "cash", "cpp", "distance"] = "points",
    max_hotels: int = 12,
    limit: int = 30,
):
    """Compare live dated award points and USD cash prices across Hilton hotels in a destination.

    Resolves hotels with `geocode_hotelSummaryOptions`, then queries `shopPropAvail` for up to
    `--max-hotels` properties (1 request per hotel).

    Args:
        query: City or destination (e.g. "Tokyo, Japan", "Kyoto, Japan", "New York").
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of adults.
        children: Number of children.
        rooms: Number of rooms.
        brand: Optional brand filter substring.
        points_only: Only show hotels with award rooms available.
        max_points: Maximum points per night.
        sort: Sort order: points, cash, cpp (highest cpp first), or distance.
        max_hotels: Max matching hotels to fetch live rates for (max 25; each costs 1 request).
        limit: Max rows to display (max 50).
    """
    query = validate_query(query)
    validate_stay_params(adults=adults, children=children, rooms=rooms, max_points=max_points)
    if max_hotels < 1 or max_hotels > 25:
        raise ArgumentError(
            f"--max-hotels must be between 1 and 25 (got {max_hotels})",
            help="Pass --max-hotels between 1 and 25",
        )
    nights = nights_between(checkin, checkout)
    meta, matched = _query_geocode(ctx, query, limit=max(max_hotels, 40))
    if brand:
        needle = brand.lower()
        matched = [
            r for r in matched
            if needle in (r["brand"] or "").lower()
            or needle in (r["brand_code"] or "").lower()
            or needle in (r["name"] or "").lower()
        ]
    open_matched = [h for h in matched if h.get("open", True)]
    eligible = open_matched or matched
    candidates = eligible[:max_hotels]

    rows: list[dict[str, Any]] = []
    failed = 0
    last_err: Exception | None = None
    for h in candidates:
        code = h["code"]
        err_msg: str | None = None
        try:
            raw = _query_prop_avail(
                ctx, ctyhocn=code, checkin=checkin, checkout=checkout,
                adults=adults, children=children, rooms=rooms,
            )
            pmeta, room_rows = parse_prop_avail(raw, nights=nights)
        except (HttpError, NoSuchItem) as exc:
            if type(exc).__name__ == "ChallengeError" or getattr(exc, "status", None) in (401, 403, 429):
                raise
            failed += 1
            last_err = exc
            err_msg = str(exc)
            pmeta, room_rows = {"status": "error", "currency": None}, []

        pts_rooms = [r for r in room_rows if r["points"] is not None]
        usd_cash_rooms = [r for r in room_rows if r["cash_usd"] is not None]
        any_cash_rooms = usd_cash_rooms or [r for r in room_rows if r["cash"] is not None]
        best_pts = min(pts_rooms, key=lambda r: r["points"]) if pts_rooms else None
        best_cash = (
            min(usd_cash_rooms, key=lambda r: r["cash_usd"])
            if usd_cash_rooms
            else (min(any_cash_rooms, key=lambda r: r["cash"]) if any_cash_rooms else None)
        )

        row = {
            "code": code,
            "name": h["name"],
            "brand": h["brand"],
            "distance": h["distance"],
            "rating": h["rating"],
            "points": best_pts["points"] if best_pts else None,
            "points_total": best_pts["points_total"] if best_pts else None,
            "room": best_pts["room"] if best_pts else (best_cash["room"] if best_cash else None),
            "award_cash": best_pts["cash"] if best_pts else None,
            "award_cash_usd": best_pts["cash_usd"] if best_pts else None,
            "cash_usd": best_cash["cash_usd"] if best_cash else None,
            "cash": best_cash["cash"] if best_cash else None,
            "currency": pmeta["currency"],
            "cpp_usd": best_pts["cpp_usd"] if best_pts else None,
            "status": (
                "AVAILABLE"
                if best_pts
                else ("CASH_ONLY" if best_cash else ("ERROR" if pmeta["status"] == "error" else "SOLD_OUT"))
            ),
            "error": err_msg,
        }
        if points_only and row["points"] is None:
            continue
        if max_points is not None and (row["points"] is None or row["points"] > max_points):
            continue
        rows.append(row)

    if candidates and failed == len(candidates) and last_err is not None:
        raise last_err

    if sort == "points":
        rows.sort(
            key=lambda r: (
                r["points"] is None,
                r["points"] if r["points"] is not None else 10**12,
                r["cash_usd"] if r["cash_usd"] is not None else 10**12,
            )
        )
    elif sort == "cash":
        rows.sort(
            key=lambda r: (
                r["cash_usd"] is None,
                r["cash_usd"] if r["cash_usd"] is not None else 10**12,
                r["points"] if r["points"] is not None else 10**12,
            )
        )
    elif sort == "cpp":
        rows.sort(key=lambda r: (r["cpp_usd"] is None, -(r["cpp_usd"] if r["cpp_usd"] is not None else 0.0)))
    elif sort == "distance":
        rows.sort(key=lambda r: (r["distance"] is None, r["distance"] if r["distance"] is not None else 10**9))

    with_pts = [r for r in rows if r["points"] is not None]
    with_cash = [r for r in rows if r["cash_usd"] is not None]
    cheapest = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash = min(with_cash, key=lambda r: r["cash_usd"]) if with_cash else None
    best_cpp = max((r for r in with_pts if r["cpp_usd"] is not None), key=lambda r: r["cpp_usd"], default=None)

    about: dict[str, Any] = {
        "destination": meta["destination"] or query,
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "checked": len(candidates),
        "matched_total": len(matched),
        "with_points": len(with_pts),
    }
    if failed:
        about["errors"] = failed
    if cheapest:
        about["cheapest_points"] = f"{cheapest['points']:,} pts/nt ({cheapest['code']} {cheapest['name']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])
    if best_cpp:
        about["best_cpp"] = f"{best_cpp['cpp_usd']} cpp ({best_cpp['code']}, {best_cpp['points']:,} pts vs ${best_cpp['award_cash_usd']})"

    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": checkin, "checkout": checkout, "adults": adults, "children": children, "rooms": rooms},
             "see all room types, points & USD/local cash rates for one hotel"),
    ]
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": "<code>", "start": checkin, "end": checkout, "nights": nights, "adults": adults, "children": children, "rooms": rooms},
                 "scan nearby check-in dates for one hotel")
        )
    if len(eligible) > len(candidates) and max_hotels < 25:
        next_steps.append(
            Next("search", {"max_hotels": min(len(eligible), 25)},
                 f"check up to {min(len(eligible), 25)} matched hotels", when_empty=True)
        )
    if len(rows) > limit and limit < 50:
        next_steps.append(Next("search", {"limit": min(len(rows), 50)}, f"show all {min(len(rows), 50)} rows"))
    if not rows and (brand or points_only or max_points is not None):
        next_steps.append(
            Next("search", {"brand": None, "points_only": False, "max_points": None},
                 "show all hotels without filters", when_empty=True)
        )

    search_fields = (
        ("code", "name", "distance", "points", "cash_usd", "cpp_usd", "status")
        if sort == "distance"
        else ("code", "name", "brand", "points", "cash_usd", "cpp_usd", "status")
    )

    return Listing(
        name="hotels",
        rows=rows[:limit],
        fields=search_fields,
        about=about,
        total=len(rows),
        empty=f"no Hilton hotels in {meta['destination'] or query!r} for {checkin}..{checkout} matched active filters",
        next=next_steps,
    )


@action(hilton, tier=Tier.READ)
def rates(
    ctx,
    hotel: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    children: int = 0,
    rooms: int = 1,
    points_only: bool = False,
    cash_only: bool = False,
    suite_only: bool = False,
    exclude_suites: bool = False,
    executive_only: bool = False,
    max_points: int | None = None,
    max_cash_usd: float | None = None,
    limit: int = 50,
):
    """Room-by-room Hilton Honors award points, cash (local & USD), and cpp for one stay.

    Args:
        hotel: Hilton ctyhocn code (e.g. "TYOHITW", from `esum hilton hotels`).
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of adults.
        children: Number of children.
        rooms: Number of rooms.
        points_only: Only show room types with points pricing.
        cash_only: Only show room types with cash pricing.
        suite_only: Only show suites.
        exclude_suites: Exclude suites.
        executive_only: Only show executive rooms/lounges.
        max_points: Maximum points per night.
        max_cash_usd: Maximum nightly cash rate in USD.
        limit: Max room types to display (max 100).
    """
    validate_stay_params(adults=adults, children=children, rooms=rooms, max_points=max_points, max_cash_usd=max_cash_usd)
    if suite_only and exclude_suites:
        raise ArgumentError(
            "cannot set both --suite-only and --exclude-suites",
            help="Pass only one of --suite-only or --exclude-suites",
        )
    code = normalize_ctyhocn(hotel)
    nights = nights_between(checkin, checkout)
    raw = _query_prop_avail(
        ctx, ctyhocn=code, checkin=checkin, checkout=checkout,
        adults=adults, children=children, rooms=rooms,
    )
    meta, rows = parse_prop_avail(raw, nights=nights)

    if points_only:
        rows = [r for r in rows if r["points"] is not None]
    if cash_only:
        rows = [r for r in rows if r["cash"] is not None]
    if suite_only:
        rows = [r for r in rows if r["suite"]]
    if exclude_suites:
        rows = [r for r in rows if not r["suite"]]
    if executive_only:
        rows = [r for r in rows if r["executive"]]
    if max_points is not None:
        rows = [r for r in rows if r["points"] is not None and r["points"] <= max_points]
    if max_cash_usd is not None:
        rows = [r for r in rows if r["cash_usd"] is not None and r["cash_usd"] <= max_cash_usd]

    with_pts = [r for r in rows if r["points"] is not None]
    with_cash = [r for r in rows if r["cash_usd"] is not None]
    cheapest_pts = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash = min(with_cash, key=lambda r: r["cash_usd"]) if with_cash else None

    about: dict[str, Any] = {
        "hotel": code,
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "currency": meta["currency"],
        "award_rooms": len(with_pts),
    }
    if cheapest_pts:
        about["cheapest_points"] = f"{cheapest_pts['points']:,} pts/nt ({cheapest_pts['points_total']:,} total, {cheapest_pts['code']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])

    rate_fields = (
        ("code", "room", "points", "points_total", "cash_usd", "cpp_usd", "qty", "suite")
        if nights > 1
        else ("code", "room", "points", "cash_usd", "cpp_usd", "qty", "suite")
    )
    next_steps: list[Next] = []
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": code, "start": checkin, "end": checkout, "nights": nights, "adults": adults, "children": children, "rooms": rooms},
                 "scan nearby check-in dates for this hotel")
        )
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("rates", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} rooms"))
    if not rows and (
        points_only or cash_only or suite_only or exclude_suites or executive_only
        or max_points is not None or max_cash_usd is not None
    ):
        next_steps.append(
            Next("rates", {"points_only": False, "cash_only": False, "suite_only": False,
                           "exclude_suites": False, "executive_only": False,
                           "max_points": None, "max_cash_usd": None},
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


@action(hilton, tier=Tier.READ)
def calendar(
    ctx,
    hotel: str,
    start: str,
    end: str,
    nights: int = 1,
    adults: int = 1,
    children: int = 0,
    rooms: int = 1,
    points_only: bool = False,
    max_points: int | None = None,
    weekdays_only: bool = False,
    weekends_only: bool = False,
    limit: int = 31,
):
    """Scan award points and USD cash availability across a range of check-in dates for one Hilton hotel.

    Makes one `shopPropAvail` call per check-in date (max 31 days per call).

    Args:
        hotel: Hilton ctyhocn code (e.g. "TYOHITW").
        start: First check-in date inclusive (YYYY-MM-DD).
        end: Last check-in date inclusive (YYYY-MM-DD).
        nights: Length of stay in nights per check-in date.
        adults: Number of adults.
        children: Number of children.
        rooms: Number of rooms.
        points_only: Only list dates with award rooms available.
        max_points: Only list dates at or below this points-per-night cap.
        weekdays_only: Keep only Sun-Thu check-ins (skip Fri/Sat).
        weekends_only: Keep only Fri/Sat check-ins.
        limit: Max rows to display (max 31).
    """
    validate_stay_params(adults=adults, children=children, rooms=rooms, max_points=max_points)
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

    code = normalize_ctyhocn(hotel)
    dates = date_range(start, end, max_days=31)
    rows: list[dict[str, Any]] = []
    currency: str | None = None
    scanned = 0

    for d in dates:
        is_weekend = d.weekday() in (4, 5)
        if weekdays_only and is_weekend:
            continue
        if weekends_only and not is_weekend:
            continue
        scanned += 1
        ci = d.isoformat()
        co = (d + dt.timedelta(days=nights)).isoformat()
        raw = _query_prop_avail(
            ctx, ctyhocn=code, checkin=ci, checkout=co,
            adults=adults, children=children, rooms=rooms,
        )
        pmeta, room_rows = parse_prop_avail(raw, nights=nights)
        if pmeta["currency"] and not currency:
            currency = pmeta["currency"]
        pts_rooms = [r for r in room_rows if r["points"] is not None]
        cash_rooms = [r for r in room_rows if r["cash_usd"] is not None]
        best_pts = min(pts_rooms, key=lambda r: r["points"]) if pts_rooms else None
        best_cash = min(cash_rooms, key=lambda r: r["cash_usd"]) if cash_rooms else None

        row = {
            "date": ci,
            "day": d.strftime("%a"),
            "checkout": co,
            "nights": nights,
            "points": best_pts["points"] if best_pts else None,
            "points_total": best_pts["points_total"] if best_pts else None,
            "award_cash_usd": best_pts["cash_usd"] if best_pts else None,
            "cash_usd": best_cash["cash_usd"] if best_cash else None,
            "cash": best_cash["cash"] if best_cash else None,
            "currency": pmeta["currency"] or currency,
            "cpp_usd": best_pts["cpp_usd"] if best_pts else None,
            "qty": best_pts["qty"] if best_pts else (best_cash["qty"] if best_cash else None),
            "room": best_pts["room"] if best_pts else None,
            "status": "AVAILABLE" if best_pts else ("CASH_ONLY" if best_cash else "SOLD_OUT"),
        }
        if points_only and row["points"] is None:
            continue
        if max_points is not None and (row["points"] is None or row["points"] > max_points):
            continue
        rows.append(row)

    with_pts = [r for r in rows if r["points"] is not None]
    with_cash = [r for r in rows if r["cash_usd"] is not None]
    cheapest = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash = min(with_cash, key=lambda r: r["cash_usd"]) if with_cash else None
    about: dict[str, Any] = {
        "hotel": code,
        "range": f"{start}..{end}",
        "nights": nights,
        "scanned": scanned,
        "with_points": len(with_pts),
    }
    if cheapest:
        tot_suffix = f" ({cheapest['points_total']:,} total)" if nights > 1 else ""
        about["cheapest_points"] = f"{cheapest['points']:,} pts/nt{tot_suffix} on {cheapest['date']} ({cheapest['room']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["date"])

    cal_fields = (
        ("date", "day", "points", "points_total", "cash_usd", "cpp_usd", "status")
        if nights > 1
        else ("date", "day", "points", "cash_usd", "cpp_usd", "status")
    )
    next_steps = [
        Next("rates", {"hotel": code, "checkin": "<checkin>", "checkout": "<checkout>", "adults": adults, "children": children, "rooms": rooms},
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
        empty=f"no matching dates at {code} in {start}..{end} (scanned {scanned} check-in dates)",
        next=next_steps,
    )
