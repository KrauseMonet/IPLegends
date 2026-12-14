"""Notifications, phase N1 [A382], and the follow prompts that come with it.

The rules run against a REAL Postgres when IPLEGENDS_SCRATCH_DB points at a throwaway, fully
migrated database, each test rolled back: an unread count is a statement about timestamps
and SQL, which a fake connection would only imitate. Inside one transaction now() does not
move, so "later" is written as now() plus an interval.
"""

from __future__ import annotations

import contextlib
import datetime
import os
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from web import accounts, auth, notifications, premium, social

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only-notification-secret")


# --- no database -----------------------------------------------------------------------

def test_the_kinds_are_the_migrations_kinds():
    sql = (ROOT / "migrations/074_notifications.sql").read_text()
    listed = re.search(r"notif_off <@ array\[([^\]]*)\]", sql).group(1)
    assert tuple(re.findall(r"'(\w+)'", listed)) == notifications.KINDS == ("follow", "pass", "news")


def test_the_pages_are_wired():
    auth_js = (ROOT / "web/static/auth.js").read_text()
    render = auth_js[auth_js.index("function renderAuthArea"):auth_js.index("// The modal's chrome")]
    assert "${notifBellHtml()}" in render                       # the bell is drawn
    assert "notifAfterMe();" in auth_js[auth_js.index("async function loadMe"):]
    assert "'/api/notifications/seen'" in auth_js and "'/api/notifications'" in auth_js
    assert "/announcements/latest.json" in auth_js
    # the JS's own list of kinds a player may mute is the server's
    js_kinds = re.findall(r"\['(\w+)', '[^']*'\]|\['(\w+)', \"[^\"]*\"\]",
                          auth_js[auth_js.index("const NOTIF_KINDS"):].split("\n")[0])
    assert tuple(a or b for a, b in js_kinds) == notifications.KINDS
    room = (ROOT / "web/static/room.js").read_text()
    body = room[room.index("function showRoomMatchComplete(m){"):]
    assert "showRoomMatchCompleteBody(m);" in body.split("\n}")[0]
    assert re.search(r"^\s*roomPeopleShow\(", body.split("\n}")[0], re.M)
    assert "/api/rooms/${ROOM_CODE}/people" in room
    assert "followMiniHtml(r.username)" in (ROOT / "web/static/puzzle.js").read_text()
    assert "followMiniHtml(b.username)" in (ROOT / "web/static/daily.js").read_text()


# --- a real Postgres ---------------------------------------------------------------------

@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH)
    conn.execute("select 1")          # an outer transaction, so request savepoints nest in it
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _acc(pg, name):
    return accounts.create_account(pg, name, f"{name}@example.com", "password1").account_id


def _follow(pg, a, b, *, ago: str | None = None, later: str | None = None):
    at = ("now()" if ago is None and later is None
          else f"now() - interval '{ago}'" if ago else f"now() + interval '{later}'")
    pg.execute(f"insert into follows (follower_id, followed_id, created_at) values (%s, %s, {at})",
               (a, b))


def _seen(pg, a, *, later: str | None = None):
    pg.execute("update accounts set notif_seen_at = now()"
               + (f" + interval '{later}'" if later else "") + " where account_id = %s", (a,))


def _pass(pg, a, status, *, utr: str | None = "123456789012", ago: str = "1 hour"):
    approved = status == "approved"
    pg.execute(
        "insert into premium_passes (account_id, kind, amount_rupees, reference, utr, status, "
        f"claimed_at, decided_at, starts_on, ends_on) values (%s, 'season', 249, %s, %s, %s, now(), "
        f"{'null' if status == 'pending' else f'now() - interval {chr(39)}{ago}{chr(39)}'}, %s, %s)",
        (a, premium._new_reference(), utr, status,
         datetime.date(2026, 12, 1) if approved else None,
         datetime.date(2027, 6, 30) if approved else None))


