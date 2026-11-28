"""[A330] Phase 1 of the free-or-paid line: the Almanack what-if SWAP needs a pass, the
Auction Pass, and the ways to find the passes.

The swap lock is checked on the server through the routes themselves. `_pass_status` is the
one seam (it reads the sign-in and asks `has_premium`), so the tests stand in for the account
and the pass there, and one test stands in for a seam that RAISES, to show a request with no
swap never asks at all.
"""

from __future__ import annotations

import datetime
import pathlib
import re

import pytest

from game import real_match as RM
from tools import snapshot_matches
from web import premium as P
from web import replay_routes as R

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"


@pytest.fixture(scope="module")
def real():
    raw = snapshot_matches.read()
    if raw is None:
        pytest.skip("no match snapshot")
    return RM.Doc.of(raw)


@pytest.fixture(scope="module")
def client(real):
    from fastapi.testclient import TestClient
    from web.app import app
    with TestClient(app) as c:
        yield c


def _final(real, year=2016):
    return max((m for m in real.matches.values() if m["year"] == year), key=lambda m: m["day"])["id"]


def _swap_body(client, real):
    mid = _final(real)
    srh, _rcb = client.get(f"/api/almanack/match/{mid}").json()["sides"]
    hayden = client.get("/api/almanack/cards?q=hayden").json()["cards"][0]
    return {"id": mid, "seed": 3, "swaps": [{"fs": srh["fs"], "out": srh["players"][0]["person"],
                                            "in_fs": hayden[0], "in_person": hayden[1]}]}


def _as(monkeypatch, status):
    monkeypatch.setattr(R, "_pass_status", lambda request: status)


# --- the lock ------------------------------------------------------------------------------

def test_no_swap_is_free_and_never_asks_who_you_are(client, real, monkeypatch):
    def ask(request):
        raise AssertionError("a request with no swap asked for the pass")
    monkeypatch.setattr(R, "_pass_status", ask)
    body = {"id": _final(real), "seed": 5}
    assert client.post("/api/almanack/whatif", json=body).status_code == 200
    assert client.post("/api/almanack/odds", json={**body, "swaps": []}).status_code == 200


@pytest.mark.parametrize("route", ["/api/almanack/whatif", "/api/almanack/odds"])
def test_a_swap_signed_out_is_401(client, real, monkeypatch, route):
    body = _swap_body(client, real)
    _as(monkeypatch, "out")
    r = client.post(route, json=body)
    assert r.status_code == 401 and r.json()["detail"] == R.SWAP_SIGN_IN


@pytest.mark.parametrize("route", ["/api/almanack/whatif", "/api/almanack/odds"])
def test_a_swap_without_a_pass_is_403(client, real, monkeypatch, route):
    body = _swap_body(client, real)
    _as(monkeypatch, "none")
    r = client.post(route, json=body)
    assert r.status_code == 403 and r.json()["detail"] == R.SWAP_NEEDS_PASS


def test_a_swap_with_a_pass_plays(client, real, monkeypatch):
    body = _swap_body(client, real)
    _as(monkeypatch, "pass")
    j = client.post("/api/almanack/whatif", json=body).json()
    assert j["swaps"][0].startswith("Matthew Hayden")
    o = client.post("/api/almanack/odds", json=body).json()
    assert o["home_wins"] + o["away_wins"] + o["ties"] == o["runs"]


def test_the_odds_cache_never_answers_a_swap_for_someone_without_a_pass(client, real, monkeypatch):
    body = _swap_body(client, real)
    _as(monkeypatch, "pass")
    assert client.post("/api/almanack/odds", json=body).status_code == 200   # now cached
    _as(monkeypatch, "none")
    assert client.post("/api/almanack/odds", json=body).status_code == 403


def test_the_pass_status_reads_signed_out_without_the_database(monkeypatch):
    from web import db

    class Req:
        cookies = {}

    def boom():
        raise AssertionError("signed out asked the database")
    monkeypatch.setattr(db, "connection", boom)
    assert R._pass_status(Req()) == "out"


# --- the Auction Pass ----------------------------------------------------------------------

def test_the_auction_pass_is_99_until_the_last_day_of_2026():
    a = P.PASSES["auction"]
    assert (a.rupees, a.ends_on, a.limit) == (99, datetime.date(2026, 12, 31), None)


def test_the_auction_pass_cannot_be_bought_after_it_ends():
    a = P.PASSES["auction"]
    assert P.available(a, datetime.date(2026, 12, 31), 0) is None
    assert "ended" in P.available(a, datetime.date(2027, 1, 1), 0)


def test_passes_are_listed_cheapest_first():
    prices = [p.rupees for p in P.PASSES.values()]
    assert prices == sorted(prices)


# --- finding the passes, and the page's own wiring -----------------------------------------

def test_every_page_with_the_shared_footer_links_to_the_passes():
    footer = (ROOT / "web" / "partials" / "footer.html").read_text()
    assert 'href="/premium"' in footer
    for page in STATIC.rglob("*.html"):
        text = page.read_text()
        if "<!-- shell:footer -->" in text:
            assert 'href="/premium">Pass</a>' in text, page


def test_the_account_menu_links_to_the_passes():
    auth = (STATIC / "auth.js").read_text()
    assert 'href="/premium" class="auth-admin auth-passlink"' in auth
    assert "el.innerHTML = `${adminLink}${passLink}" in auth, "the link is built but never drawn"
    assert "new Event('meloaded')" in auth


def test_the_auction_hub_names_the_auction_pass_at_its_real_price():
    hub = (STATIC / "ipl-auction-2027.html").read_text()
    a = P.PASSES["auction"]
    assert f"{a.name}, ₹{a.rupees}" in hub and 'href="/premium"' in hub


def test_the_replay_page_shows_the_lock_on_a_refused_swap_and_redraws_once_it_knows_you():
    js = (STATIC / "replay.js").read_text()
    assert js.count("(e.status === 401 || e.status === 403) ? rpLockHtml()") == 2
    assert re.search(r"if \(!rpHasPass\(\)\)\{\s*box\.innerHTML = rpLockHtml\(\)", js)
    assert "document.addEventListener('meloaded', rpRedrawForPass)" in js


def test_the_free_line_is_written_the_same_on_the_passes_page_and_in_the_terms():
    line = ("The daily challenge, the puzzles, the Almanack&rsquo;s pages, the draft, the auction, "
            "seasons and joining any room are free and will stay free.")
    for name in ("premium.html", "terms.html"):
        text = (STATIC / name).read_text()
        assert line in text, name
        assert "Everything you can play today" not in text and "free today stay" not in text, name
