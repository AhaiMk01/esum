"""Offline parser and action tests for the Marriott Bonvoy site."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from esum import ArgumentError
import esum.sites.marriott as site_mod
from esum.sites.marriott import parse

HERE = Path(__file__).parent


def load(name: str):
    return json.loads((HERE / "fixtures" / name).read_text(encoding="utf-8"))


def test_parse_operation_signatures():
    html = (
        '<html><script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"operationSignatures":['
        '{"operationName":"phoenixShopSuggestedPlacesQuery","signature":"abc123"}'
        ']}}}</script></html>'
    )
    sigs = parse.parse_operation_signatures(html)
    assert sigs == {"phoenixShopSuggestedPlacesQuery": "abc123"}
    assert parse.parse_operation_signatures("<html>no next data</html>") == {}


def test_parse_place_resolution():
    place = parse.parse_suggested_place(load("places.json"))
    assert place is not None
    assert place["place_id"] == "ChIJ51cu8IcbXWARiRtXIothAS4"
    assert place["description"] == "Tokyo, Japan"

    details = parse.parse_place_details(load("place_detail.json"))
    assert details is not None
    assert details["label"] == "Tokyo, Japan"
    assert round(details["latitude"], 4) == 35.6895
    assert round(details["longitude"], 4) == 139.6917


def test_parse_nondated_hotels():
    rows = parse.parse_nondated_hotels(load("hotels_nondated.json"))
    assert len(rows) == 4
    by_code = {r["code"]: r for r in rows}
    assert by_code["TYOLC"]["name"] == "The Prince Gallery Tokyo Kioicho, a Luxury Collection Hotel"
    assert by_code["TYOLC"]["brand"] == "Luxury Collection"
    assert by_code["TYORZ"]["name"] == "The Ritz-Carlton, Tokyo"
    assert by_code["TYOET"]["brand"] == "EDITION"


def test_parse_dated_search_matches_ground_truth():
    data = load("search_dated.json")
    edges = data["data"]["search"]["lowestAvailableRates"]["searchByGeolocation"]["edges"]
    rows = parse.parse_dated_search_edges(edges, nights=1)
    by_code = {r["code"]: r for r in rows}
    assert by_code["TYOSW"]["points"] == 42000
    assert by_code["TYOSW"]["cash"] == 24181.0
    assert by_code["TYOSW"]["currency"] == "JPY"
    assert by_code["TYOLC"]["points"] == 119500
    assert by_code["TYOLC"]["cash"] == 119174.0
    assert by_code["TYORZ"]["points"] == 152500
    assert by_code["TYOET"]["points"] == 142000
    assert by_code["TYOWI"]["points"] == 98000

    # With FX rate (160 JPY/USD): TYOLC 119174 JPY -> $744.84 -> 0.62 cpp
    fx_rows = parse.parse_dated_search_edges(edges, nights=1, fx_rates={"JPY": 160.0})
    tyolc = next(r for r in fx_rows if r["code"] == "TYOLC")
    assert tyolc["cash_usd"] == 744.84
    assert tyolc["cpp_usd"] == 0.62

    # Non-AvailableForSale rates are ignored
    unavail = [{
        "node": {
            "property": {"id": "FAKE1", "basicInformation": {"name": "Test Hotel", "currency": "USD"}},
            "rates": [
                {"status": {"code": "NotAvailable"}, "rateModes": {"pointsPerUnit": {"points": 50000}}},
            ],
        }
    }]
    u_rows = parse.parse_dated_search_edges(unavail, nights=1)
    assert u_rows[0]["points"] is None
    assert u_rows[0]["status"] == "SOLD_OUT"


def test_parse_property_rooms_merges_points_and_cash():
    meta, rows = parse.parse_property_rooms(load("prop_rooms.json"), nights=1)
    assert meta["status"] == "ok"
    assert meta["currency"] == "JPY"
    by_room = {r["room"]: r for r in rows}
    sup = by_room["Superior King"]
    assert sup["points"] == 119500
    assert sup["points_total"] == 119500
    assert sup["award_type"] == "Redemption"
    assert sup["cash"] == 94050.0
    assert sup["cash_usd"] == 580.0
    assert sup["cpp_usd"] == 0.49
    club = by_room["Club Deluxe King"]
    assert club["points"] == 173100
    assert club["award_type"] == "Redemption with Points Upgrade"

    # Multi-room (--rooms 2) + Cash+Points hybrid must NOT inflate per-room points or clobber pure redemption
    multi_and_hybrid = {
        "data": {
            "searchProductsByProperty": {
                "edges": [
                    {
                        "node": {
                            "basicInformation": {"name": "King Room"},
                            "rates": {
                                "name": "Redemption",
                                "rateAmounts": [{"points": 50000, "rateMode": {"code": "points-per-unit"}}],
                            },
                            "totalPricing": {"rateAmountsByMode": {"pointsPerQuantity": {"points": 100000, "pointsSaved": 25000}}},
                        }
                    },
                    {
                        "node": {
                            "basicInformation": {"name": "King Room"},
                            "rates": {
                                "name": "Cash + Points",
                                "rateAmountsByMode": {
                                    "averageNightlyRatePerUnit": {
                                        "amount": {"origin": {"amount": 150, "decimalPoint": 0, "currency": "USD"}}
                                    }
                                },
                                "rateAmounts": [{"points": 20000, "rateMode": {"code": "points-per-unit"}}],
                            },
                            "totalPricing": {"rateAmountsByMode": {"pointsPerQuantity": {"points": 40000}}},
                        }
                    },
                    {
                        "node": {
                            "basicInformation": {"name": "King Room"},
                            "rates": {
                                "name": "Standard Rate",
                                "rateAmountsByMode": {
                                    "averageNightlyRatePerUnit": {
                                        "amount": {"origin": {"amount": 400, "decimalPoint": 0, "currency": "USD"}}
                                    }
                                },
                            },
                        }
                    },
                ]
            }
        }
    }
    _, mrows = parse.parse_property_rooms(multi_and_hybrid, nights=1, rooms=2)
    assert len(mrows) == 1
    assert mrows[0]["points"] == 50000
    assert mrows[0]["points_saved"] == 12500
    assert mrows[0]["cash_usd"] == 400.0
    assert mrows[0]["cpp_usd"] == 0.8
    assert mrows[0]["cash_plus_points"] == "20,000 pts/nt + $150"

    # Fallback when only pointsPerQuantity is present still divides by rooms=2
    ppq_only = {
        "data": {
            "searchProductsByProperty": {
                "edges": [{
                    "node": {
                        "basicInformation": {"name": "Twin Room"},
                        "rates": {"name": "Redemption"},
                        "totalPricing": {"rateAmountsByMode": {"pointsPerQuantity": {"points": 120000, "pointsSaved": 20000}}},
                    }
                }]
            }
        }
    }
    _, prows = parse.parse_property_rooms(ppq_only, nights=2, rooms=2)
    assert prows[0]["points_total"] == 60000
    assert prows[0]["points"] == 30000
    assert prows[0]["points_saved"] == 10000


def test_validators():
    assert parse.normalize_marsha("tyolc") == "TYOLC"
    with pytest.raises(ArgumentError):
        parse.normalize_marsha("bad!")
    with pytest.raises(ArgumentError):
        parse.nights_between("2027-03-10", "2027-03-09")
    with pytest.raises(ArgumentError):
        parse.date_range("2027-03-01", "2027-05-01", max_days=31)


def _load_marriott_site():
    return site_mod


class _FakeResp:
    def __init__(self, data, status: int = 200):
        self._data = data
        self.status = status
        self.ok = 200 <= status < 300

    def json(self):
        return self._data

    def text(self):
        return json.dumps(self._data)

    def http_error(self):
        from esum import HttpError

        return HttpError(self.status, "https://stub.marriott", f"HTTP {self.status}")


class _StubCtx:
    def __init__(self, handler, fx_rates=None):
        self._handler = handler
        self._fx = fx_rates if fx_rates is not None else {"JPY": 160.0}
        self.calls: list[str] = []
        self.fx_calls = 0

        class _Http:
            def __init__(self, outer):
                self._outer = outer

            def request(self, method, url, **kwargs):
                op = (kwargs.get("json") or {}).get("operationName", "")
                self._outer.calls.append(op)
                return self._outer._handler(op, kwargs)

        class _Direct:
            def __init__(self, outer):
                self._outer = outer

            def get_json(self, url, **kwargs):
                self._outer.fx_calls += 1
                return {"rates": self._outer._fx}

        self.http = _Http(self)
        self._direct = _Direct(self)

    def http_for(self, transport):
        from esum import Transport

        return self._direct if transport == Transport.DIRECT else self.http


def test_marriott_action_validation_before_network():
    site_mod = _load_marriott_site()
    ctx = _StubCtx(lambda *a: (_ for _ in ()).throw(AssertionError("network must not be called")))
    with pytest.raises(ArgumentError):
        site_mod.hotels(ctx, "   ")
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "", "2027-03-10", "2027-03-11")
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", adults=0)
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", rooms=0)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOLC", "2027-03-10", "2027-03-11", max_cash_usd=-1.0)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOLC", "2027-03-10", "2027-03-11", max_cash_usd=float("nan"))
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", max_pages=0)
    with pytest.raises(ArgumentError):
        site_mod.calendar(ctx, "TYOLC", "2027-03-01", "2027-03-07", weekdays_only=True, weekends_only=True)
    assert ctx.calls == []


def test_marriott_search_post_parse_fx_and_sort():
    import copy

    site_mod = _load_marriott_site()
    places = load("places.json")
    detail = load("place_detail.json")
    dated = copy.deepcopy(load("search_dated.json"))
    # Strip basicInformation.currency to prove FX triggers from parsed rate currency, not basicInformation
    for e in dated["data"]["search"]["lowestAvailableRates"]["searchByGeolocation"]["edges"]:
        e["node"]["property"]["basicInformation"].pop("currency", None)

    def handler(op, kwargs):
        if op == site_mod.OP_PLACES:
            return _FakeResp(places)
        if op == site_mod.OP_PLACE_DETAILS:
            return _FakeResp(detail)
        if op == site_mod.OP_DATED_GEO:
            return _FakeResp(dated)
        raise AssertionError(op)

    ctx = _StubCtx(handler)
    res = site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", sort="cpp")
    assert ctx.fx_calls == 1
    assert res.about["best_cpp"]
    assert res.about["cheapest_cash"]
    cpps = [r["cpp_usd"] for r in res.rows if r["cpp_usd"] is not None]
    assert cpps and cpps == sorted(cpps, reverse=True)
    # Non-empty results never emit clear-filter hints (partial-scan --max-pages hint is allowed)
    assert not any(n.when_empty and "brand" in n.args for n in res.next)


def test_marriott_pagination_and_partial_scan():
    import copy

    site_mod = _load_marriott_site()
    places = load("places.json")
    detail = load("place_detail.json")
    dated = load("search_dated.json")
    base_edges = dated["data"]["search"]["lowestAvailableRates"]["searchByGeolocation"]["edges"]

    # Build a 2-page response: page 1 has 2 edges (nextOffset=2, hasNextPage=True, total=3);
    # page 2 has 1 cheaper edge (TYOCHEAP at 20,000 pts, distance=0m, hasNextPage=False).
    page1_edges = copy.deepcopy(base_edges[:2])
    page2_edge = copy.deepcopy(base_edges[2])
    page2_edge["node"]["property"]["id"] = "TYOZZ"
    page2_edge["node"]["property"]["basicInformation"]["name"] = "Page 2 Best Deal"
    page2_edge["node"]["distance"] = 0.0
    page2_edge["node"]["rates"] = [
        {"status": {"code": "AvailableForSale"}, "rateModes": {"pointsPerUnit": {"points": 20000}}},
        {"status": {"code": "AvailableForSale"}, "rateModes": {"lowestAverageRate": {"totalAmount": {"amount": 16000, "decimalPoint": 0, "currency": "JPY"}}}},
    ]

    offsets_seen: list[int] = []

    def paginated_handler(op, kwargs):
        if op == site_mod.OP_PLACES:
            return _FakeResp(places)
        if op == site_mod.OP_PLACE_DETAILS:
            return _FakeResp(detail)
        if op == site_mod.OP_DATED_GEO:
            off = (kwargs.get("json") or {}).get("variables", {}).get("offset", 0)
            offsets_seen.append(off)
            if off == 0:
                return _FakeResp({
                    "data": {"search": {"lowestAvailableRates": {"searchByGeolocation": {
                        "edges": page1_edges,
                        "total": 3,
                        "pageInfo": {"hasNextPage": True, "nextOffset": 2},
                    }}}}
                })
            return _FakeResp({
                "data": {"search": {"lowestAvailableRates": {"searchByGeolocation": {
                    "edges": [page2_edge],
                    "total": 3,
                    "pageInfo": {"hasNextPage": False, "nextOffset": None},
                }}}}
            })
        raise AssertionError(op)

    res = site_mod.search(_StubCtx(paginated_handler), "Tokyo", "2027-03-10", "2027-03-11", sort="points")
    assert offsets_seen == [0, 2]
    assert res.about["scanned"] == 3
    assert res.about["api_total"] == 3
    assert "partial_scan" not in res.about
    assert res.rows[0]["code"] == "TYOZZ"  # Page 2 cheapest deal ranked #1!

    # Zero distance sorts first and surfaces distance_km in default fields
    res_dist = site_mod.search(_StubCtx(paginated_handler), "Tokyo", "2027-03-10", "2027-03-11", sort="distance")
    assert res_dist.rows[0]["code"] == "TYOZZ"
    assert "distance_km" in res_dist.fields

    # City-state / Country place without coordinates falls back to next suggestion with coordinates (e.g. Singapore)
    sg_places = {
        "data": {
            "suggestedPlaces": {
                "edges": [
                    {"node": {"placeId": "SG_COUNTRY", "description": "Singapore"}},
                    {"node": {"placeId": "SG_POI", "description": "Singapore Zoo, Singapore"}},
                ]
            }
        }
    }

    def sg_handler(op, kwargs):
        if op == site_mod.OP_PLACES:
            return _FakeResp(sg_places)
        if op == site_mod.OP_PLACE_DETAILS:
            pid = (kwargs.get("json") or {}).get("variables", {}).get("placeId")
            if pid == "SG_COUNTRY":
                return _FakeResp({"data": {"suggestedPlaceDetails": {"description": "Singapore", "location": {"latitude": None, "longitude": None}}}})
            return _FakeResp({"data": {"suggestedPlaceDetails": {"description": "Singapore Zoo", "location": {"address": "Singapore", "latitude": 1.4043, "longitude": 103.793, "country": "SG"}}}})
        return paginated_handler(op, kwargs)

    res_sg = site_mod.search(_StubCtx(sg_handler), "Singapore", "2027-03-10", "2027-03-11", sort="rating")
    assert len(res_sg.rows) == 3
    assert "rating" in res_sg.fields

    # Partial scan when max_pages=1 caps before api_total: Next(--max-pages 5) MUST have when_empty=True
    res_cap = site_mod.search(_StubCtx(paginated_handler), "Tokyo", "2027-03-10", "2027-03-11", max_pages=1, brand="NoMatch")
    assert res_cap.about["partial_scan"] is True
    assert res_cap.about["scanned"] == 2
    assert res_cap.about["api_total"] == 3
    assert "scanned first 2 of 3" in res_cap.empty
    assert any(n.action == "search" and n.args.get("max_pages") == 5 and n.when_empty for n in res_cap.next)

    # HTTP 200 partial-null data with errors raises HttpError (never fake sold_out),
    # safelist error raises SiteRefused, and NOT_FOUND + empty edges raises NoSuchItem
    from esum import HttpError, NoSuchItem, SiteRefused

    with pytest.raises(HttpError):
        site_mod.rates(
            _StubCtx(lambda op, kw: _FakeResp({"data": {"searchProductsByProperty": None}, "errors": [{"message": "timeout"}]})),
            "TYOLC",
            "2027-03-10",
            "2027-03-11",
        )
    with pytest.raises(SiteRefused):
        site_mod.rates(
            _StubCtx(lambda op, kw: _FakeResp({"data": {"searchProductsByProperty": None}, "errors": [{"message": "PersistedQueryNotFound"}]})),
            "TYOLC",
            "2027-03-10",
            "2027-03-11",
        )
    with pytest.raises(NoSuchItem):
        site_mod.rates(
            _StubCtx(lambda op, kw: _FakeResp({
                "data": {"searchProductsByProperty": {"edges": [], "total": 0}},
                "errors": [{"message": "Resource Not Found", "extensions": {"code": "NOT_FOUND", "httpStatus": 404}}],
            })),
            "ZZZZZ",
            "2027-03-10",
            "2027-03-11",
        )


def test_marriott_rates_and_calendar_axi():
    site_mod = _load_marriott_site()
    prop_rooms = load("prop_rooms.json")
    dated = load("search_dated.json")
    first_edge = dated["data"]["search"]["lowestAvailableRates"]["searchByGeolocation"]["edges"][0]
    cal_payload = {
        "data": {
            "search": {
                "lowestAvailableRates": {
                    "searchByPropertyIds": {"edges": [first_edge]}
                }
            }
        }
    }

    def handler(op, kwargs):
        if op == site_mod.OP_PROP_ROOMS:
            return _FakeResp(prop_rooms)
        if op == site_mod.OP_DATED_IDS:
            return _FakeResp(cal_payload)
        raise AssertionError(op)

    ctx = _StubCtx(handler)
    r1 = site_mod.rates(ctx, "TYOLC", "2027-03-10", "2027-03-11")
    assert "points_total" not in r1.fields
    assert all(not n.when_empty for n in r1.next)

    r2 = site_mod.rates(ctx, "TYOLC", "2027-03-10", "2027-03-12")
    assert "points_total" in r2.fields

    r_empty = site_mod.rates(ctx, "TYOLC", "2027-03-10", "2027-03-11", max_points=100)
    assert r_empty.rows == []
    assert any(n.when_empty for n in r_empty.next)

    ctx_cal = _StubCtx(handler)
    cal = site_mod.calendar(ctx_cal, "TYOLC", "2027-03-01", "2027-03-07", weekends_only=True)
    assert cal.about["scanned"] == 2
    assert len(ctx_cal.calls) == 2
    assert ctx_cal.fx_calls == 1
    assert cal.about["cheapest_cash"]
    assert "points_total" not in cal.fields
