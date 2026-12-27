"""Marriott Bonvoy: hotel lookup, city award search, room-by-room rates, and date-range scan."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from esum import ArgumentError, HttpError, Listing, Next, NoSuchItem, SiteRefused, Tier, Transport, action, site

from .parse import (
    apply_fx,
    date_range,
    format_cheapest_cash,
    needs_fx,
    nights_between,
    normalize_marsha,
    parse_dated_search_edges,
    parse_nondated_hotels,
    parse_place_details,
    parse_property_rooms,
    parse_suggested_places,
    pick_cheapest_cash,
    validate_query,
    validate_stay_params,
)

FORMAT = 1
EXTRAS = ()
PORTED_FROM = "xgoose skills/marriott-awards.xgs.js (github.com/xGoose-dev/xgoose)"

OP_PLACES = "phoenixShopSuggestedPlacesQuery"
OP_PLACE_DETAILS = "phoenixShopSuggestedPlacesDetailsQuery"
OP_NONDATED_GEO = "phoenixShopSearchPropertiesByGeoLocation"
OP_DATED_GEO = "phoenixShopDatedSearchByGeoQuery"
OP_DATED_IDS = "phoenixShopDatedSearchPropertiesInfoByIDs"
OP_PROP_ROOMS = "phoenixShopSearchProductsByProperty"

# Persisted-query SHA signatures from Marriott's __NEXT_DATA__.props.pageProps.operationSignatures.
# Refresh from /search/availabilityCalendar.mi?propertyCode=TYOLC if Marriott rotates a query hash.
OPERATION_SIGNATURES: dict[str, str] = {
    OP_PLACES: "70b3555c91797ca8945e4f4b1bdda42c3e37fa1f08fa99feafb73195702c1d34",
    OP_PLACE_DETAILS: "0b89c8ea7a6a6408eaee651983d6c7ee168670b727cc5beea980b2d2edfdbe2b",
    OP_NONDATED_GEO: "bea225a1df0a1546d3f0a18ac19b5f5cfe1b94fbead7cf0624e5d5dcef28419f",
    OP_DATED_GEO: "46b57113564cd372d3105f7f86be3efdb1549f31a86028977a9b46e251966acd",
    OP_DATED_IDS: "7ffa2c11e83eeecf903426455cb66fc43f87c882a93dab8dc89aeb54e9071cf2",
    OP_PROP_ROOMS: "62cdb3e29fa195a8b27b15618990b7d9721d1b65145715d8f30b8a34dff3eeb3",
}

marriott = site(
    name="marriott",
    base_url="https://www.marriott.com",
    transport=Transport.IN_PAGE,
    label={
        "en": (
            "Marriott Bonvoy: find MARSHA hotel codes by city, compare dated award points & cash "
            "rates across a destination, inspect room-by-room redemption/cash pricing with USD cpp, "
            "and scan multi-date availability (anonymous, via browser)"
        ),
        "zh": (
            "万豪 Marriott Bonvoy：按城市查酒店 MARSHA 代码、一次对比同城多家酒店实时积分与现金价、"
            "查单店各房型积分/升房积分/美元现金与 cpp、按日期范围扫描积分房（免登录、走 T3 浏览器）"
        ),
    },
    headers={"Accept": "*/*"},
    extras={
        # A missing page on purpose. A real one gives a new browser profile Akamai's check first, which
        # reloads the tab a second or two later and cuts off the call's requests. The "not found" page
        # isn't reloaded, and runs the script whose cookies the price requests need (robots.txt doesn't).
        "browser_home": "/no-such-page",
        "min_interval": 1.2,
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


def _resolve_path(obj: Any, path: tuple[str, ...]) -> Any:
    cur = obj
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _gql(
    ctx,
    op: str,
    variables: dict[str, Any],
    *,
    expected_path: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    sig = OPERATION_SIGNATURES.get(op)
    if not sig:
        raise SiteRefused(f"Marriott operationSignature missing for {op}")
    headers = {
        "application-name": "shop",
        "apollographql-client-name": "phoenix_shop",
        "apollographql-client-version": "v1",
        "Content-Type": "application/json",
        "graphql-operation-name": op,
        "graphql-operation-signature": sig,
        "graphql-require-safelisting": "true",
    }
    resp = ctx.http.request(
        "POST",
        f"/mi/query/{op}",
        headers=headers,
        json={"operationName": op, "variables": variables},
        check=False,
    )
    if resp.status == 403:
        text = resp.text()
        if "edgesuite.net" in text or "Access Denied" in text:
            raise SiteRefused(
                f"Marriott Akamai blocked {op} (HTTP 403); wait a moment or increase --min-interval"
            )
        raise resp.http_error()
    if not resp.ok:
        raise resp.http_error()
    data = resp.json()
    if not isinstance(data, dict):
        raise HttpError(
            resp.status,
            getattr(resp, "url", None) or f"https://www.marriott.com/mi/query/{op}",
            f"Marriott GraphQL returned non-object payload for {op}",
        )
    if data.get("errors"):
        errs = data["errors"]
        err0 = errs[0] if isinstance(errs, list) and errs else errs
        msg = (err0.get("message") or str(err0)) if isinstance(err0, dict) else str(err0)
        ext_code = str(((err0.get("extensions") or {}).get("code") or "")).upper() if isinstance(err0, dict) else ""
        if (
            ext_code in ("FORBIDDEN", "UNAUTHENTICATED", "PERSISTED_QUERY_NOT_FOUND")
            or any(
                tok in msg.lower()
                for tok in ("safelist", "signature", "persistedquery", "access denied", "unauthorized", "forbidden")
            )
        ):
            raise SiteRefused(f"Marriott GraphQL rejected {op}: {msg}")
        data_root = data.get("data")
        target = _resolve_path(data_root, expected_path) if expected_path else data_root
        err_list = errs if isinstance(errs, list) else [errs]
        has_not_found = any(
            isinstance(e, dict)
            and (
                str(((e.get("extensions") or {}).get("code") or "")).upper() == "NOT_FOUND"
                or (e.get("extensions") or {}).get("httpStatus") == 404
                or "resource not found" in str(e.get("message") or "").lower()
            )
            for e in err_list
        )
        target_empty = (
            not isinstance(target, (dict, list))
            or (isinstance(target, dict) and target.get("edges") == [])
            or target == []
        )
        if has_not_found and target_empty:
            prop_id = variables.get("id") or ((variables.get("search") or {}).get("propertyId"))
            label = f"Marriott property {prop_id!r}" if prop_id else f"Marriott resource in {op}"
            raise NoSuchItem(f"{label} not found")
        if not isinstance(target, (dict, list)):
            raise HttpError(
                resp.status,
                getattr(resp, "url", None) or f"https://www.marriott.com/mi/query/{op}",
                f"Marriott GraphQL error in {op}: {msg}",
            )
    return data


def _resolve_place(ctx, query: str) -> dict[str, Any]:
    r1 = _gql(ctx, OP_PLACES, {"query": query}, expected_path=("suggestedPlaces",))
    places = parse_suggested_places(r1)
    if not places:
        raise NoSuchItem(f"no Marriott destination matched {query!r}")
    for idx, place in enumerate(places[:5]):
        r2 = _gql(ctx, OP_PLACE_DETAILS, {"placeId": place["place_id"]}, expected_path=("suggestedPlaceDetails",))
        details = parse_place_details(r2)
        if details:
            if not details["label"]:
                details["label"] = place["description"]
            elif idx > 0 and places[0]["description"] and places[0]["description"].lower() not in details["label"].lower():
                details["label"] = f"{places[0]['description']} ({details['label']})"
            return details
    raise NoSuchItem(f"could not resolve coordinates for {places[0]['description']!r}")


def _fetch_paginated_geo(
    ctx,
    *,
    op: str,
    search_payload: dict[str, Any],
    connection_path: tuple[str, ...],
    page_size: int,
    max_pages: int,
    edge_id_fn,
) -> tuple[list[Any], int | None, int]:
    """Follow Marriott's pageInfo.nextOffset up to max_pages, deduplicating by property ID."""
    all_edges: list[Any] = []
    seen_ids: set[str] = set()
    api_total: int | None = None
    offset = 0
    pages = 0

    while pages < max_pages:
        raw = _gql(
            ctx,
            op,
            {"search": search_payload, "limit": page_size, "offset": offset},
            expected_path=connection_path,
        )
        conn: Any = raw.get("data") or {}
        for key in connection_path:
            conn = (conn or {}).get(key) if isinstance(conn, dict) else None
        if not isinstance(conn, dict):
            break
        if api_total is None and isinstance(conn.get("total"), int):
            api_total = conn["total"]
        page_edges = conn.get("edges") or []
        pages += 1
        added = 0
        for edge in page_edges:
            eid = edge_id_fn(edge)
            if eid:
                if eid in seen_ids:
                    continue
                seen_ids.add(eid)
            all_edges.append(edge)
            added += 1
        page_info = conn.get("pageInfo") or {}
        has_next = bool(page_info.get("hasNextPage"))
        next_offset = page_info.get("nextOffset")
        if (
            not page_edges
            or added == 0
            or not has_next
            or not isinstance(next_offset, int)
            or next_offset <= offset
        ):
            break
        if api_total is not None and len(all_edges) >= api_total:
            break
        offset = next_offset

    return all_edges, api_total, pages


