"""Offline tests for Offer.love's My Offers page script (myoffers.js), run under Node against a
stand-in page: a body text, the sign-in and sign-out buttons, and an IndexedDB store loaded from a
scrubbed fixture. Skipped where Node isn't installed."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
SCRIPT = HERE.parent / "myoffers.js"
STORE = HERE / "fixtures" / "my_offers_store.json"
NODE = shutil.which("node")

# A page with just what myoffers.js touches, in a context of its own (no fetch, no require, none of
# the harness's names). The store answers a tick later and in key order, as IndexedDB does, hands
# out structured clones, and refuses any transaction that isn't readonly.
HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const {script, body, databases, store, signedIn, timeoutMs} = JSON.parse(fs.readFileSync(0, "utf8"));
const button = (shown) => (shown ? {offsetParent: {}} : null);
const later = (result) => {
  const req = {};
  setTimeout(() => { req.result = result; req.onsuccess && req.onsuccess(); }, 0);
  return req;
};
const names = store ? ["OFFER_LOVE_OFFERS_DATA_PERSONAL"] : [];
const db = {
  objectStoreNames: {contains: (n) => names.includes(n)},
  transaction: (name, mode) => {
    if (mode !== "readonly") throw new Error("transaction mode " + mode);
    if (!names.includes(name)) throw new Error("NotFoundError: " + name);
    return {objectStore: (n) => {
      if (n !== name) throw new Error("store " + n + " outside the transaction");
      return {get: (k) => later(structuredClone(store[k])), getAllKeys: () => later(Object.keys(store).sort())};
    }};
  },
  close: () => {},
};
const page = {
  document: {
    body: {innerText: body},
    getElementById: (id) => id === "logout-btn" ? button(signedIn) : id === "login-btn" ? button(!signedIn) : null,
  },
  indexedDB: {
    databases: async () => databases.map((name) => ({name, version: 2})),
    open: (name) => {
      if (!databases.includes(name)) throw new Error("opened missing database " + name);
      return later(db);
    },
  },
  setTimeout, Date, Promise, Object, String, Array, JSON, Error,
};
const fn = vm.runInNewContext(fs.readFileSync(script, "utf8"), vm.createContext(page));
fn({timeout_ms: timeoutMs}).then((out) => process.stdout.write(JSON.stringify(out)),
                                 (err) => { console.error(err); process.exit(1); });
"""

pytestmark = pytest.mark.skipif(NODE is None, reason="Node isn't installed")


@pytest.fixture(scope="module")
def harness(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("offerlove") / "harness.js"
    path.write_text(HARNESS, encoding="utf-8")
    return path


@pytest.fixture
def fix() -> dict:
    return json.loads(STORE.read_text(encoding="utf-8"))


def run(harness: Path, body: str, store: dict | None, signed_in: bool = True, timeout_ms: int = 300,
        databases: tuple[str, ...] = ("OFFER_LOVE_DB",)) -> dict:
    arg = json.dumps({"script": str(SCRIPT), "body": body, "databases": list(databases), "store": store,
                      "signedIn": signed_in, "timeoutMs": timeout_ms})
    done = subprocess.run([NODE, str(harness)], input=arg, capture_output=True, text=True, encoding="utf-8",
                          timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_reads_the_library_key_not_the_stale_offers_data(harness, fix):
    out = run(harness, fix["body_ready"], fix["store"])
    assert out["signed_in"] and not out["signed_out"] and out["synced"]
    assert out["header"] == "3 offers from 2 merchants"
    assert out["updated"] == "2026-12-11T04:09:30.934Z"
    assert sorted((o["merchant"], o["cardNumber"]) for o in out["offers"]) == [
        ("calvinklein", "1111"), ("calvinklein", "2222"), ("chewy", "33333")]


def test_hands_back_only_the_listed_fields(harness, fix):
    first = next(o for o in run(harness, fix["body_ready"], fix["store"])["offers"] if o["cardNumber"] == "1111")
    assert first == {"merchant": "calvinklein", "bank": "Chase", "merchantName": "Calvin Klein",
                     "domainSld": "calvinklein", "title": "15% cash back Spend $75 or more",
                     "details": "Earn 15% cash back with a $15 cash back maximum.",
                     "expiresAt": "2027-01-01T04:59:59.000Z", "startedAt": "2026-11-30T05:00:00.000Z",
                     "cardNumber": "1111", "accountLabel": "Freedom Flex", "offerStatus": "ACTIVE",
                     "activationRequired": True, "isActivated": False}


def other_account(fix: dict, version: str) -> dict:
    """The fixture's store plus an earlier account's library entry, which sorts first."""
    other = {"uid": "aaa@example.com", "version": version, "digest": {},
             "data": {"othershop": [{"bank": "Amex", "merchantName": "Other Shop", "title": "Other",
                                     "expiresAt": "2027-01-01T04:59:59.000Z", "cardNumber": "99999"}]}}
    return {"library:aaa@example.com": other, **fix["store"]}


def test_takes_the_signed_in_users_library_when_another_account_left_one(harness, fix):
    store = other_account(fix, "2026-12-12T00:00:00.000Z")  # newer, but not the signed-in user's
    out = run(harness, fix["body_ready"], store)
    assert {o["merchant"] for o in out["offers"]} == {"calvinklein", "chewy"}


def test_takes_the_newest_library_when_the_page_names_no_user(harness, fix):
    store = other_account(fix, "2026-12-12T00:00:00.000Z")
    out = run(harness, "My Offers\nYour offers are ready\n1 offer from 1 merchant", store)
    assert [o["merchant"] for o in out["offers"]] == ["othershop"]


def test_skips_a_library_entry_without_data(harness, fix):
    store = {"library:aaa@example.com": {"uid": "aaa@example.com", "version": "2026-12-12T00:00:00.000Z"},
             **fix["store"]}
    out = run(harness, "My Offers\nYour offers are ready\n3 offers from 2 merchants", store)
    assert {o["merchant"] for o in out["offers"]} == {"calvinklein", "chewy"}


def test_falls_back_to_offers_data_without_a_library_key(harness, fix):
    store = {k: v for k, v in fix["store"].items() if not k.startswith("library:")}
    out = run(harness, fix["body_synced"], store)
    assert out["synced"]
    assert [(o["merchant"], o["title"]) for o in out["offers"]] == [("oldshop", "Spend $50 or more, earn $10 back")]
    assert out["updated"] == "2026-12-07T03:56:41.000Z"


def test_a_page_that_never_says_ready_still_returns_what_it_stored(harness, fix):
    out = run(harness, "My Offers\nLoading your offers…\n3 offers from 2 merchants", fix["store"], timeout_ms=100)
    assert not out["synced"] and len(out["offers"]) == 3


def test_a_missing_database_or_store_gives_no_offers_and_creates_nothing(harness, fix):
    assert run(harness, fix["body_ready"], fix["store"], databases=())["offers"] is None
    assert run(harness, fix["body_ready"], None)["offers"] is None


def test_signed_out_returns_no_offers(harness, fix):
    out = run(harness, "My Offers\nSign in", fix["store"], signed_in=False)
    assert out["signed_out"] and not out["signed_in"] and out["offers"] is None
