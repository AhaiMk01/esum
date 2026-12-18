"""Offline parser and action tests for the Hilton Honors site."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from esum import ArgumentError
import esum.sites.hilton as site_mod
from esum.sites.hilton import parse

HERE = Path(__file__).parent


def load(name: str):
    return json.loads((HERE / "fixtures" / name).read_text(encoding="utf-8"))


def test_parse_geocode_hotels_matches_ground_truth():
    meta, rows = parse.parse_geocode_hotels(load("geocode.json"))
    assert "Tokyo" in meta["destination"]
    assert len(rows) == 6
    by_code = {r["code"]: r for r in rows}
    assert by_code["TYOHITW"]["name"] == "Hilton Tokyo"
    assert by_code["TYOHITW"]["brand_code"] == "HI"
    assert by_code["TYOHITW"]["lead_pts"] == 85000
    assert by_code["TYOHITW"]["min_pts"] == 80000
    assert by_code["HNDTSLX"]["name"] == "The Tokyo Station Hotel, an SLH Hotel"
    assert by_code["TYOOLOL"]["min_pts"] == 140000


def test_parse_prop_avail_matches_ground_truth():
    meta, rows = parse.parse_prop_avail(load("prop_avail.json"), nights=1)
    assert meta["status"] == "ok"
    assert meta["currency"] == "JPY"
    assert meta["award_room_count"] == 43
    by_code = {r["code"]: r for r in rows}
    # Ground truth from rendered Hilton Tokyo rooms page (2027-03-10..11):
    assert by_code["T2"]["room"] == "Twin Hilton"
    assert by_code["T2"]["points"] == 85000
    assert by_code["T2"]["points_total"] == 85000
    assert by_code["T2"]["cash"] == 77970.0
    assert by_code["T2"]["cash_usd"] == 481.92
    assert by_code["T2"]["cpp_usd"] == 0.57
    assert by_code["K1T"]["room"] == "King Premium"
    assert by_code["K1T"]["points"] == 123000
    assert by_code["K1S"]["room"] == "King Studio"
    assert by_code["K1S"]["points"] == 138000
    # T2TRQ had no redemptionRoomRates -> points is None
    assert by_code["T2TRQ"]["points"] is None

    # Verify numRoomsAvail -> qty extraction (moreRatesFromRate preferred, quickBookRate fallback).
    with_qty = {
        "data": {
            "hotel": {
                "shopAvail": {
                    "statusCode": 0,
                    "currencyCode": "USD",
                    "roomTypes": [
                        {
                            "roomTypeCode": "K1",
                            "roomTypeName": "King Room",
                            "suite": False,
                            "executive": False,
                            "quickBookRate": {"rateAmount": 300, "rateAmountUSD": 300, "numRoomsAvail": 4},
                            "moreRatesFromRate": {"rateAmount": 280, "rateAmountUSD": 280, "numRoomsAvail": 5},
                            "redemptionRoomRates": [{"pointDetails": [{"pointsRate": 60000}]}],
                        }
                    ],
                }
            }
        }
    }
    _, qrows = parse.parse_prop_avail(with_qty, nights=1)
    assert qrows[0]["qty"] == 5

    # USD property falling back to moreRatesFromRate.rateAmount without rateAmountUSD derives cash_usd == 100.0
    usd_fallback = {
        "data": {
            "hotel": {
                "shopAvail": {
                    "statusCode": 0,
                    "currencyCode": "USD",
                    "roomTypes": [
                        {
                            "roomTypeCode": "Q2",
                            "roomTypeName": "Two Queen",
                            "suite": False,
                            "executive": False,
                            "quickBookRate": {},
                            "moreRatesFromRate": {"rateAmount": 100, "numRoomsAvail": 3},
                            "redemptionRoomRates": [],
                        }
                    ],
                }
            }
        }
    }
    _, frows = parse.parse_prop_avail(usd_fallback, nights=1)
    assert frows[0]["cash"] == 100.0
    assert frows[0]["cash_usd"] == 100.0


def test_parse_prop_avail_sold_out():
    meta, rows = parse.parse_prop_avail({"data": {"hotel": {"shopAvail": {"statusCode": 1, "roomTypes": []}}}})
    assert meta["status"] == "sold_out"
    assert rows == []


def test_validators():
    assert parse.normalize_ctyhocn("tyohitw") == "TYOHITW"
    with pytest.raises(ArgumentError):
        parse.normalize_ctyhocn("bad!")
    with pytest.raises(ArgumentError):
        parse.nights_between("2027-03-10", "2027-03-10")
    with pytest.raises(ArgumentError):
        parse.date_range("2027-03-01", "2027-05-01", max_days=31)


def _load_hilton_site():
    return site_mod


class _FakeResp:
    def __init__(self, data, status: int = 200):
        self._data = data
        self.status = status
        self.ok = 200 <= status < 300

    def json(self):
        return self._data

    def http_error(self):
        from esum import HttpError

        return HttpError(self.status, "https://stub.hilton", f"HTTP {self.status}")


class _StubCtx:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[str] = []

        class _Http:
            def __init__(self, outer):
                self._outer = outer

            def request(self, method, url, **kwargs):
                op = (kwargs.get("json") or {}).get("operationName", "")
                self._outer.calls.append(op)
                return self._outer._handler(op, kwargs)

        self.http = _Http(self)


def test_hilton_action_validation_before_network():
    site_mod = _load_hilton_site()
    ctx = _StubCtx(lambda *a: (_ for _ in ()).throw(AssertionError("network must not be called")))
    with pytest.raises(ArgumentError):
        site_mod.hotels(ctx, "   ")
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "", "2027-03-10", "2027-03-11")
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", adults=0)
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", children=-1)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOHITW", "2027-03-10", "2027-03-11", suite_only=True, exclude_suites=True)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOHITW", "2027-03-10", "2027-03-11", max_cash_usd=-10.0)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOHITW", "2027-03-10", "2027-03-11", max_cash_usd=float("inf"))
    with pytest.raises(ArgumentError):
        site_mod.calendar(ctx, "TYOHITW", "2027-03-01", "2027-03-07", weekdays_only=True, weekends_only=True)
    assert ctx.calls == []


def test_hilton_search_error_handling():
    from esum import HttpError, SiteRefused

    site_mod = _load_hilton_site()
    geo = load("geocode.json")
    avail = load("prop_avail.json")

    def partial_handler(op, kwargs):
        if op == site_mod.GEOCODE_OP:
            return _FakeResp(geo)
        cty = (kwargs.get("json") or {}).get("variables", {}).get("ctyhocn")
        if cty == "TYOHITW":
            return _FakeResp(avail)
        return _FakeResp({"errors": [{"message": "timeout"}]}, status=502)

    ctx = _StubCtx(partial_handler)
    res = site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", max_hotels=2)
    assert res.about["errors"] == 1
    by_code = {r["code"]: r for r in res.rows}
    assert by_code["TYOHITW"]["points"] == 85000
    err_rows = [r for r in res.rows if r["status"] == "ERROR"]
    assert len(err_rows) == 1 and err_rows[0]["error"]

    def all_fail(op, kwargs):
        if op == site_mod.GEOCODE_OP:
            return _FakeResp(geo)
        return _FakeResp({"errors": [{"message": "down"}]}, status=503)

    with pytest.raises(HttpError):
        site_mod.search(_StubCtx(all_fail), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=2)

    def refused(op, kwargs):
        if op == site_mod.GEOCODE_OP:
            return _FakeResp(geo)
        return _FakeResp({"errors": [{"message": "Invalid operation"}]}, status=403)

    with pytest.raises(SiteRefused):
        site_mod.search(_StubCtx(refused), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=2)

    # HTTP 200 GraphQL error with data.hotel == None OR data.hotel.shopAvail == None must NOT turn into sold_out
    def gql_200_error(op, kwargs):
        if op == site_mod.GEOCODE_OP:
            return _FakeResp(geo)
        return _FakeResp({"data": {"hotel": {"ctyhocn": "TYOHITW", "shopAvail": None}}, "errors": [{"message": "Downstream inventory error"}]}, status=200)

    with pytest.raises(HttpError):
        site_mod.rates(_StubCtx(gql_200_error), "TYOHITW", "2027-03-10", "2027-03-11")
    with pytest.raises(HttpError):
        site_mod.search(_StubCtx(gql_200_error), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=2)

    # HTTP 200 GraphQL "Not Found" error raises NoSuchItem cleanly
    from esum import NoSuchItem

    with pytest.raises(NoSuchItem):
        site_mod.rates(
            _StubCtx(lambda op, kw: _FakeResp({"data": {"hotel": None}, "errors": [{"message": "Not Found"}]}, status=200)),
            "ZZZZZ",
            "2027-03-10",
            "2027-03-11",
        )

    # HTTP 200 GraphQL FORBIDDEN error raises SiteRefused immediately
    def gql_200_forbidden(op, kwargs):
        if op == site_mod.GEOCODE_OP:
            return _FakeResp(geo)
        return _FakeResp({"data": {"hotel": None}, "errors": [{"message": "Forbidden", "extensions": {"code": "FORBIDDEN"}}]}, status=200)

    with pytest.raises(SiteRefused):
        site_mod.search(_StubCtx(gql_200_forbidden), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=2)

    # LoginNeeded and ChallengeError propagate immediately
    from esum import LoginNeeded

    class ChallengeError(HttpError):
        pass

    for exc_factory in (
        lambda: LoginNeeded("login"),
        lambda: ChallengeError(403, "https://stub.hilton", "challenge"),
        lambda: HttpError(429, "https://stub.hilton", "rate limited"),
    ):
        calls = []

        def exc_handler(op, kwargs, _f=exc_factory, _c=calls):
            _c.append(op)
            if op == site_mod.GEOCODE_OP:
                return _FakeResp(geo)
            raise _f()

        with pytest.raises((LoginNeeded, ChallengeError, HttpError)):
            site_mod.search(_StubCtx(exc_handler), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=2)
        assert len(calls) == 2

    # Unopened hotels must NOT trigger a lowering --max-hotels loop, and real partial-scan sets when_empty=True
    geo_closed = {
        "data": {
            "geocode": {
                "match": {"name": "Test City"},
                "hotelSummaryOptions": {
                    "brands": [{"code": "HI", "name": "Hilton"}],
                    "hotels": [
                        {"ctyhocn": "OPEN1", "name": "Open 1", "brandCode": "HI", "display": {"open": True}},
                        {"ctyhocn": "CLSD1", "name": "Closed 1", "brandCode": "HI", "display": {"open": False}},
                    ],
                },
            }
        }
    }
    unpriced = {"data": {"hotel": {"shopAvail": {"statusCode": 0, "currencyCode": "USD", "roomTypes": [{"roomTypeCode": "X", "roomTypeName": "Unpriced"}]}}}}

    def closed_handler(op, kwargs):
        return _FakeResp(geo_closed if op == site_mod.GEOCODE_OP else unpriced)

    res_closed = site_mod.search(_StubCtx(closed_handler), "Test City", "2027-03-10", "2027-03-11", max_hotels=12)
    assert res_closed.rows[0]["status"] == "SOLD_OUT"
    assert not any(n.action == "search" and "max_hotels" in n.args for n in res_closed.next)


def test_hilton_search_cash_sort_and_zero_distance():
    site_mod = _load_hilton_site()
    geo = {
        "data": {
            "geocode": {
                "match": {"name": "Austin, TX"},
                "hotelSummaryOptions": {
                    "brands": [{"code": "HI", "name": "Hilton"}],
                    "hotels": [
                        {"ctyhocn": "AUS01", "name": "Cheap Cash", "brandCode": "HI", "distance": 2.0, "display": {"open": True}},
                        {"ctyhocn": "AUS02", "name": "Zero Dist", "brandCode": "HI", "distance": 0.0, "display": {"open": True}},
                    ],
                },
            }
        }
    }
    avail1 = {
        "data": {
            "hotel": {
                "shopAvail": {
                    "statusCode": 0,
                    "currencyCode": "USD",
                    "roomTypes": [
                        {"roomTypeCode": "STD", "roomTypeName": "Standard", "quickBookRate": {"rateAmount": 100, "rateAmountUSD": 100}, "redemptionRoomRates": []},
                        {"roomTypeCode": "STE", "roomTypeName": "Suite", "quickBookRate": {"rateAmount": 250, "rateAmountUSD": 250}, "redemptionRoomRates": [{"pointDetails": [{"pointsRate": 50000}]}]},
                    ],
                }
            }
        }
    }
    avail2 = {
        "data": {
            "hotel": {
                "shopAvail": {
                    "statusCode": 0,
                    "currencyCode": "USD",
                    "roomTypes": [
                        {"roomTypeCode": "STD", "roomTypeName": "Standard", "quickBookRate": {"rateAmount": 175, "rateAmountUSD": 175}, "redemptionRoomRates": [{"pointDetails": [{"pointsRate": 40000}]}]},
                    ],
                }
            }
        }
    }

    def handler(op, kwargs):
        if op == site_mod.GEOCODE_OP:
            return _FakeResp(geo)
        cty = (kwargs.get("json") or {}).get("variables", {}).get("ctyhocn")
        return _FakeResp(avail1 if cty == "AUS01" else avail2)

    res_cash = site_mod.search(_StubCtx(handler), "Austin", "2027-03-10", "2027-03-11", sort="cash", children=2)
    assert [r["code"] for r in res_cash.rows] == ["AUS01", "AUS02"]
    assert res_cash.rows[0]["cash_usd"] == 100.0
    assert res_cash.rows[0]["award_cash_usd"] == 250.0
    assert res_cash.rows[0]["cpp_usd"] == 0.5
    assert "AUS01" in res_cash.about["cheapest_cash"]
    assert any(n.action == "rates" and n.args.get("children") == 2 for n in res_cash.next)

    res_dist = site_mod.search(_StubCtx(handler), "Austin", "2027-03-10", "2027-03-11", sort="distance")
    assert res_dist.rows[0]["code"] == "AUS02"


def test_hilton_rates_and_calendar_axi():
    site_mod = _load_hilton_site()
    avail = load("prop_avail.json")

    ctx = _StubCtx(lambda op, kw: _FakeResp(avail))
    r1 = site_mod.rates(ctx, "TYOHITW", "2027-03-10", "2027-03-11")
    assert "points_total" not in r1.fields
    assert all(not n.when_empty for n in r1.next)

    r2 = site_mod.rates(ctx, "TYOHITW", "2027-03-10", "2027-03-12")
    assert "points_total" in r2.fields

    r_empty = site_mod.rates(ctx, "TYOHITW", "2027-03-10", "2027-03-11", max_points=100)
    assert r_empty.rows == []
    assert any(n.when_empty for n in r_empty.next)

    ctx_cal = _StubCtx(lambda op, kw: _FakeResp(avail))
    cal = site_mod.calendar(ctx_cal, "TYOHITW", "2027-03-01", "2027-03-07", weekends_only=True)
    assert cal.about["scanned"] == 2
    assert len(ctx_cal.calls) == 2
    assert "points_total" not in cal.fields
