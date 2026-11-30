"""An admin turns a pass on for any account from its card in the console [A338].

The route's gates need no database; the SQL runs against a REAL Postgres when
IPLEGENDS_SCRATCH_DB points at a throwaway, fully migrated database (each test rolled back).
"""

from __future__ import annotations

import contextlib
import datetime
import os
import pathlib

import pytest
from fastapi.testclient import TestClient

from web import accounts, admin, auth
from web import premium as P

ROOT = pathlib.Path(__file__).resolve().parent.parent
TODAY = datetime.date(2026, 12, 1)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only-grant-secret")
    monkeypatch.setenv(admin.ADMIN_ACCOUNT_IDS, "7")
    from web.app import app
    with TestClient(app) as c:
        yield c


def test_granting_is_404_to_anybody_but_an_admin(client):
    path = "/api/admin/accounts/9/pass"
    assert client.post(path, json={"kind": "season"}).status_code == 404
    assert client.post(path).status_code == 404               # empty body: still 404, not 422
    client.cookies.set(auth.COOKIE_NAME, auth.make_session_cookie(8))
    assert client.post(path, json={"kind": "season"}).status_code == 404


def test_another_admins_account_is_refused_before_any_sql():
    class Raises:
        def execute(self, *a, **k):
            raise AssertionError("no SQL should run")
    os.environ[admin.ADMIN_ACCOUNT_IDS] = "1,2"
    try:
        with pytest.raises(admin.AdminError, match="an admin"):
            admin.grant_pass(Raises(), 1, 2, "season", TODAY)
    finally:
        del os.environ[admin.ADMIN_ACCOUNT_IDS]


def test_the_console_card_offers_and_shows_passes():
    js = (ROOT / "web" / "static" / "admin.js").read_text()
    # with the closing backtick: "/pass" alone is a prefix of the "/password" route
    assert "/api/admin/accounts/${id}/pass`" in js
    assert "a.pass_kinds" in js and "a.passes" in js
    assert "adminRevokePass" in js and "/api/admin/payments/${passId}/revoke" in js


# --- the SQL, against a real Postgres (opt-in) -------------------------------------------

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")


@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH)
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _account(pg, name):
    return accounts.create_account(pg, name, f"{name}@example.com", "password1").account_id


@needs_pg
def test_a_grant_starts_a_pass_today_with_no_payment(pg):
    a, boss = _account(pg, "gift_one"), _account(pg, "gift_admin")
    assert not P.has_premium(pg, a, TODAY)
    row = P.grant(pg, boss, a, "season", TODAY, "  a friend  ")
    assert (row.status, row.utr, row.starts_on, row.ends_on) == (
        "approved", None, TODAY, datetime.date(2027, 6, 30))
    assert row.note == "Granted by admin: a friend"
    assert P.is_granted(row)
    assert P.has_premium(pg, a, TODAY)
    assert not P.has_premium(pg, a, datetime.date(2027, 7, 1))
    (by,), = pg.execute("select decided_by from premium_passes where pass_id = %s",
                        (row.pass_id,))
    assert by == boss
    # a granted pass is not a paid claim, so it never shows in the payments queue
    assert row.pass_id not in [c.row.pass_id for c in P.claims(pg, "approved")]


@needs_pg
def test_a_founder_grant_never_ends_and_revoking_ends_it(pg):
    a, boss = _account(pg, "gift_two"), _account(pg, "gift_admin2")
    row = P.grant(pg, boss, a, "founder", TODAY)
    assert row.ends_on is None and row.note == "Granted by admin"
    assert P.has_premium(pg, a, datetime.date(2040, 1, 1))
    P.revoke(pg, boss, row.pass_id)
    assert not P.has_premium(pg, a, TODAY)


@needs_pg
def test_a_grant_obeys_the_rules_a_sale_does(pg, monkeypatch):
    a, boss = _account(pg, "gift_three"), _account(pg, "gift_admin3")
    with pytest.raises(P.PremiumError, match="unknown pass"):
        P.grant(pg, boss, a, "platinum", TODAY)
    with pytest.raises(P.PremiumError, match="has ended"):
        P.grant(pg, boss, a, "auction", datetime.date(2027, 1, 1))
    P.grant(pg, boss, a, "auction", TODAY)
    P.grant(pg, boss, a, "season", TODAY)              # longer than the auction pass: allowed
    with pytest.raises(P.PremiumError, match="at least as long"):
        P.grant(pg, boss, a, "auction", TODAY)
    with pytest.raises(P.PremiumError, match="at least as long"):
        P.grant(pg, boss, a, "season", TODAY)
    (taken,), = pg.execute("select count(*) from premium_passes "
                           "where kind = 'founder' and status = 'approved'")
    monkeypatch.setitem(P.PASSES, "founder", P.Pass("founder", "Founder Pass", 999, None,
                                                    limit=taken + 1))
    P.grant(pg, boss, a, "founder", TODAY)
    b = _account(pg, "gift_four")
    with pytest.raises(P.PremiumError, match="taken already"):
        P.grant(pg, boss, b, "founder", TODAY)


@needs_pg
def test_the_account_card_lists_passes_and_marks_the_active_one(pg):
    a, boss = _account(pg, "gift_five"), _account(pg, "gift_admin5")
    P.order(pg, a, "founder", TODAY)                    # unpaid order: not a pass, left out
    first = P.grant(pg, boss, a, "auction", TODAY)
    second = P.grant(pg, boss, a, "season", TODAY)
    card = admin.account_detail(pg, a, TODAY)
    assert [p["pass_id"] for p in card["passes"]] == [second.pass_id, first.pass_id]
    assert [p["active"] for p in card["passes"]] == [True, False]
    assert all(p["granted"] for p in card["passes"])
    assert {k["kind"] for k in card["pass_kinds"]} == set(P.PASSES)


@needs_pg
def test_granting_through_the_api(pg, client, monkeypatch):
    @contextlib.contextmanager
    def same_conn():
        yield pg
    import web.app as appmod
    monkeypatch.setattr(appmod, "_db", same_conn)
    monkeypatch.setattr(appmod.db, "connection", same_conn)
    monkeypatch.setattr(appmod, "_today", lambda: TODAY)
    a, boss = _account(pg, "gift_api"), _account(pg, "gift_api_admin")
    monkeypatch.setenv(admin.ADMIN_ACCOUNT_IDS, str(boss))
    client.cookies.set(auth.COOKIE_NAME, auth.make_session_cookie(boss))
    r = client.post(f"/api/admin/accounts/{a}/pass", json={"kind": "season", "note": "hi"})
    assert r.status_code == 200 and r.json()["ends_on"] == "2027-06-30"
    again = client.post(f"/api/admin/accounts/{a}/pass", json={"kind": "season"})
    assert again.status_code == 400 and "at least as long" in again.json()["detail"]
    assert client.post("/api/admin/accounts/999999/pass",
                       json={"kind": "season"}).status_code == 400
    card = client.get(f"/api/admin/accounts/{a}").json()
    assert card["passes"][0]["active"] and card["passes"][0]["note"] == "Granted by admin: hi"
    client.cookies.set(auth.COOKIE_NAME, auth.make_session_cookie(a))
    assert client.get("/api/auth/me").json()["premium"]["kind"] == "season"
