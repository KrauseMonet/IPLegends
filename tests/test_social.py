"""Follows, blocks, reports, rivalries and Following boards [A344].

The pure rules (head-to-head, a room game's identity, finishing places) need no database. The
rest runs against a REAL Postgres when IPLEGENDS_SCRATCH_DB points at a throwaway, fully
migrated database, each test rolled back.
"""

from __future__ import annotations

import contextlib
import datetime
import os
import pathlib

import pytest
from fastapi.testclient import TestClient

from web import accounts, admin, auth, social
from web.room_match import RoomMatchReplay, RoomResultEntry, RoomStandingRow, room_finish

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only-social-secret")


# --- no database -----------------------------------------------------------------------

def _r(finish=None, champion=False, won=0):
    return {"finish": finish, "champion": champion, "matches_won": won}


def test_finishing_place_decides_when_both_are_known():
    assert social.head_to_head(_r(2), _r(5)) == "win"
    assert social.head_to_head(_r(5), _r(2)) == "loss"
    assert social.head_to_head(_r(3), _r(3)) == "draw"            # two semi losers share 3rd
    # A known place outranks the fallback: the champion flag is not consulted.
    assert social.head_to_head(_r(2, won=1), _r(3, won=9)) == "win"


def test_older_games_fall_back_to_the_title_then_matches_won():
    assert social.head_to_head(_r(None, True, 3), _r(2, False, 9)) == "win"
    assert social.head_to_head(_r(None, False, 3), _r(None, True, 1)) == "loss"
    assert social.head_to_head(_r(None, False, 7), _r(None, False, 5)) == "win"
    assert social.head_to_head(_r(None, False, 5), _r(None, False, 5)) == "draw"


def test_a_room_game_is_its_code_seed_and_run_without_the_seat():
    assert social._game_of("ABCD:123:p1") == social._game_of("ABCD:123:p2") == "ABCD:123"
    assert social._game_of("ABCD:123:p1:run2") == "ABCD:123:run2"
    assert social._game_of("ABCD:123:p1:run2") != social._game_of("ABCD:123:p2")
    assert social._game_of("ABCD:124:p1") != social._game_of("ABCD:123:p1")


def _entry(stage, a, b):
    return RoomResultEntry(stage=stage, result=None, a_pid=a, b_pid=b, home_pid=a, away_pid=b)


def test_finishing_places_in_a_league():
    table = [RoomStandingRow(pid=p, standing=None) for p in "ABCDEFGH"]
    replay = RoomMatchReplay(
        results=[_entry("league", "A", "B"), _entry("Qualifier 1", "A", "B"),
                 _entry("Eliminator", "C", "D"), _entry("Qualifier 2", "B", "C"),
                 _entry("Final", "A", "B")],
        complete=True, table=table, champion_pid="A",
        eliminated_pids=frozenset("BCDEFGH"))
    assert [room_finish(replay, p) for p in "ABCDEFGH"] == [1, 2, 3, 4, 5, 6, 7, 8]


def test_both_semi_losers_share_third_and_a_live_player_has_no_place():
    replay = RoomMatchReplay(
        results=[_entry("Semi-final 1", "A", "D"), _entry("Semi-final 2", "B", "C")],
        eliminated_pids=frozenset("DC"))
    assert room_finish(replay, "D") == room_finish(replay, "C") == 3
    assert room_finish(replay, "A") is None                # still in the final
    q1 = RoomMatchReplay(results=[_entry("Qualifier 1", "A", "B")], eliminated_pids=frozenset())
    assert room_finish(q1, "B") is None                    # a Qualifier 1 loser plays again


def test_the_pages_are_wired():
    js = (ROOT / "web/static/puzzle.js").read_text()
    assert "scope=following" in js and "playerLink(r.username)" in js
    daily = (ROOT / "web/static/daily.js").read_text()
    assert "?scope=following" in daily and "playerLink(b.username)" in daily
    user = (ROOT / "web/static/user.js").read_text()
    assert "/api/players/" in user and "socialReport" in user
    profile = (ROOT / "web/static/profile.js").read_text()
    assert "/api/me/social" in profile and "/api/players?q=" in profile
    assert '"src": "/u/[^/]+"' in (ROOT / "vercel.json").read_text()
    assert "finish=room_match_lib.room_finish(replay, body.player_id)" in (ROOT / "web/app.py").read_text()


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


@needs_pg
def test_following_is_one_way_and_mutual_needs_both(pg):
    a, b = _acc(pg, "so_a"), _acc(pg, "so_b")
    social.follow(pg, a, b)
    social.follow(pg, a, b)                                 # twice is once
    rel = social.relation(pg, a, b)
    assert rel.you_follow and not rel.follows_you and not rel.mutual
    social.follow(pg, b, a)
    assert social.relation(pg, a, b).mutual
    social.unfollow(pg, a, b)
    assert not social.relation(pg, a, b).mutual and social.relation(pg, a, b).follows_you
    with pytest.raises(social.SocialError):
        social.follow(pg, a, a)


