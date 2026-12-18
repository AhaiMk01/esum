"""Offline parser and action tests for the IHG One Rewards site."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from esum import ArgumentError
import esum.sites.ihg as site_mod
from esum.sites.ihg import parse

HERE = Path(__file__).parent


def load(name: str):
    return json.loads((HERE / "fixtures" / name).read_text(encoding="utf-8"))


def test_parse_destination_tokyo():
    dest = parse.parse_destination(load("destinations.json"))
    assert dest is not None
    assert dest["label"] == "Tokyo, Japan"
    assert dest["search_context"]["country"] == "Japan"
    assert dest["search_context"]["state"] == "Tokyo"
    assert parse.parse_destination([]) is None


def test_parse_hotels_matches_ground_truth():
    rows = parse.parse_hotels(load("hotels.json"))
    assert len(rows) == 6
    by_code = {r["code"]: r for r in rows}
    assert by_code["TYOHC"]["name"] == "ANA InterContinental Tokyo"
    assert by_code["TYOHC"]["brand"] == "ANA InterContinental"
    assert by_code["TYOHC"]["distance_km"] == 2.58
    assert by_code["TYOHC"]["reviews"] == 2865
    assert by_code["TYOHB"]["name"] == "InterContinental Tokyo Bay"


def test_parse_summary_and_merge():
    hotels = parse.parse_hotels(load("hotels.json"))
    summary = parse.parse_summary(load("summary.json"), nights=1)
    assert summary["TYOHC"]["points"] == 95000
    assert summary["TYOHC"]["cash"] == 81425.0
    assert summary["TYOHC"]["currency"] == "JPY"
    assert summary["TYOHC"]["cpp_usd"] is None
    assert summary["TYOHB"]["points"] == 86000
    assert summary["TYOTS"]["points"] == 55000

    # With FX rate (160 JPY/USD): 81425 JPY -> $508.91 -> 0.54 cpp
    summary_fx = parse.parse_summary(load("summary.json"), nights=1, fx_rates={"JPY": 160.0})
    assert summary_fx["TYOHC"]["cash_usd"] == 508.91
    assert summary_fx["TYOHC"]["cpp_usd"] == 0.54

    merged = parse.merge_hotel_search(hotels, summary)
    assert len(merged) == 6
    tyohc = next(r for r in merged if r["code"] == "TYOHC")
    assert tyohc["points"] == 95000
    assert tyohc["status"] == "OPEN"


def test_parse_stay_rates_matches_ground_truth():
    meta, rows = parse.parse_stay_rates(load("rates.json"), "2027-03-10", "2027-03-11", 1)
    assert meta["hotel"] == "TYOHC"
    assert meta["brand_code"] == "ICAN"
    assert meta["currency"] == "JPY"
    assert meta["status"] == "ok"
    by_code = {r["code"]: r for r in rows}
    assert by_code["CSTG"]["room"] == "Classic Room"
    assert by_code["CSTG"]["points"] == 95000
    assert by_code["CSTG"]["points_total"] == 95000
    assert by_code["CSTG"]["cash"] == 81425.0
    assert by_code["CSTG"]["qty"] == 9
    assert by_code["KAEN"]["points"] == 160000


def test_parse_stay_rates_empty():
    meta, rows = parse.parse_stay_rates({"hotels": []}, "2027-03-10", "2027-03-11", 1)
    assert meta["status"] == "sold_out"
    assert rows == []


def test_validators():
    assert parse.normalize_hotel_code("tyohc") == "TYOHC"
    with pytest.raises(ArgumentError):
        parse.normalize_hotel_code("bad code!")
    assert parse.nights_between("2027-03-10", "2027-03-12") == 2
    with pytest.raises(ArgumentError):
        parse.nights_between("2027-03-10", "2027-03-10")
    with pytest.raises(ArgumentError):
        parse.date_range("2027-03-01", "2027-05-01", max_days=31)


def _load_ihg_site():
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

        return HttpError(self.status, "https://stub.ihg", f"HTTP {self.status}")


class _StubCtx:
    def __init__(self, handler, fx_rates=None):
        self._handler = handler
        self._fx = fx_rates if fx_rates is not None else {"JPY": 160.0}
        self.calls: list[tuple[str, str]] = []
        self.fx_calls = 0

        class _Http:
            def __init__(self, outer):
                self._outer = outer

            def get(self, url, **kwargs):
                self._outer.calls.append(("GET", url))
                return self._outer._handler("GET", url, kwargs)

            def request(self, method, url, **kwargs):
                self._outer.calls.append((method, url))
                return self._outer._handler(method, url, kwargs)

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


def test_ihg_action_validation_before_network():
    site_mod = _load_ihg_site()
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
        site_mod.rates(ctx, "TYOHC", "2027-03-10", "2027-03-11", max_points=-1)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOHC", "2027-03-10", "2027-03-11", max_cash=-5.0)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOHC", "2027-03-10", "2027-03-11", max_cash=float("nan"))
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "TYOHC", "2027-03-10", "2027-03-11", max_cash=float("inf"))
    with pytest.raises(ArgumentError):
        site_mod.calendar(ctx, "TYOHC", "2027-03-01", "2027-03-07", weekdays_only=True, weekends_only=True)
    assert ctx.calls == []


def test_ihg_graphql_200_error_and_qty_provenance():
    from esum import SiteRefused

    site_mod = _load_ihg_site()
    dests = load("destinations.json")

    def gql_err_handler(method, url, kwargs):
        if "destinations" in url:
            return _FakeResp(dests)
        return _FakeResp({"errors": [{"message": "upstream failed"}], "data": {"getHotels": None}})

    with pytest.raises(SiteRefused):
        site_mod.hotels(_StubCtx(gql_err_handler), "Tokyo")

    # site.headers must not carry IHG-specific headers that would leak to Transport.DIRECT FX calls
    assert "x-ihg-api-key" not in site_mod.ihg.headers
    assert "origin" not in site_mod.ihg.headers
    assert "accept" not in site_mod.ihg.headers

    # HTTP 400 with non-dict JSON raises HttpError cleanly (not AttributeError)
    from esum import HttpError

    with pytest.raises(HttpError):
        site_mod.rates(_StubCtx(lambda m, u, k: _FakeResp(["bad"], status=400)), "TYOHC", "2027-03-10", "2027-03-11")

    # Offer-specific qty: award offer has 2 rooms, cash offer has 9 rooms -> qty == 2, cash_qty == 9, room_max_qty == 9
    raw_rates = {
        "hotels": [{
            "hotelMnemonic": "TYOHC",
            "brandCode": "ICAN",
            "propertyCurrency": "USD",
            "productDefinitions": [{"inventoryTypeCode": "K1", "inventoryTypeName": "King"}],
            "ratePlanDefinitions": [{"code": "IGCOR", "name": "Best Flex"}],
            "rateDetails": {
                "offers": [
                    {
                        "ratePlanCode": "IVANI",
                        "availableStatus": "AVAILABLE",
                        "productUses": [{"inventoryTypeCode": "K1", "numberOfAvailableProducts": 2, "period": {"start": "2027-03-10", "end": "2027-03-11"}}],
                        "rewardNights": {"pointsOnly": {"averageDailyPoints": 50000, "totalPoints": 50000}},
                    },
                    {
                        "ratePlanCode": "IGCOR",
                        "availableStatus": "AVAILABLE",
                        "productUses": [{"inventoryTypeCode": "K1", "numberOfAvailableProducts": 9, "period": {"start": "2027-03-10", "end": "2027-03-11"}}],
                        "totalRate": {"average": {"amountAfterTax": 250.0}},
                    },
                ]
            },
        }]
    }
    _, rows = parse.parse_stay_rates(raw_rates, "2027-03-10", "2027-03-11", 1)
    assert rows[0]["qty"] == 2
    assert rows[0]["award_qty"] == 2
    assert rows[0]["cash_qty"] == 9
    assert rows[0]["room_max_qty"] == 9


def test_ihg_pick_cheapest_cash_mixed_currencies_and_zero_distance():
    # Mixed currencies without FX must NOT compare raw 100 GBP against 150 USD
    mixed = [
        {"code": "A", "cash": 150.0, "cash_usd": 150.0, "currency": "USD"},
        {"code": "B", "cash": 100.0, "cash_usd": None, "currency": "GBP"},
    ]
    cheapest, fx_missing = parse.pick_cheapest_cash(mixed)
    assert cheapest is None and fx_missing is True

    # Single local currency without FX can still summarize within that currency while disclosing fx_missing
    single_local = [
        {"code": "A", "cash": 50000.0, "cash_usd": None, "currency": "JPY"},
        {"code": "B", "cash": 35000.0, "cash_usd": None, "currency": "JPY"},
    ]
    cheapest_jpy, fx_missing_jpy = parse.pick_cheapest_cash(single_local)
    assert cheapest_jpy is not None and cheapest_jpy["code"] == "B" and fx_missing_jpy is True

    # distance_km == 0.0 must sort first, not last
    site_mod = _load_ihg_site()
    dests = load("destinations.json")
    hotels_zero = {
        "data": {
            "getHotels": {
                "hotelInfo": [
                    {"hotelCode": "FAR01", "profile": {"name": "Far"}, "brandInfo": {"brandCode": "HI", "brandName": "HI"}, "distanceFrom": {"kilometers": 5.0}},
                    {"hotelCode": "ZERO1", "profile": {"name": "Zero"}, "brandInfo": {"brandCode": "HI", "brandName": "HI"}, "distanceFrom": {"kilometers": 0.0}},
                ]
            }
        }
    }

    def zero_handler(method, url, kwargs):
        if "destinations" in url:
            return _FakeResp(dests)
        if "/graphql/v1/hotels" in url:
            return _FakeResp(hotels_zero)
        return _FakeResp({"hotels": []})

    res = site_mod.search(_StubCtx(zero_handler), "Tokyo", "2027-03-10", "2027-03-11", sort="distance")
    assert res.rows[0]["code"] == "ZERO1"


def test_ihg_search_fx_cpp_and_empty_hints():
    site_mod = _load_ihg_site()
    dests = load("destinations.json")
    hotels = load("hotels.json")
    summary = load("summary.json")

    def handler(method, url, kwargs):
        if "destinations" in url:
            return _FakeResp(dests)
        if "/graphql/v1/hotels" in url:
            return _FakeResp(hotels)
        if "/availability/v3/hotels/offers" in url:
            return _FakeResp(summary)
        raise AssertionError(f"unexpected {method} {url}")

    ctx = _StubCtx(handler)
    res = site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", sort="cpp")
    assert ctx.fx_calls == 1
    assert res.about["best_cpp"]
    assert all(not n.when_empty for n in res.next)
    cpps = [r["cpp_usd"] for r in res.rows if r["cpp_usd"] is not None]
    assert cpps and cpps == sorted(cpps, reverse=True)

    # Empty filtered result returns consistent fields and empty-only clear-filter Next
    ctx2 = _StubCtx(handler)
    empty_res = site_mod.search(ctx2, "Tokyo", "2027-03-10", "2027-03-11", brand="NoSuchBrand")
    assert empty_res.rows == []
    assert empty_res.fields == res.fields
    assert any(n.when_empty for n in empty_res.next)


def test_ihg_rates_and_calendar_axi():
    site_mod = _load_ihg_site()
    rates_fx = load("rates.json")
    summary_fx = load("summary.json")

    def handler(method, url, kwargs):
        if "/availability/v3/hotels/offers" in url:
            fs = (kwargs.get("params") or {}).get("fieldset", "")
            return _FakeResp(rates_fx if "rateDetails" in fs else summary_fx)
        raise AssertionError(f"unexpected {method} {url}")

    ctx1 = _StubCtx(handler)
    r1 = site_mod.rates(ctx1, "TYOHC", "2027-03-10", "2027-03-11")
    assert "points_total" not in r1.fields
    assert all(not n.when_empty for n in r1.next)

    r2 = site_mod.rates(ctx1, "TYOHC", "2027-03-10", "2027-03-12")
    assert "points_total" in r2.fields

    # Stays > 30 nights omit invalid Next("calendar") hint
    r31 = site_mod.rates(ctx1, "TYOHC", "2027-03-01", "2027-04-01")
    assert all(n.action != "calendar" for n in r31.next)

    r_empty = site_mod.rates(ctx1, "TYOHC", "2027-03-10", "2027-03-11", max_points=100)
    assert r_empty.rows == []
    assert any(n.when_empty for n in r_empty.next)

    # Calendar weekends_only over 2027-03-01..2027-03-07 (Mon..Sun) queries only Fri 03-05 & Sat 03-06
    ctx_cal = _StubCtx(handler)
    cal = site_mod.calendar(ctx_cal, "TYOHC", "2027-03-01", "2027-03-07", weekends_only=True, limit=1)
    assert cal.about["scanned"] == 2
    assert len(ctx_cal.calls) == 2
    assert "points_total" not in cal.fields
    assert any(n.action == "calendar" and n.args.get("limit") == 2 for n in cal.next)