@needs_pg
def test_a_follow_is_unread_until_the_bell_is_opened(pg):
    a, b = _acc(pg, "nt_a"), _acc(pg, "nt_b")
    assert notifications.status(pg, a) == (0, [])
    _follow(pg, b, a)
    assert notifications.status(pg, a) == (1, [])
    assert notifications.status(pg, b) == (0, [])               # following is not news to you
    f = notifications.feed(pg, a)
    assert [(i["kind"], i["username"], i["unread"], i["back"], i["you_follow"]) for i in f["items"]] \
        == [("follow", "nt_b", True, False, False)]
    assert f["items"][0]["text"] == "nt_b followed you." and f["items"][0]["link"] == "/u/nt_b"
    _seen(pg, a)
    assert notifications.status(pg, a)[0] == 0
    assert not notifications.feed(pg, a)["items"][0]["unread"]   # still listed, just read


@needs_pg
def test_a_follow_after_you_looked_is_new_again(pg):
    a, b, c = _acc(pg, "nt_new_a"), _acc(pg, "nt_new_b"), _acc(pg, "nt_new_c")
    _follow(pg, b, a, ago="2 hours")
    _seen(pg, a)
    _follow(pg, c, a, later="1 minute")
    assert notifications.status(pg, a)[0] == 1
    unread = [i["username"] for i in notifications.feed(pg, a)["items"] if i["unread"]]
    assert unread == ["nt_new_c"]
    assert [i["username"] for i in notifications.feed(pg, a)["items"]] == ["nt_new_c", "nt_new_b"]


@needs_pg
def test_followed_back_is_told_to_the_one_who_followed_first(pg):
    a, b = _acc(pg, "nt_back_a"), _acc(pg, "nt_back_b")
    _follow(pg, a, b, ago="3 hours")                  # a follows first
    _follow(pg, b, a, ago="1 hour")                   # b follows back
    to_a = notifications.feed(pg, a)["items"][0]
    assert to_a["back"] and to_a["you_follow"] and "followed you back" in to_a["text"]
    to_b = notifications.feed(pg, b)["items"][0]
    assert not to_b["back"] and to_b["you_follow"] and to_b["text"] == "nt_back_a followed you."


@needs_pg
def test_an_unfollow_or_a_block_takes_the_notification_with_it(pg):
    a, b, c = _acc(pg, "nt_gone_a"), _acc(pg, "nt_gone_b"), _acc(pg, "nt_gone_c")
    _follow(pg, b, a)
    _follow(pg, c, a)
    assert notifications.status(pg, a)[0] == 2
    social.unfollow(pg, b, a)
    social.block(pg, a, c)
    assert notifications.status(pg, a)[0] == 0 and notifications.feed(pg, a)["items"] == []


@needs_pg
def test_only_the_window_is_shown_and_counted(pg):
    a, b, c = _acc(pg, "nt_win_a"), _acc(pg, "nt_win_b"), _acc(pg, "nt_win_c")
    _follow(pg, b, a, ago=f"{notifications.WINDOW_DAYS + 1} days")
    _follow(pg, c, a, ago=f"{notifications.WINDOW_DAYS - 1} days")
    assert notifications.status(pg, a)[0] == 1
    assert [i["username"] for i in notifications.feed(pg, a)["items"]] == ["nt_win_c"]


@needs_pg
def test_the_count_stops_at_the_limit(pg):
    a = _acc(pg, "nt_lim_a")
    for i in range(notifications.LIMIT + 3):
        _follow(pg, _acc(pg, f"nt_lim_{i}"), a)
    assert notifications.status(pg, a)[0] == notifications.LIMIT
    assert len(notifications.feed(pg, a)["items"]) == notifications.LIMIT