@action(marriott, tier=Tier.READ)
def hotels(
    ctx,
    query: str,
    brand: str | None = None,
    distance_km: int = 40,
    max_pages: int = 3,
    limit: int = 30,
):
    """Find Marriott Bonvoy MARSHA hotel codes near a city or destination.

    Follows Marriott's pagination up to `--max-pages` (each page fetches up to 60 hotels).

    Args:
        query: City, destination, or area name (e.g. "Tokyo", "Kyoto", "Shanghai").
        brand: Optional brand filter substring (e.g. "Ritz-Carlton", "EDITION", "Westin", "W ").
        distance_km: Search radius in kilometers (default 40).
        max_pages: Max API pages to scan (1-5, default 3).
        limit: Max hotels to show (max 100).
    """
    query = validate_query(query)
    if distance_km < 1 or distance_km > 200:
        raise ArgumentError(
            f"--distance-km must be between 1 and 200 (got {distance_km})",
            help="Pass --distance-km between 1 and 200",
        )
    if max_pages < 1 or max_pages > 5:
        raise ArgumentError(
            f"--max-pages must be between 1 and 5 (got {max_pages})",
            help="Pass --max-pages between 1 and 5",
        )
    place = _resolve_place(ctx, query)
    all_edges, api_total, _ = _fetch_paginated_geo(
        ctx,
        op=OP_NONDATED_GEO,
        search_payload={
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "distance": distance_km * 1000,
        },
        connection_path=("search", "properties", "searchByGeolocation"),
        page_size=60,
        max_pages=max_pages,
        edge_id_fn=lambda e: str(((e or {}).get("node") or {}).get("id") or "").upper(),
    )
    all_rows = parse_nondated_hotels({"data": {"search": {"properties": {"searchByGeolocation": {"edges": all_edges}}}}})
    rows = all_rows
    if brand:
        needle = brand.lower()
        rows = [
            r for r in rows
            if needle in (r["brand"] or "").lower()
            or needle in (r["brand_id"] or "").lower()
            or needle in (r["name"] or "").lower()
        ]
    partial_scan = api_total is not None and len(all_rows) < api_total
    about: dict[str, Any] = {
        "query": query,
        "destination": place["label"],
        "scanned": len(all_rows),
    }
    if api_total is not None:
        about["api_total"] = api_total
    if partial_scan:
        about["partial_scan"] = True

    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": "<checkin>", "checkout": "<checkout>"},
             "check room-by-room redemption points & cash rates"),
        Next("calendar", {"hotel": "<code>", "start": "<start>", "end": "<end>"},
             "scan award points across a date range"),
        Next("search", {"query": query, "checkin": "<checkin>", "checkout": "<checkout>"},
             "compare dated award prices across hotels in this destination"),
    ]
    if partial_scan and max_pages < 5:
        next_steps.append(
            Next("hotels", {"max_pages": 5}, f"scan more pages ({len(all_rows)} of {api_total} properties checked)", when_empty=True)
        )
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("hotels", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} hotels"))
    if not rows and brand:
        next_steps.append(Next("hotels", {"brand": None}, "show all brands near this destination", when_empty=True))

    empty_msg = f"no Marriott hotels found near {query!r}" + (f" with brand {brand!r}" if brand else "")
    if partial_scan:
        empty_msg += f" (scanned first {len(all_rows)} of {api_total} properties)"

    return Listing(
        name="hotels",
        rows=rows[:limit],
        fields=("code", "name", "brand", "distance_km", "rating"),
        about=about,
        total=len(rows),
        empty=empty_msg,
        next=next_steps,
    )