@needs_pg
def test_a_block_removes_follows_both_ways_and_stops_new_ones(pg):
    a, b = _acc(pg, "so_blk_a"), _acc(pg, "so_blk_b")
    social.follow(pg, a, b)
    social.follow(pg, b, a)
    social.block(pg, a, b)
    rel = social.relation(pg, a, b)
    assert not rel.you_follow and not rel.follows_you and rel.you_blocked
    with pytest.raises(social.SocialError, match="can't follow"):
        social.follow(pg, b, a)                             # the blocked player
    with pytest.raises(social.SocialError, match="unblock"):
        social.follow(pg, a, b)                             # the blocker
    social.unblock(pg, a, b)
    assert not social.relation(pg, a, b).you_follow         # follows it removed stay removed
    social.follow(pg, b, a)


@needs_pg
def test_search_finds_by_prefix_and_hides_self_and_blocks_both_ways(pg):
    me, x, y, z = (_acc(pg, n) for n in ("so_me", "so_xray", "so_xenon", "so_x_y"))
    social.block(pg, y, me)                                 # they blocked me
    names = [p["username"] for p in social.search(pg, me, "so_x")]
    assert names == ["so_x_y", "so_xray"]                   # shortest first; so_xenon hidden
    assert [p["username"] for p in social.search(pg, me, "so_x_")] == ["so_x_y"]   # _ is literal
    assert social.search(pg, me, "so_me") == []             # not yourself
    assert social.search(pg, me, "s") == []                 # too short to search


@needs_pg
def test_one_open_report_per_player_and_the_admin_closes_it(pg):
    a, b, boss = _acc(pg, "so_rep_a"), _acc(pg, "so_rep_b"), _acc(pg, "so_rep_boss")
    with pytest.raises(social.SocialError):
        social.report(pg, a, b, "rude")
    assert social.report(pg, a, b, "name", "  says  something  ")
    assert not social.report(pg, a, b, "kit")              # the same open report
    open_ = admin.reports(pg)
    mine = [r for r in open_ if r["reporter_id"] == a]
    assert len(mine) == 1 and mine[0]["note"] == "says something" and mine[0]["reported"] == "so_rep_b"
    admin.handle_report(pg, boss, mine[0]["report_id"])
    assert all(r["reporter_id"] != a for r in admin.reports(pg))
    with pytest.raises(admin.AdminError):
        admin.handle_report(pg, boss, mine[0]["report_id"])
    assert social.report(pg, a, b, "kit")                  # a new report once the first is closed


def _game(pg, acc, key, champion=False, won=0, finish=None):
    pg.execute("insert into game_results (account_id, source, natural_key, champion, "
               "matches_played, matches_won, finish) values (%s, 'room', %s, %s, 14, %s, %s)",
               (acc, key, champion, won, finish))


@needs_pg
def test_a_rivalry_counts_only_games_both_saved(pg):
    a, b = _acc(pg, "so_riv_a"), _acc(pg, "so_riv_b")
    _game(pg, a, "R1:1:pa", finish=1, champion=True)
    _game(pg, b, "R1:1:pb", finish=4)                       # a wins on place
    _game(pg, a, "R1:2:pa:run1", finish=6)
    _game(pg, b, "R1:2:pb:run1", finish=2)                  # b wins on place
    _game(pg, a, "R2:7:pa", won=9)
    _game(pg, b, "R2:7:pb", won=9)                          # older, level: drawn, estimated
    _game(pg, a, "R4:8:pa", champion=True, won=3)
    _game(pg, b, "R4:8:pb", won=8)                          # older: the title beats matches won
    _game(pg, a, "R3:3:pa", won=5)                          # only a saved it
    assert social.rivalry(pg, a, b) == {"games": 4, "won": 2, "lost": 1, "drawn": 1, "estimated": 2}
    assert social.rivalry(pg, b, a) == {"games": 4, "won": 1, "lost": 2, "drawn": 1, "estimated": 2}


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
def test_a_player_page_shows_the_card_only_to_a_mutual_follow(api, pg):
    a, b = _acc(pg, "so_page_a"), _acc(pg, "so_page_b")
    _game(pg, a, "P1:1:pa", finish=1, champion=True)
    _game(pg, b, "P1:1:pb", finish=2)
    out = api.get("/api/players/SO_PAGE_B").json()          # signed out, any case
    assert out["username"] == "so_page_b" and out["card"] is None and not out["signed_in"]
    _as(api, a)
    assert api.post("/api/players/so_page_b/follow").status_code == 200
    one_way = api.get("/api/players/so_page_b").json()
    assert one_way["you_follow"] and one_way["card"] is None and one_way["rivalry"] is None
    social.follow(pg, b, a)
    both = api.get("/api/players/so_page_b").json()
    assert both["mutual"] and both["card"] is not None
    assert both["rivalry"] == {"games": 1, "won": 1, "lost": 0, "drawn": 0, "estimated": 0}
    assert api.get("/api/players/so_page_b").headers["cache-control"] == "no-store"
    assert api.get("/api/players/so_page_a").json()["you"]
    assert api.get("/api/players/nobody_at_all_xyz").status_code == 404


