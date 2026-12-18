"""Offline parser and action tests for the World of Hyatt site."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from esum import ArgumentError
import esum.sites.hyatt as site_mod
from esum.sites.hyatt import parse

HERE = Path(__file__).parent


def load(name: str):
    return json.loads((HERE / "fixtures" / name).read_text(encoding="utf-8"))


def test_parse_hotels_directory():
    data = load("hotels.json")
    rows = parse.parse_hotels_directory(data, query="Sapporo")
    assert any(r["code"] == "ctsct" for r in rows)
    ctsct = next(r for r in rows if r["code"] == "ctsct")
    assert ctsct["name"] == "Hyatt Centric Sapporo"
    assert ctsct["brand"] == "Hyatt Centric"
    assert ctsct["category"] == 3
    assert ctsct["country"] == "Japan"

    cat3 = parse.parse_hotels_directory(data, category=3)
    assert all(r["category"] == 3 for r in cat3)

    # Regression: some Hyatt directory rows wrap stateProvince as a dict.
    wrapped = {
        "nycpk": {
            "spiritCode": "nycpk",
            "name": "Park Hyatt New York",
            "brand": {"key": "PARK", "label": "Park Hyatt"},
            "awardCategory": {"key": "8", "label": "8"},
            "location": {
                "city": "New York",
                "stateProvince": {"key": "NY", "label": "New York"},
                "country": {"key": "US", "displayName": "United States"},
            },
        }
    }
    ny_rows = parse.parse_hotels_directory(wrapped, query="New York")
    assert len(ny_rows) == 1 and ny_rows[0]["state"] == "New York"


def test_parse_roomrates_matches_ground_truth():
    meta, rows = parse.parse_roomrates(load("roomrates.json"), nights=1)
    assert meta["status"] == "ok"
    assert meta["currency"] == "JPY"
    by_code = {r["code"]: r for r in rows}
    assert by_code["CLGK"]["points"] == 55000
    assert by_code["CLGK"]["points_total"] == 55000
    assert by_code["CLGK"]["cash"] == 153174.0
    assert by_code["CLGK"]["room"] == "1 King Bed, Club Access"
    assert by_code["CLGT"]["points"] == 55000
    assert by_code["CLGT"]["cash"] == 110544.0


def test_parse_roomrates_sold_out():
    meta, rows = parse.parse_roomrates({"responseInfo": "soldOutHotel", "roomRates": {}}, nights=2)
    assert meta["status"] == "sold_out"
    assert rows == []


def test_parse_avail_days_matches_ground_truth():
    cal = load("avail_days.json")
    dates = [dt.date(2027, 3, d) for d in range(1, 13)]
    rows = parse.parse_avail_days(cal["days"], dates, nights=1, room_type="all")
    by_date = {r["date"]: r for r in rows}
    # 2027-03-01: STANDARD_ROOM 45000 (OFF_PEAK), CLUB 55000
    assert by_date["2027-03-01"]["points"] == 45000
    assert by_date["2027-03-01"]["standard_pts"] == 45000
    assert by_date["2027-03-01"]["club_pts"] == 55000
    assert by_date["2027-03-01"]["level"] == "OFF_PEAK"
    # 2027-03-04: STANDARD_SUITE 66000 also available
    assert by_date["2027-03-04"]["suite_pts"] == 66000
    # 2027-03-10: only CLUB 55000 available (matches roomrates ground truth!)
    assert by_date["2027-03-10"]["standard_pts"] is None
    assert by_date["2027-03-10"]["club_pts"] == 55000
    assert by_date["2027-03-10"]["points"] == 55000
    # 2027-03-11: STANDARD level 55000 standard / 65000 club
    assert by_date["2027-03-11"]["level"] == "STANDARD"
    assert by_date["2027-03-11"]["standard_pts"] == 55000
    assert by_date["2027-03-11"]["club_pts"] == 65000

    # Filter to standard only -> 2027-03-10 becomes SOLD_OUT
    std_rows = parse.parse_avail_days(cal["days"], dates, nights=1, room_type="standard")
    std_by_date = {r["date"]: r for r in std_rows}
    assert std_by_date["2027-03-10"]["status"] == "SOLD_OUT"
    assert std_by_date["2027-03-10"]["points"] is None

    # Multi-night (los=3) mixed OFF_PEAK/STANDARD pointsValue array: sum=185000, avg=61667
    # Gap or non-positive entry within the first `nights` positions must be rejected as SOLD_OUT.
    multi_days = {
        "2027-03-09": {"CLUB": {"pointsLevel": "OFF_PEAK", "pointsValue": [55000, 55000, 65000]}},
        "2027-03-10": {"CLUB": {"pointsLevel": "OFF_PEAK", "pointsValue": [55000, 65000, 65000]}},
        "2027-03-11": {"CLUB": {"pointsLevel": "STANDARD", "pointsValue": [65000, 65000]}},  # only 2 nights < 3
        "2027-03-12": {"STANDARD_ROOM": {"pointsLevel": "OFF_PEAK", "pointsValue": [10000, None, 20000]}},  # gap in night 2
        "2027-03-13": {"STANDARD_ROOM": {"pointsLevel": "OFF_PEAK", "pointsValue": [10000, 0, 20000]}},  # zero in night 2
    }
    m_rows = parse.parse_avail_days(
        multi_days,
        [dt.date(2027, 3, d) for d in (9, 10, 11, 12, 13)],
        nights=3,
        room_type="all",
    )
    m_by = {r["date"]: r for r in m_rows}
    assert m_by["2027-03-09"]["points_total"] == 175000
    assert m_by["2027-03-09"]["points"] == 58333
    assert m_by["2027-03-10"]["points_total"] == 185000
    assert m_by["2027-03-10"]["points"] == 61667
    assert m_by["2027-03-11"]["status"] == "SOLD_OUT"
    assert m_by["2027-03-12"]["status"] == "SOLD_OUT"
    assert m_by["2027-03-12"]["points"] is None
    assert m_by["2027-03-13"]["status"] == "SOLD_OUT"
    assert m_by["2027-03-13"]["points"] is None

    # 2-night probe against [10000, None, 20000] must NOT compress the gap to [10000, 20000]
    gap2 = parse.parse_avail_days(
        {"2027-03-12": {"STANDARD_ROOM": {"pointsLevel": "OFF_PEAK", "pointsValue": [10000, None, 20000]}}},
        [dt.date(2027, 3, 12)],
        nights=2,
        room_type="all",
    )
    assert gap2[0]["status"] == "SOLD_OUT"
    assert gap2[0]["points"] is None


def test_parse_roomrates_with_fx():
    _, rows = parse.parse_roomrates(load("roomrates.json"), nights=1, fx_rates={"JPY": 160.0})
    clgt = next(r for r in rows if r["code"] == "CLGT")
    # 110544 JPY / 160 = $690.90 -> 690.90 * 100 / 55000 = 1.26 cpp
    assert clgt["cash_usd"] == 690.9
    assert clgt["cpp_usd"] == 1.26


def test_validators():
    assert parse.normalize_spirit_code("TYOGH") == "tyogh"
    with pytest.raises(ArgumentError):
        parse.normalize_spirit_code("not valid!")
    with pytest.raises(ArgumentError):
        parse.nights_between("2027-03-10", "2027-03-09")
    with pytest.raises(ArgumentError):
        parse.date_range("2027-01-01", "2027-06-01", max_days=92)


def _load_hyatt_site():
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

        return HttpError(self.status, "https://stub.hyatt", f"HTTP {self.status}")


class _StubCtx:
    def __init__(self, handler, fx_rates=None):
        self._handler = handler
        self._fx = fx_rates if fx_rates is not None else {"JPY": 160.0}
        self.calls: list[str] = []
        self.fx_calls = 0

        class _Http:
            def __init__(self, outer):
                self._outer = outer

            def get(self, url, **kwargs):
                self._outer.calls.append(url)
                return self._outer._handler(url, kwargs)

            def get_json(self, url, **kwargs):
                return self.get(url, **kwargs).json()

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


def test_hyatt_action_validation_before_network():
    site_mod = _load_hyatt_site()
    ctx = _StubCtx(lambda *a: (_ for _ in ()).throw(AssertionError("network must not be called")))
    with pytest.raises(ArgumentError):
        site_mod.hotels(ctx, "   ")
    with pytest.raises(ArgumentError):
        site_mod.hotels(ctx, "Tokyo", category=9)
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "", "2027-03-10", "2027-03-11")
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", adults=0)
    with pytest.raises(ArgumentError):
        site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", kids=-1)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "tyogh", "2027-03-10", "2027-03-11", rooms=0)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "tyogh", "2027-03-10", "2027-03-11", max_cash=-1.0)
    with pytest.raises(ArgumentError):
        site_mod.rates(ctx, "tyogh", "2027-03-10", "2027-03-11", max_cash=float("nan"))
    with pytest.raises(ArgumentError):
        site_mod.calendar(ctx, "tyogh", "2027-03-01", "2027-03-07", weekdays_only=True, weekends_only=True)
    assert ctx.calls == []


def test_hyatt_search_error_handling_and_fx():
    from esum import HttpError, SiteRefused

    site_mod = _load_hyatt_site()
    directory = {
        "tyogh": {
            "spiritCode": "tyogh",
            "name": "Grand Hyatt Tokyo",
            "brand": {"label": "Grand Hyatt"},
            "awardCategory": {"label": "7"},
            "location": {"city": "Tokyo", "country": {"displayName": "Japan"}},
        },
        "tyoph": {
            "spiritCode": "tyoph",
            "name": "Park Hyatt Tokyo",
            "brand": {"label": "Park Hyatt"},
            "awardCategory": {"label": "8"},
            "location": {"city": "Tokyo", "country": {"displayName": "Japan"}},
        },
    }
    rr = load("roomrates.json")

    # Partial failure: tyoph fails with 500, tyogh succeeds
    def partial_handler(url, kwargs):
        if "hotels" in url:
            return _FakeResp(directory)
        if url.endswith("/tyoph"):
            return _FakeResp({"error": "upstream"}, status=500)
        return _FakeResp(rr)

    ctx = _StubCtx(partial_handler)
    res = site_mod.search(ctx, "Tokyo", "2027-03-10", "2027-03-11", sort="cpp")
    assert res.about["errors"] == 1
    assert ctx.fx_calls == 1
    by_code = {r["code"]: r for r in res.rows}
    assert by_code["tyogh"]["status"] == "AVAILABLE"
    assert by_code["tyogh"]["cpp_usd"] is not None
    assert by_code["tyoph"]["status"] == "ERROR"
    assert by_code["tyoph"]["error"]

    # All candidates fail -> re-raises HttpError
    def all_fail_handler(url, kwargs):
        if "hotels" in url:
            return _FakeResp(directory)
        return _FakeResp({"error": "upstream"}, status=500)

    with pytest.raises(HttpError):
        site_mod.search(_StubCtx(all_fail_handler), "Tokyo", "2027-03-10", "2027-03-11")

    # SiteRefused, LoginNeeded, ChallengeError, and HTTP 429/403 abort immediately (never hammer remaining hotels)
    from esum import LoginNeeded

    class ChallengeError(HttpError):
        pass

    for exc_factory in (
        lambda: SiteRefused("blocked"),
        lambda: LoginNeeded("auth required"),
        lambda: ChallengeError(403, "https://stub.hyatt", "kasada challenge"),
        lambda: HttpError(429, "https://stub.hyatt", "rate limited"),
    ):
        calls = []

        def err_handler(url, kwargs, _f=exc_factory, _c=calls):
            _c.append(url)
            if "hotels" in url:
                return _FakeResp(directory)
            raise _f()

        with pytest.raises((SiteRefused, LoginNeeded, ChallengeError, HttpError)):
            site_mod.search(_StubCtx(err_handler), "Tokyo", "2027-03-10", "2027-03-11")
        # Directory + 1 hotel only (did not hammer hotel #2)
        assert len(calls) == 2

    # Unpriced room rows must report SOLD_OUT (never "OK"), and empty partial-scan retains Next(when_empty=True)
    def unpriced_handler(url, kwargs):
        if "hotels" in url:
            return _FakeResp(directory)
        return _FakeResp({"roomRates": {"X": {"roomTypeCode": "X", "roomType": {"title": "Unpriced"}}}})

    unp = site_mod.search(_StubCtx(unpriced_handler), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=1)
    assert unp.rows[0]["status"] == "SOLD_OUT"
    unp_empty = site_mod.search(_StubCtx(unpriced_handler), "Tokyo", "2027-03-10", "2027-03-11", max_hotels=1, points_only=True)
    assert unp_empty.rows == []
    assert any(n.action == "search" and n.args.get("max_hotels") == 2 and n.when_empty for n in unp_empty.next)


def test_hyatt_search_cash_sort_vs_award_room_cash():
    site_mod = _load_hyatt_site()
    directory = {
        "htl01": {
            "spiritCode": "htl01",
            "name": "Hotel Cheap Cash Expensive AwardRoom",
            "brand": {"label": "Hyatt"},
            "awardCategory": {"label": "4"},
            "location": {"city": "Austin", "country": {"displayName": "United States"}},
        },
        "htl02": {
            "spiritCode": "htl02",
            "name": "Hotel Mid Cash",
            "brand": {"label": "Hyatt"},
            "awardCategory": {"label": "4"},
            "location": {"city": "Austin", "country": {"displayName": "United States"}},
        },
    }
    rr1 = {
        "roomRates": {
            "STD": {"roomTypeCode": "STD", "currencyCode": "USD", "roomType": {"title": "Standard"}, "lowestCashRate": 100.0, "lowestPointValue": None},
            "CLB": {"roomTypeCode": "CLB", "currencyCode": "USD", "roomType": {"title": "Club"}, "lowestCashRate": 250.0, "lowestPointValue": 20000},
        },
    }
    rr2 = {
        "roomRates": {
            "STD": {"roomTypeCode": "STD", "currencyCode": "USD", "roomType": {"title": "Standard"}, "lowestCashRate": 175.0, "lowestPointValue": 15000},
        },
    }

    def handler(url, kwargs):
        if "hotels" in url:
            return _FakeResp(directory)
        return _FakeResp(rr1 if url.endswith("/htl01") else rr2)

    res = site_mod.search(_StubCtx(handler), "Austin", "2027-03-10", "2027-03-11", sort="cash", kids=2)
    # htl01 ($100 lowest cash room) MUST rank before htl02 ($175), NOT behind using $250 club room!
    assert [r["code"] for r in res.rows] == ["htl01", "htl02"]
    assert res.rows[0]["cash_usd"] == 100.0
    assert res.rows[0]["award_cash_usd"] == 250.0
    # Like-for-like CPP uses the award room's own $250, not the $100 non-award room: 250*100/20000 = 1.25
    assert res.rows[0]["cpp_usd"] == 1.25
    assert "htl01" in res.about["cheapest_cash"]
    assert any(n.action == "rates" and n.args.get("kids") == 2 for n in res.next)


def test_hyatt_rates_and_calendar_fields():
    site_mod = _load_hyatt_site()
    rr = load("roomrates.json")
    cal_data = load("avail_days.json")

    def handler(url, kwargs):
        if "roomrates" in url:
            return _FakeResp(rr)
        if "avail/days" in url:
            return _FakeResp(cal_data)
        raise AssertionError(url)

    ctx = _StubCtx(handler)
    r1 = site_mod.rates(ctx, "tyogh", "2027-03-10", "2027-03-11")
    assert "points_total" not in r1.fields
    assert all(not n.when_empty for n in r1.next)

    r2 = site_mod.rates(ctx, "tyogh", "2027-03-10", "2027-03-12")
    assert "points_total" in r2.fields

    c_std = site_mod.calendar(ctx, "tyogh", "2027-03-01", "2027-03-07", room_type="standard", weekends_only=True, kids=1)
    assert "standard_pts" not in c_std.fields and "points_total" not in c_std.fields
    assert c_std.about["scanned"] == 2
    assert c_std.about["fetched_days"] == 7
    assert any(n.action == "rates" and n.args.get("kids") == 1 for n in c_std.next)
    c_multi = site_mod.calendar(ctx, "tyogh", "2027-03-01", "2027-03-05", nights=2, room_type="standard")
    assert "points_total" in c_multi.fields