@action(marriott, tier=Tier.READ)
def search(
    ctx,
    query: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    rooms: int = 1,
    brand: str | None = None,
    distance_km: int = 40,
    points_only: bool = False,
    max_points: int | None = None,
    sort: Literal["points", "cash", "cpp", "distance", "rating"] = "points",
    max_pages: int = 3,
    limit: int = 30,
):
    """Compare dated Marriott Bonvoy award points and cash prices across a destination.

    Follows Marriott's pagination up to `--max-pages` (each page fetches up to 60 properties).

    Args:
        query: City or destination (e.g. "Tokyo", "Kyoto", "New York").
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of guests per room.
        rooms: Number of rooms.
        brand: Optional brand filter substring (e.g. "Ritz", "EDITION", "Luxury Collection").
        distance_km: Search radius in kilometers (default 40).
        points_only: Only show hotels with points redemption available.
        max_points: Maximum points per night.
        sort: Sort order: points, cash, cpp (highest cpp first), distance, or rating.
        max_pages: Max API pages to scan (1-5, default 3).
        limit: Max hotels to show (max 100).
    """
    query = validate_query(query)
    validate_stay_params(adults=adults, rooms=rooms, max_points=max_points)
    if distance_km < 1 or distance_km > 200:
        raise ArgumentError(
            f"--distance-km must be between 1 and 200 (got {distance_km})",
            help="Pass --distance-km between 1 and 200",
        )
    if max_pages < 1 or max_pages > 5:
        raise ArgumentError(
            f"--max-pages must be between 1 and 5 (got {max_pages})",
            help="Pass --max-pages between 1 and 5",
        )
    nights = nights_between(checkin, checkout)
    place = _resolve_place(ctx, query)

    edges, api_total, _ = _fetch_paginated_geo(
        ctx,
        op=OP_DATED_GEO,
        search_payload={
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "distance": distance_km * 1000,
            "options": {
                "startDate": checkin,
                "endDate": checkout,
                "numberInParty": adults,
                "quantity": rooms,
                "includeMandatoryFees": True,
                "rateRequestTypes": [
                    {"type": "STANDARD", "value": ""},
                    {"type": "REDEMPTION", "value": ""},
                ],
            },
        },
        connection_path=("search", "lowestAvailableRates", "searchByGeolocation"),
        page_size=60,
        max_pages=max_pages,
        edge_id_fn=lambda e: str((((e or {}).get("node") or {}).get("property") or {}).get("id") or "").upper(),
    )
    all_rows = parse_dated_search_edges(edges, nights=nights)
    if needs_fx(all_rows):
        apply_fx(all_rows, _fetch_fx_rates(ctx))

    rows = all_rows
    if brand:
        needle = brand.lower()
        rows = [
            r for r in rows
            if needle in (r["brand"] or "").lower()
            or needle in (r["brand_id"] or "").lower()
            or needle in (r["name"] or "").lower()
        ]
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
    elif sort == "distance":
        rows.sort(key=lambda r: (r["distance_km"] is None, r["distance_km"] if r["distance_km"] is not None else 10**9))
    elif sort == "rating":
        rows.sort(key=lambda r: (r["rating"] is None, -(r["rating"] if r["rating"] is not None else 0.0)))

    with_pts = [r for r in rows if r["points"] is not None]
    cheapest = min(with_pts, key=lambda r: r["points"]) if with_pts else None
    cheapest_cash, fx_missing = pick_cheapest_cash(rows)
    best_cpp = max((r for r in with_pts if r["cpp_usd"] is not None), key=lambda r: r["cpp_usd"], default=None)
    partial_scan = api_total is not None and len(all_rows) < api_total

    about: dict[str, Any] = {
        "destination": place["label"],
        "checkin": checkin,
        "checkout": checkout,
        "nights": nights,
        "scanned": len(all_rows),
        "with_points": len(with_pts),
    }
    if api_total is not None:
        about["api_total"] = api_total
    if partial_scan:
        about["partial_scan"] = True
    if fx_missing:
        about["fx_unavailable"] = True
    if cheapest:
        about["cheapest_points"] = f"{cheapest['points']:,} pts/nt ({cheapest['code']} {cheapest['name']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["code"])
    if best_cpp:
        about["best_cpp"] = f"{best_cpp['cpp_usd']} cpp ({best_cpp['code']}, {best_cpp['points']:,} pts vs ${best_cpp['cash_usd']})"

    next_steps = [
        Next("rates", {"hotel": "<code>", "checkin": checkin, "checkout": checkout, "adults": adults, "rooms": rooms},
             "inspect room-by-room points, points upgrades & USD cash rates"),
    ]
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": "<code>", "start": checkin, "end": checkout, "nights": nights, "adults": adults, "rooms": rooms},
                 "scan nearby check-in dates for one hotel")
        )
    if partial_scan and max_pages < 5:
        next_steps.append(
            Next("search", {"max_pages": 5}, f"scan more pages ({len(all_rows)} of {api_total} properties checked)", when_empty=True)
        )
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("search", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} hotels"))
    if not rows and (brand or points_only or max_points is not None):
        next_steps.append(
            Next("search", {"brand": None, "points_only": False, "max_points": None},
                 "show all hotels without filters", when_empty=True)
        )

    empty_msg = f"no Marriott hotels in {place['label']} for {checkin}..{checkout} matched active filters"
    if partial_scan:
        empty_msg += f" (scanned first {len(all_rows)} of {api_total} properties)"

    if sort == "distance":
        search_fields = ("code", "name", "distance_km", "points", "cash_usd", "cpp_usd", "status")
    elif sort == "rating":
        search_fields = ("code", "name", "rating", "points", "cash_usd", "cpp_usd", "status")
    else:
        search_fields = ("code", "name", "brand", "points", "cash_usd", "cpp_usd", "status")

    return Listing(
        name="hotels",
        rows=rows[:limit],
        fields=search_fields,
        about=about,
        total=len(rows),
        empty=empty_msg,
        next=next_steps,
    )