@needs_pg
def test_a_blocked_player_cannot_see_the_page_or_follow(api, pg):
    a, b = _acc(pg, "so_hide_a"), _acc(pg, "so_hide_b")
    social.block(pg, a, b)
    _as(api, b)
    assert api.get("/api/players/so_hide_a").status_code == 404
    assert api.post("/api/players/so_hide_a/follow").status_code == 404
    _as(api, a)
    assert api.get("/api/players/so_hide_b").json()["you_blocked"]


@needs_pg
def test_social_routes_need_a_sign_in(api):
    assert api.get("/api/players?q=so").status_code == 401
    assert api.get("/api/me/social").status_code == 401
    assert api.post("/api/players/anyone/follow").status_code == 401
    assert api.get("/api/puzzles/board/guess?scope=following").status_code == 401
    assert api.get("/api/daily/leaderboard?scope=following").status_code == 401


@needs_pg
def test_the_following_puzzle_board_keeps_you_and_your_follows_renumbered(api, pg, monkeypatch):
    me, f1, f2, other = (_acc(pg, n) for n in ("so_bd_me", "so_bd_f1", "so_bd_f2", "so_bd_x"))
    social.follow(pg, me, f1)
    social.follow(pg, me, f2)
    social.follow(pg, other, me)                            # following ME does not count

    def fake_board(conn, game, day, g=None, limit=50, t=None):
        order = [other, f2, me, f1]
        return [{"account_id": acc, "username": f"u{acc}", "kit": None, "points": 100 - i,
                 "solved": True, "elapsed_ms": None, "detail": {}, "rank": i + 1}
                for i, acc in enumerate(order)]
    from web import puzzle_results
    monkeypatch.setattr(puzzle_results, "board", fake_board)
    _as(api, me)
    everyone = api.get("/api/puzzles/board/guess").json()
    assert [r["rank"] for r in everyone["rows"]] == [1, 2, 3, 4]
    mine = api.get("/api/puzzles/board/guess?scope=following")
    assert mine.headers["cache-control"] == "no-store"
    rows = mine.json()["rows"]
    assert [r["username"] for r in rows] == [f"u{f2}", f"u{me}", f"u{f1}"]
    assert [r["rank"] for r in rows] == [1, 2, 3] and rows[1]["you"]


@needs_pg
def test_the_daily_leaderboard_can_be_limited_to_some_accounts(pg):
    from web import daily
    day = datetime.date(2001, 1, 1)
    pg.execute("insert into daily_challenges (challenge_date, seed, scenario_kind, scenario, "
               "deck_fs_ids) values (%s, 1, 'win_by_runs', '{}'::jsonb, '[]'::jsonb)", (day,))
    accs = [_acc(pg, f"so_dl_{i}") for i in range(3)]
    for i, acc in enumerate(accs):
        pg.execute("insert into daily_results (challenge_date, account_id, state, objective_met, "
                   "margin) values (%s, %s, 'x', true, %s)", (day, acc, 10 * (i + 1)))
    everyone = [r["username"] for r in daily.leaderboard(pg, day)]
    assert everyone == ["so_dl_2", "so_dl_1", "so_dl_0"]
    some = [r["username"] for r in daily.leaderboard(pg, day, only={accs[0], accs[2]})]
    assert some == ["so_dl_2", "so_dl_0"]


@needs_pg
def test_the_following_daily_board_route_keeps_you_and_your_follows(api, pg, monkeypatch):
    import types
    import web.app as appmod
    day = datetime.date(2001, 1, 2)
    pg.execute("insert into daily_challenges (challenge_date, seed, scenario_kind, scenario, "
               "deck_fs_ids) values (%s, 1, 'win_by_runs', '{}'::jsonb, '[]'::jsonb)", (day,))
    me, f, x = (_acc(pg, n) for n in ("so_dr_me", "so_dr_f", "so_dr_x"))
    social.follow(pg, me, f)
    for acc, margin in ((me, 5), (f, 9), (x, 20)):
        pg.execute("insert into daily_results (challenge_date, account_id, state, objective_met, "
                   "margin) values (%s, %s, 'x', true, %s)", (day, acc, margin))
    monkeypatch.setattr(appmod.daily_lib, "ensure_day",
                        lambda *a, **k: types.SimpleNamespace(challenge_date=day, scenario=None))
    monkeypatch.setattr(appmod.daily_lib, "outcome_words", lambda *a: "won")
    _as(api, me)
    assert [r["username"] for r in api.get("/api/daily/leaderboard").json()] == [
        "so_dr_x", "so_dr_f", "so_dr_me"]
    mine = api.get("/api/daily/leaderboard?scope=following")
    assert mine.headers["cache-control"] == "no-store"
    assert [(r["username"], r["rank"]) for r in mine.json()] == [("so_dr_f", 1), ("so_dr_me", 2)]