@needs_pg
def test_pass_decisions_are_notifications_and_pending_ones_are_not(pg):
    a = _acc(pg, "nt_pass_a")
    _pass(pg, a, "pending")
    assert notifications.status(pg, a)[0] == 0
    _pass(pg, a, "rejected", ago="2 hours")
    _pass(pg, a, "approved", utr=None, ago="1 hour")             # an admin's grant (A338)
    items = notifications.feed(pg, a)["items"]
    assert [i["kind"] for i in items] == ["pass", "pass"]
    assert items[0]["text"] == "You've been given a Season Pass."
    assert "wasn't approved" in items[1]["text"] and items[0]["link"] == "/premium"
    assert notifications.status(pg, a)[0] == 2


@needs_pg
def test_a_paid_pass_reads_as_confirmed_not_given(pg):
    a = _acc(pg, "nt_paid_a")
    _pass(pg, a, "approved")
    assert notifications.feed(pg, a)["items"][0]["text"] == \
        "Your payment was confirmed. Your Season Pass is on."


@needs_pg
def test_a_muted_kind_is_neither_shown_nor_counted(pg):
    a, b = _acc(pg, "nt_mute_a"), _acc(pg, "nt_mute_b")
    _follow(pg, b, a, ago="3 hours")
    _pass(pg, a, "rejected", ago="1 hour")
    assert [i["kind"] for i in notifications.feed(pg, a)["items"]] == ["pass", "follow"]  # newest first
    assert notifications.set_muted(pg, a, "follow", True) == ["follow"]
    assert notifications.status(pg, a) == (1, ["follow"])
    assert [i["kind"] for i in notifications.feed(pg, a)["items"]] == ["pass"]
    assert notifications.set_muted(pg, a, "follow", True) == ["follow"]   # twice is once
    assert notifications.set_muted(pg, a, "pass", True) == ["follow", "pass"]
    assert notifications.status(pg, a)[0] == 0
    assert notifications.set_muted(pg, a, "follow", False) == ["pass"]
    assert notifications.status(pg, a)[0] == 1
    with pytest.raises(notifications.NotificationError):
        notifications.set_muted(pg, a, "chat", True)


@needs_pg
def test_the_database_refuses_an_unknown_kind(pg):
    import psycopg
    a = _acc(pg, "nt_ck_a")
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg.transaction():
            pg.execute("update accounts set notif_off = array['chat'] where account_id = %s", (a,))


# --- routes ------------------------------------------------------------------------------

@pytest.fixture
def api(pg, monkeypatch):
    @contextlib.contextmanager
    def same_conn():
        with pg.transaction():
            yield pg
    import web.app as appmod
    monkeypatch.setattr(appmod, "_db", same_conn)
    monkeypatch.setattr(appmod.db, "connection", same_conn)
    with TestClient(appmod.app) as c:
        yield c


def _as(client, account_id):
    client.cookies.set(auth.COOKIE_NAME, auth.make_session_cookie(account_id))


@needs_pg
def test_the_routes_need_a_sign_in(api):
    assert api.get("/api/notifications").status_code == 401
    assert api.post("/api/notifications/seen").status_code == 401
    assert api.post("/api/notifications/mute", json={"kind": "follow", "muted": True}).status_code == 401
    assert api.get("/api/me/following").status_code == 401
    assert api.get("/api/rooms/ABCD/people").status_code == 401
    me = api.get("/api/auth/me").json()
    assert me["account_id"] is None and me["notif_unread"] == 0


@needs_pg
def test_me_carries_the_count_and_seen_clears_it(api, pg):
    a, b = _acc(pg, "nt_rt_a"), _acc(pg, "nt_rt_b")
    _follow(pg, b, a)
    _as(api, a)
    me = api.get("/api/auth/me").json()
    assert me["notif_unread"] == 1 and me["notif_off"] == []
    r = api.get("/api/notifications")
    assert r.headers["cache-control"] == "no-store"
    item = r.json()["items"][0]
    assert item["username"] == "nt_rt_b" and item["unread"] and item["at"]
    assert api.get("/api/auth/me").json()["notif_unread"] == 1      # reading is not seeing
    assert api.post("/api/notifications/seen").status_code == 200
    assert api.get("/api/auth/me").json()["notif_unread"] == 0
    assert api.post("/api/notifications/mute", json={"kind": "news", "muted": True}).json() == {"off": ["news"]}
    assert api.get("/api/auth/me").json()["notif_off"] == ["news"]
    assert api.post("/api/notifications/mute", json={"kind": "x", "muted": True}).status_code == 400