@action(marriott, tier=Tier.READ)
def rates(
    ctx,
    hotel: str,
    checkin: str,
    checkout: str,
    adults: int = 1,
    rooms: int = 1,
    points_only: bool = False,
    cash_only: bool = False,
    max_points: int | None = None,
    max_cash_usd: float | None = None,
    limit: int = 50,
):
    """Room-by-room Marriott Bonvoy redemption points, cash (local & USD), and cpp for one stay.

    Args:
        hotel: 5-letter MARSHA hotel code (e.g. "TYOLC", "TYORZ", from `esum marriott hotels`).
        checkin: Check-in date (YYYY-MM-DD).
        checkout: Check-out date (YYYY-MM-DD).
        adults: Number of guests per room.
        rooms: Number of rooms.
        points_only: Only show room types bookable with points.
        cash_only: Only show room types with cash rates.
        max_points: Maximum points per night.
        max_cash_usd: Maximum nightly cash rate in USD.
        limit: Max room types to display (max 100).
    """
    validate_stay_params(adults=adults, rooms=rooms, max_points=max_points, max_cash_usd=max_cash_usd)
    code = normalize_marsha(hotel)
    nights = nights_between(checkin, checkout)
    raw = _gql(
        ctx,
        OP_PROP_ROOMS,
        {
            "id": code,
            "search": {
                "propertyId": code,
                "options": {
                    "startDate": checkin,
                    "endDate": checkout,
                    "numberInParty": adults,
                    "quantity": rooms,
                    "rateRequestTypes": [
                        {"type": "STANDARD", "value": ""},
                        {"type": "REDEMPTION", "value": ""},
                    ],
                },
            },
        },
        expected_path=("searchProductsByProperty",),
    )
    meta, rows = parse_property_rooms(raw, nights=nights, rooms=rooms)
    if needs_fx(rows):
        apply_fx(rows, _fetch_fx_rates(ctx))

    if points_only:
        rows = [r for r in rows if r["points"] is not None]
    if cash_only:
        rows = [r for r in rows if r["cash"] is not None]
    if max_points is not None:
        rows = [r for r in rows if r["points"] is not None and r["points"] <= max_points]
    if max_cash_usd is not None:
        rows = [r for r in rows if r["cash_usd"] is not None and r["cash_usd"] <= max_cash_usd]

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
    if cheapest_pts:
        about["cheapest_points"] = f"{cheapest_pts['points']:,} pts/nt ({cheapest_pts['points_total']:,} total, {cheapest_pts['room']})"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["room"])

    rate_fields = (
        ("room", "points", "points_total", "award_type", "cash_usd", "cpp_usd")
        if nights > 1
        else ("room", "points", "award_type", "cash_usd", "cpp_usd")
    )
    next_steps: list[Next] = []
    if nights <= 30:
        next_steps.append(
            Next("calendar", {"hotel": code, "start": checkin, "end": checkout, "nights": nights, "adults": adults, "rooms": rooms},
                 "scan nearby check-in dates for this hotel")
        )
    if len(rows) > limit and limit < 100:
        next_steps.append(Next("rates", {"limit": min(len(rows), 100)}, f"show all {min(len(rows), 100)} rooms"))
    if not rows and (points_only or cash_only or max_points is not None or max_cash_usd is not None):
        next_steps.append(
            Next("rates", {"points_only": False, "cash_only": False, "max_points": None, "max_cash_usd": None},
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


@action(marriott, tier=Tier.READ)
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
    """Scan award points and cash availability across a range of check-in dates for one Marriott hotel.

    Queries `phoenixShopDatedSearchPropertiesInfoByIDs` once per check-in date (max 31 days per call,
    spaced by `min_interval` to stay under Marriott's Akamai rate limit).

    Args:
        hotel: 5-letter MARSHA hotel code (e.g. "TYOLC").
        start: First check-in date inclusive (YYYY-MM-DD).
        end: Last check-in date inclusive (YYYY-MM-DD).
        nights: Length of stay in nights per check-in date (5-night stays automatically include Marriott's 5th Night Free in total points).
        adults: Number of guests per room.
        rooms: Number of rooms.
        points_only: Only list dates with award nights available.
        max_points: Maximum points per night.
        weekdays_only: Keep only Sun-Thu check-ins (skip Fri/Sat).
        weekends_only: Keep only Fri/Sat check-ins.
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

    code = normalize_marsha(hotel)
    dates = date_range(start, end, max_days=31)
    rows: list[dict[str, Any]] = []
    currency: str | None = None
    fx_rates: dict[str, float] | None = None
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
        raw = _gql(
            ctx,
            OP_DATED_IDS,
            {
                "search": {
                    "ids": [code],
                    "options": {
                        "startDate": ci,
                        "endDate": co,
                        "numberInParty": adults,
                        "quantity": rooms,
                        "includeMandatoryFees": True,
                        "rateRequestTypes": [
                            {"type": "STANDARD", "value": ""},
                            {"type": "REDEMPTION", "value": ""},
                        ],
                    },
                }
            },
            expected_path=("search", "lowestAvailableRates", "searchByPropertyIds"),
        )
        edges = (
            ((((raw.get("data") or {}).get("search") or {}).get("lowestAvailableRates") or {})
             .get("searchByPropertyIds") or {})
            .get("edges")
            or []
        )
        parsed = parse_dated_search_edges(edges, nights=nights, fx_rates=fx_rates)
        if fx_rates is None and needs_fx(parsed):
            fx_rates = _fetch_fx_rates(ctx)
            apply_fx(parsed, fx_rates)
        item = parsed[0] if parsed else None
        if item and item["currency"] and not currency:
            currency = item["currency"]
        row = {
            "date": ci,
            "day": d.strftime("%a"),
            "checkout": co,
            "nights": nights,
            "points": item["points"] if item else None,
            "points_total": item["points_total"] if item else None,
            "cash": item["cash"] if item else None,
            "cash_usd": item["cash_usd"] if item else None,
            "currency": (item["currency"] if item else None) or currency,
            "cpp_usd": item["cpp_usd"] if item else None,
            "status": item["status"] if item else "SOLD_OUT",
        }
        if points_only and row["points"] is None:
            continue
        if max_points is not None and (row["points"] is None or row["points"] > max_points):
            continue
        rows.append(row)

    with_pts = [r for r in rows if r["points"] is not None]
    cheapest = min(with_pts, key=lambda r: r["points"]) if with_pts else None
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
    if cheapest:
        about["cheapest_points"] = f"{cheapest['points']:,} pts/nt ({cheapest['points_total']:,} total) on {cheapest['date']}"
    if cheapest_cash:
        about["cheapest_cash"] = format_cheapest_cash(cheapest_cash, cheapest_cash["date"])

    cal_fields = (
        ("date", "day", "points", "points_total", "cash_usd", "cpp_usd", "status")
        if nights > 1
        else ("date", "day", "points", "cash_usd", "cpp_usd", "status")
    )
    next_steps = [
        Next("rates", {"hotel": code, "checkin": "<checkin>", "checkout": "<checkout>", "adults": adults, "rooms": rooms},
             "inspect all room types & USD cash rates for one check-in date"),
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
