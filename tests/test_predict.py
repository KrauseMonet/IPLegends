"""Predict the Auction [A379]: the card's rules, scoring, the board, the prize rule, the
results loader, the page's helpers, and the routes against a real Postgres (opt-in,
IPLEGENDS_SCRATCH_DB, each test rolled back).

Numbers are stated by hand rather than read from `game.predict`, so a changed constant
fails here instead of agreeing with itself (A207).
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import pathlib
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from game import predict as pr
from tools import predict_results as tool
from web import accounts, auth

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")

TEAMS = ["CSK", "DC", "GT", "KKR", "LSG", "MI", "PBKS", "RCB", "RR", "SRH"]


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only-predict-secret")
    monkeypatch.setenv("ADMIN_ACCOUNT_IDS", "")
    monkeypatch.delenv("DAILY_RESET_ACCOUNT_ID", raising=False)


def _players():
    out = {f"p{i}": pr.Choice(f"p{i}", f"Player {i}", 30, False) for i in range(20)}
    out["star"] = pr.Choice("star", "Star Man", 200, True)
    out["mid"] = pr.Choice("mid", "Mid Man", 150, False)
    out["cheap"] = pr.Choice("cheap", "Cheap Man", 100, False)
    return out


def _card(**over):
    c = {"biggest": {t: f"p{i}" for i, t in enumerate(TEAMS)}, "record": "p0", "band": 2,
         "sold": 60, "unsold": "star"}
    c.update(over)
    return c


# --- the card ----------------------------------------------------------------------------

def test_a_complete_card_is_accepted_and_normalised():
    got = pr.check(_card(extra="ignored"), _players(), 67)
    assert set(got) == {"biggest", "record", "band", "sold", "unsold"}
    assert got["biggest"]["SRH"] == "p9"


@pytest.mark.parametrize("bad, words", [
    ({"biggest": {t: "p1" for t in TEAMS[:9]}}, "all ten"),
    ({"biggest": {**{t: f"p{i}" for i, t in enumerate(TEAMS)}, "GT": "p0"}}, "already your pick"),
    ({"biggest": {**{t: f"p{i}" for i, t in enumerate(TEAMS)}, "GT": "nobody"}}, "GT"),
    ({"record": "nobody"}, "record"),
    ({"band": 5}, "band"), ({"band": -1}, "band"), ({"band": True}, "band"), ({"band": "2"}, "band"),
    ({"sold": 68}, "between 0 and 67"), ({"sold": -1}, "between"), ({"sold": 6.5}, "between"),
    ({"unsold": "cheap"}, "unsold star"),     # reserve ₹1 cr: not a star
    ({"unsold": None}, "unsold star"),
])
def test_an_incomplete_or_illegal_card_is_refused(bad, words):
    with pytest.raises(pr.PredictError, match=words):
        pr.check(_card(**bad), _players(), 67)


def test_the_star_threshold_is_one_and_a_half_crore():
    assert pr.check(_card(unsold="mid"), _players(), 67)["unsold"] == "mid"


# --- scoring -----------------------------------------------------------------------------

def _res(sales, withdrawn=()):
    return pr.Results(tuple(sales), frozenset(withdrawn))


def test_the_card_is_out_of_200():
    assert pr.MAX_POINTS == 200


def test_a_perfect_card_scores_200():
    sales = [(f"p{i}", t, 500 + i) for i, t in enumerate(TEAMS)]
    sales += [(f"q{i}", "CSK", 100) for i in range(50)]          # 60 sold
    sales[0] = ("p0", "CSK", 2100)                               # the record, band 2
    s = pr.score(_card(), _res(sales))
    assert s.points == 200 and s.sold_off == 0


def test_each_part_scores_what_the_rules_say():
    # Only CSK's pick is right; the record is someone else's at ₹25.5 cr (band 3).
    sales = [("p0", "CSK", 900), ("x", "DC", 2550), ("p5", "MI", 50), ("y", "MI", 800)]
    s = pr.score(_card(sold=6), _res(sales))     # 4 sold: 2 out -> 30 - 6
    assert s.biggest["CSK"] and not s.biggest["MI"] and not s.biggest["DC"]
    assert not s.record and not s.band
    assert s.sold == 24 and s.sold_off == 2
    assert s.unsold                                  # 'star' never sold
    assert s.points == 10 + 24 + 20


def test_the_number_sold_bottoms_out_at_zero():
    s = pr.score(_card(sold=60), _res([("a", "CSK", 100)] * 1))
    assert s.sold == 0 and s.sold_off == 59


def test_ties_count_every_player_at_the_top_price():
    sales = [("p0", "CSK", 1000), ("z", "CSK", 1000), ("p1", "DC", 1000)]
    s = pr.score(_card(record="z"), _res(sales))
    assert s.biggest["CSK"] and s.biggest["DC"] and s.record


def test_a_team_that_buys_nobody_scores_nobody():
    s = pr.score(_card(), _res([("x", "CSK", 100)]))
    assert not any(s.biggest[t] for t in TEAMS if t != "CSK")


def test_a_withdrawn_player_is_neither_sold_nor_unsold():
    s = pr.score(_card(), _res([("x", "CSK", 100)], withdrawn={"star"}))
    assert not s.unsold


@pytest.mark.parametrize("lakh, band", [(1499, 0), (1500, 1), (1999, 1), (2000, 2),
                                        (2499, 2), (2500, 3), (2999, 3), (3000, 4), (9000, 4)])
def test_price_bands_include_their_lower_edge(lakh, band):
    assert pr.band_of(lakh) == band


def test_the_record_band_is_judged_on_the_top_price():
    s = pr.score(_card(band=1), _res([("x", "CSK", 1500), ("y", "DC", 1400)]))
    assert s.band
    s = pr.score(_card(band=0), _res([("x", "CSK", 1500), ("y", "DC", 1400)]))
    assert not s.band


# --- the board and the prize -------------------------------------------------------------

def _entry(i, card, saved=0.0, admin=False, founder=False):
    return pr.Entry(i, f"u{i}", card, saved, admin=admin, founder=founder)


def _field_of(n, admins=(), founders=()):
    """n entries; entry i guesses sold = 60 - i, so lower ids rank higher."""
    return [_entry(i, _card(sold=60 - i), saved=float(i), admin=i in admins,
                   founder=i in founders) for i in range(n)]


RES = _res([(f"s{i}", "CSK", 100) for i in range(60)])


def test_the_board_ranks_on_points_then_sold_then_save_time():
    a = _entry(1, _card(sold=58), saved=5.0)      # 2 out: 24
    b = _entry(2, _card(sold=62), saved=1.0)      # 2 out: 24, saved earlier
    c = _entry(3, _card(sold=60), saved=9.0)      # exact: 30
    board = pr.board([a, b, c], RES)
    assert [p.entry.account_id for p in board] == [3, 2, 1]
    assert [p.rank for p in board] == [1, 2, 3]


def test_the_closer_sold_guess_beats_an_earlier_save():
    # Both score 0 for the number sold, so points tie; the closer guess still wins,
    # though the other was saved first.
    near = _entry(1, _card(sold=48), saved=9.0)     # 12 out
    far = _entry(2, _card(sold=40), saved=1.0)      # 20 out
    assert [p.entry.account_id for p in pr.board([far, near], RES)] == [1, 2]


def test_twenty_entries_win_nothing_and_twenty_one_switch_the_prizes_on():
    assert not any(p.prize for p in pr.board(_field_of(20), RES))
    won = [p.entry.account_id for p in pr.board(_field_of(21), RES) if p.prize]
    assert won == [0, 1, 2]


def test_admins_neither_win_nor_count_toward_the_twenty():
    entries = _field_of(21, admins={0})
    assert pr.counted(entries) == 20 and not pr.prize_on(entries)
    entries = _field_of(22, admins={0})
    won = [p.entry.account_id for p in pr.board(entries, RES) if p.prize]
    assert won == [1, 2, 3]


def test_a_founder_pass_holder_hands_the_prize_on():
    won = [p.entry.account_id for p in pr.board(_field_of(25, founders={1}), RES) if p.prize]
    assert won == [0, 2, 3]
    # and still counts toward the twenty: only admins do not
    assert pr.counted(_field_of(21, founders={1})) == 21


# --- the results loader ------------------------------------------------------------------

PLAYERS = [{"id": "a1", "name": "Ben Stokes"}, {"id": "a2", "name": "Shai  Hope"},
           {"id": "a3", "name": "Dup"}, {"id": "a4", "name": "dup"}]


def test_the_loader_matches_names_and_ids():
    res = tool.parse([{"name": "ben stokes", "team": "csk", "price_lakh": "1525", "status": "sold"},
                      {"name": "x", "person_id": "a3", "team": "MI", "price_lakh": "30"},
                      {"name": "Shai Hope", "status": "withdrawn"}], PLAYERS)
    assert res.sales == (("a1", "CSK", 1525), ("a3", "MI", 30))
    assert res.withdrawn == {"a2"}


@pytest.mark.parametrize("row, words", [
    ({"name": "Nobody", "team": "CSK", "price_lakh": "30"}, "matches 0"),
    ({"name": "Dup", "team": "CSK", "price_lakh": "30"}, "matches 2"),
    ({"name": "Ben Stokes", "team": "XYZ", "price_lakh": "30"}, "not one of"),
    ({"name": "Ben Stokes", "team": "CSK", "price_lakh": "1.5"}, "whole number"),
    ({"name": "Ben Stokes", "team": "CSK", "price_lakh": "0"}, "has a price"),
    ({"name": "Ben Stokes", "team": "CSK", "price_lakh": "30", "status": "maybe"}, "sold or withdrawn"),
    ({"name": "", "person_id": "zz", "team": "CSK", "price_lakh": "30"}, "no player"),
])
def test_the_loader_refuses_a_row_it_cannot_place(row, words):
    with pytest.raises(tool.ResultsError, match=words):
        tool.parse([row], PLAYERS)


def test_the_loader_refuses_a_player_twice():
    rows = [{"name": "Ben Stokes", "team": "CSK", "price_lakh": "30"},
            {"name": "Ben Stokes", "team": "DC", "price_lakh": "40"}]
    with pytest.raises(tool.ResultsError, match="twice"):
        tool.parse(rows, PLAYERS)


def test_results_survive_a_round_trip_through_json():
    res = _res([("a", "CSK", 100), ("b", "DC", 2000)], {"c"})
    assert pr.Results.from_doc(json.loads(json.dumps(res.to_doc()))) == res


def test_the_real_list_is_the_field():
    from web import predict as store
    choices, rows, teams, places = store.field()
    assert len(choices) == 280 and places == 68
    assert [t["short"] for t in teams] == TEAMS
    assert sum(c.reserve >= 150 for c in choices.values()) == 31   # Fraser-McGurk (₹2 cr) withdrew [A381]
    assert all(t["crest"] for t in teams)


# --- the page ----------------------------------------------------------------------------

NODE = shutil.which("node")


def _js(expr: str):
    src = (STATIC / "predict.js").read_text()
    prog = src + f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", prog], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_page_counts_fourteen_answers_and_builds_only_a_whole_card():
    half = {"biggest": {"CSK": "a"}, "record": "b", "band": 0, "sold": None, "unsold": None}
    assert _js(f"prAnswered({json.dumps(half)})") == 3
    assert _js(f"prBuild({json.dumps(half)})") is None
    whole = {"biggest": {t: t.lower() for t in TEAMS}, "record": "r", "band": 3, "sold": 0,
             "unsold": "u", "junk": 1}
    built = _js(f"prBuild({json.dumps(whole)})")
    assert built["sold"] == 0 and built["band"] == 3 and "junk" not in built


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_page_flags_the_second_team_given_the_same_player():
    d = {"biggest": {"CSK": "a", "DC": "b", "GT": "a"}}
    assert _js(f"[...prDuplicates({json.dumps(d)})]") == ["GT"]


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_the_page_words_prices_and_the_time_left():
    assert _js("[prCrore(30), prCrore(1525), prCrore(2000), prCrore(1550)]") == \
        ["₹30L", "₹15.25 cr", "₹20 cr", "₹15.5 cr"]
    lock = "2026-12-16T05:00:00+00:00"
    t = datetime.datetime(2026, 12, 16, 3, 30, tzinfo=datetime.timezone.utc).timestamp() * 1000
    assert _js(f"[prCloseText('{lock}', {t}), prCloseText('{lock}', {t} + 6e6)]") == \
        ["1h 30m", "Closed"]


def test_the_page_is_served_linked_and_states_the_prize_rule():
    assert "/ipl-auction-2027/predict" in {getattr(r, "path", None) for r in
                                           __import__("web.app", fromlist=["app"]).app.routes}
    routes = json.loads((ROOT / "vercel.json").read_text())["routes"]
    assert any(r.get("src") == "/ipl-auction-2027/predict"
               and r["dest"] == "/web/static/predict.html" for r in routes)
    assert "https://fineleg.app/ipl-auction-2027/predict<" in (STATIC / "sitemap.xml").read_text()
    assert 'href="/ipl-auction-2027/predict"' in (STATIC / "ipl-auction-2027.html").read_text()
    page = (STATIC / "predict.html").read_text()
    assert "only if more than 20 people have entered" in page
    assert "Top 3 win a Founder Pass" in page
    assert 'id="contests"' in (STATIC / "terms.html").read_text()


# --- a real Postgres ---------------------------------------------------------------------

@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH)
    conn.execute("select 1")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _acc(pg, name):
    return accounts.create_account(pg, name, f"{name}@example.com", "password1").account_id


def _open(pg):
    pg.execute("update predict_contests set lock_at = now() + interval '1 day', results = null "
               "where contest_id = 'ipl2027'")


def _shut(pg):
    pg.execute("update predict_contests set lock_at = now() - interval '1 minute' "
               "where contest_id = 'ipl2027'")


@needs_pg
def test_saving_replaces_the_card_and_stops_at_the_lock(pg):
    from web import predict as store
    _open(pg)
    me = _acc(pg, "prsave")
    assert store.save(pg, me, _card())
    assert store.save(pg, me, _card(sold=12))
    assert store.card_of(pg, me)["sold"] == 12
    (n,), = pg.execute("select count(*) from predictions where account_id = %s", (me,))
    assert n == 1
    _shut(pg)
    assert not store.save(pg, me, _card(sold=40))
    assert store.card_of(pg, me)["sold"] == 12


@needs_pg
def test_entries_know_admins_and_founders(pg, monkeypatch):
    from web import predict as store
    _open(pg)
    a, b, c = _acc(pg, "pradm"), _acc(pg, "prfnd"), _acc(pg, "prnor")
    for x in (a, b, c):
        store.save(pg, x, _card())
    monkeypatch.setenv("ADMIN_ACCOUNT_IDS", str(a))
    pg.execute("insert into premium_passes (account_id, kind, amount_rupees, reference, status, "
               "decided_at, starts_on, ends_on) values (%s, 'founder', 999, 'PRTSTX', "
               "'approved', now(), current_date, null)", (b,))
    pg.execute("insert into premium_passes (account_id, kind, amount_rupees, reference, status) "
               "values (%s, 'founder', 999, 'PRTSTY', 'pending')", (c,))   # ordered, not paid
    ents = {e.account_id: e for e in store.entries(pg)}
    assert ents[a].admin and not ents[a].founder
    assert ents[b].founder and not ents[b].admin
    assert not ents[c].admin and not ents[c].founder
    mine = {a, b, c}
    assert sum(not e.admin for e in store.entries(pg) if e.account_id in mine) == 2


@needs_pg
def test_results_load_and_clear(pg):
    from web import predict as store
    store.set_results(pg, RES)
    assert store.contest(pg).results == RES and store.contest(pg).results_at is not None
    store.set_results(pg, None)
    assert store.contest(pg).results is None and store.contest(pg).results_at is None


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


def _real_card():
    from web import predict as store
    choices, rows, _teams, _places = store.field()
    ids = [r["id"] for r in rows]
    star = next(r["id"] for r in rows[20:] if r["reserve"] >= 150)
    return {"biggest": {t: ids[i] for i, t in enumerate(TEAMS)}, "record": ids[10],
            "band": 2, "sold": 55, "unsold": star}


@needs_pg
def test_the_api_enters_a_card_and_closes_it(api, pg):
    _open(pg)
    assert api.post("/api/predict", json={"answers": _real_card()}).status_code == 401
    me = _acc(pg, "prapi")
    _as(api, me)
    bad = _real_card(); bad["sold"] = 99
    r = api.post("/api/predict", json={"answers": bad})
    assert r.status_code == 400 and "between 0 and 68" in r.json()["detail"]
    r = api.post("/api/predict", json={"answers": _real_card()})
    assert r.status_code == 200
    got = api.get("/api/predict").json()
    assert got["card"]["sold"] == 55 and not got["locked"] and got["crowd"] is None
    assert got["places"] == 68 and len(got["players"]) == 280
    assert api.get("/api/predict/board").json()["ready"] is False
    _shut(pg)
    assert api.post("/api/predict", json={"answers": _real_card()}).status_code == 409
    got = api.get("/api/predict").json()
    assert got["locked"] and got["crowd"]["cards"] >= 1


@needs_pg
def test_the_board_after_results_shows_names_not_ids(api, pg):
    from web import predict as store
    _open(pg)
    me = _acc(pg, "prboard")
    card = _real_card()
    store.save(pg, me, card)
    store.set_results(pg, pr.Results(((card["biggest"]["CSK"], "CSK", 2600),)))
    _as(api, me)
    b = api.get("/api/predict/board").json()
    assert b["ready"] and b["me"]["name"] == "prboard"
    assert "account_id" not in json.dumps(b)
    mine = api.get("/api/predict").json()["score"]
    # CSK right (10), the record wrong (another player), band 3 wrong (picked 2),
    # 1 sold against 55 (0), the star unsold (20)
    assert mine["points"] == 30 and mine["biggest"]["CSK"]


@needs_pg
def test_admin_routes_are_hidden_and_move_the_lock(api, pg, monkeypatch):
    me = _acc(pg, "pradmin")
    _as(api, me)
    assert api.get("/api/admin/predict").status_code == 404
    assert api.post("/api/admin/predict/lock", json={"at": "2026-12-16T10:00+05:30"}).status_code == 404
    monkeypatch.setenv("ADMIN_ACCOUNT_IDS", str(me))
    assert api.post("/api/admin/predict/lock", json={"at": "2026-12-16T10:00"}).status_code == 400
    assert api.post("/api/admin/predict/lock", json={"at": "2026-12-16T10:00+05:30"}).status_code == 200
    from web import predict as store
    assert store.contest(pg).lock_at == datetime.datetime(2026, 12, 16, 4, 30, tzinfo=datetime.timezone.utc)
    assert api.get("/api/admin/predict").json()["min_entries"] == 20


def test_the_page_sends_its_card_as_json():
    """A199's trap: a POST without the JSON content type is a 422 before any rule runs,
    and the API tests cannot see it because the test client sets the header itself."""
    src = (STATIC / "predict.js").read_text()
    save = src[src.index("async function prSave("):src.index("async function prLoad(")]
    assert "prBuild" in save
    assert "'Content-Type': 'application/json'" in save