@needs_pg
def test_following_lists_usernames(api, pg):
    a, b, c = _acc(pg, "nt_fl_a"), _acc(pg, "nt_fl_b"), _acc(pg, "nt_fl_c")
    social.follow(pg, a, c)
    social.follow(pg, a, b)
    social.follow(pg, b, a)                                    # following you does not count
    _as(api, a)
    r = api.get("/api/me/following")
    assert r.json() == {"following": ["nt_fl_b", "nt_fl_c"]}
    assert r.headers["cache-control"] == "no-store"


# --- players you just played -------------------------------------------------------------

def _game(pg, acc, key, minutes_ago=0):
    pg.execute("insert into game_results (account_id, source, natural_key, champion, "
               "matches_played, matches_won, completed_at) values "
               "(%s, 'room', %s, false, 14, 0, now() - make_interval(mins => %s))",
               (acc, key, minutes_ago))


@needs_pg
def test_room_mates_are_the_accounts_in_the_game_you_saved(pg):
    me, b, c, d, e, f, g = (_acc(pg, n) for n in ("nt_rm_me", "nt_rm_b", "nt_rm_c", "nt_rm_d",
                                                   "nt_rm_e", "nt_rm_f", "nt_rm_g"))
    _game(pg, me, "RMX1:42:p1:run1")
    _game(pg, b, "RMX1:42:p2:run1")             # same game: listed
    _game(pg, c, "RMX1:42:p3")                  # same seed, the run before: not this game
    _game(pg, d, "RMX1:41:p4:run1")             # a different seed on the same code
    _game(pg, e, "RMX1:42:p5:run1")             # same game, but blocked
    _game(pg, f, "RMX1:42:p6:run1")             # same game; follows me
    _game(pg, g, "RMX1:42:p7:run1")             # same game, but I blocked them
    social.block(pg, e, me)
    social.block(pg, me, g)
    social.follow(pg, f, me)
    social.follow(pg, me, b)
    got = social.room_mates(pg, me, "RMX1")
    assert [(p["username"], p["you_follow"], p["follows_you"]) for p in got] == \
        [("nt_rm_b", True, False), ("nt_rm_f", False, True)]


@needs_pg
def test_room_mates_follow_your_latest_game_on_the_code(pg):
    me, b, c = _acc(pg, "nt_rl_me"), _acc(pg, "nt_rl_b"), _acc(pg, "nt_rl_c")
    _game(pg, me, "RMX2:7:p1", minutes_ago=90)
    _game(pg, b, "RMX2:7:p2", minutes_ago=90)
    _game(pg, me, "RMX2:8:p1", minutes_ago=5)  # Play again: a new seed, a new game
    _game(pg, c, "RMX2:8:p3", minutes_ago=5)
    assert [p["username"] for p in social.room_mates(pg, me, "RMX2")] == ["nt_rl_c"]


@needs_pg
def test_nobody_learns_who_played_in_a_room_they_did_not_save(api, pg):
    me, b, out = _acc(pg, "nt_rp_me"), _acc(pg, "nt_rp_b"), _acc(pg, "nt_rp_out")
    _game(pg, me, "RMX3:9:p1")
    _game(pg, b, "RMX3:9:p2")
    assert social.room_mates(pg, out, "RMX3") == []
    assert social.room_mates(pg, me, "RMX%") == []            # not a room code
    _as(api, out)
    assert api.get("/api/rooms/RMX3/people").json() == {"people": []}
    _as(api, me)
    r = api.get("/api/rooms/rmx3/people")
    assert [p["username"] for p in r.json()["people"]] == ["nt_rp_b"]
    assert r.headers["cache-control"] == "no-store"
