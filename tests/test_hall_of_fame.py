"""The Hall of Fame [A388].

The rules -- ranking, ties, who is in the field, the windows, the achievements -- are pure and
tested on hand-built rows, each built so the rule under test is the one that decides. The
loader runs against a REAL Postgres when IPLEGENDS_SCRATCH_DB points at a throwaway, fully
migrated database, each test rolled back: its rarity counts and rare days are checked against
the puzzle boards' own functions, which share no code with it.
"""

from __future__ import annotations

import datetime as dt
import os
import pathlib

import pytest

from game import hall_of_fame as hof

ROOT = pathlib.Path(__file__).resolve().parent.parent
UTC = dt.timezone.utc
SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")


def at(day: int, hour: int = 12, month: int = 11) -> dt.datetime:
    return dt.datetime(2026, month, day, hour, tzinfo=UTC)


def d(day: int, month: int = 11) -> dt.date:
    return dt.date(2026, month, day)


def data(n: int = 8, field=None, **rows) -> hof.Data:
    players = {i: hof.Player(i, f"p{i}") for i in range(1, n + 1)}
    return hof.Data(players=players, field=set(players) if field is None else set(field), **rows)


def board(sections, key) -> hof.Board:
    return next(b for s in sections for b in s.boards if b.key == key)


def top(sections, key):
    return [(r, e.account_id, e.value) for r, e in board(sections, key).top()]


def room(acc, day, champion=False, finish=None, hour=12):
    return hof.Game(acc, "room", champion, finish, at(day, hour))


# --- ranking ------------------------------------------------------------------------------------

def test_ties_share_a_rank_and_the_first_to_get_there_is_listed_first():
    games = [room(1, 3, True), room(1, 4, True),          # p1 reached two titles on the 4th
             room(2, 1, True), room(2, 2, True),          # p2 reached two titles on the 2nd
             room(3, 5, True)]
    assert top(hof.sections(data(games=games)), "room_titles") == [(1, 2, 2), (1, 1, 2), (3, 3, 1)]


def test_a_tie_for_fifth_shows_every_tied_player_but_never_more_than_the_cap():
    games = [room(1, 1, True), room(1, 2, True), room(1, 3, True)]       # p1: 3 titles
    games += [room(2, 1, True), room(2, 2, True)]                        # p2: 2 titles
    games += [room(i, 1 + i % 3, True) for i in range(3, 15)]            # twelve on 1 title
    s = hof.sections(data(n=14, games=games))
    rows = top(s, "room_titles")
    assert [r for r, _, _ in rows][:3] == [1, 2, 3]
    assert len(rows) == hof.SHOW_MAX and all(r == 3 for r, _, _ in rows[2:])
    # Without the cap, all twelve tied players would show.
    assert sum(1 for r, _ in board(s, "room_titles").ranked() if r <= hof.TOP) == 14


def test_sixth_is_not_shown_when_fifth_is_not_tied():
    games = [room(i, j, True) for i in range(1, 7) for j in range(1, 8 - i)]   # p1 6 ... p6 1
    rows = top(hof.sections(data(games=games)), "room_titles")
    assert [a for _, a, _ in rows] == [1, 2, 3, 4, 5]


# --- who is in the field ------------------------------------------------------------------------

def test_a_player_off_the_field_is_on_no_board():
    games = [room(1, 1, True), room(1, 2, True), room(2, 1, True)]
    s = hof.sections(data(field={2, 3}, games=games))
    assert top(s, "room_titles") == [(1, 2, 1)]
    assert all(e.account_id != 1 for sec in s for b in sec.boards for e in b.entries)


def test_a_day_an_excluded_player_won_goes_to_whoever_came_next():
    dailies = [hof.Daily(1, d(1), True, 50, 0, at(1)),        # the admin, best of the day
               hof.Daily(2, d(1), True, 10, 0, at(1)),
               hof.Daily(3, d(1), False, -5, 99, at(1, 9))]
    assert top(hof.sections(data(dailies=dailies)), "daily_wins") == [(1, 1, 1)]
    assert top(hof.sections(data(field={2, 3}, dailies=dailies)), "daily_wins") == [(1, 2, 1)]


def test_the_daily_winner_follows_the_daily_boards_own_order():
    # Meeting the objective beats any margin; then margin; then bonus; then who finished first.
    rows = [hof.Daily(1, d(1), False, 99, 99, at(1, 8)),
            hof.Daily(2, d(1), True, 5, 0, at(1, 9)),
            hof.Daily(3, d(1), True, 5, 3, at(1, 10)),
            hof.Daily(4, d(2), True, 5, 3, at(2, 10)),
            hof.Daily(5, d(2), True, 5, 3, at(2, 9))]
    assert [w.account_id for w in hof.daily_winners(rows)] == [3, 5]


# --- rates, streaks and windows -----------------------------------------------------------------

def test_a_title_rate_needs_volume_and_a_title():
    games = [room(1, i, i <= 2) for i in range(1, hof.RATE_MIN + 1)]       # 2 of 5
    games += [room(2, i, True) for i in range(1, hof.RATE_MIN)]            # 4 of 4: too few
    games += [room(3, i, False) for i in range(1, 8)]                      # 0 of 7: no title
    rows = top(hof.sections(data(games=games)), "room_rate")
    assert rows == [(1, 1, 2 / hof.RATE_MIN)]


def test_a_podium_is_a_title_or_a_recorded_top_three_finish():
    games = [room(1, 1, True, None), room(2, 1, False, 3), room(3, 1, False, 4),
             room(4, 1, False, None)]
    assert {a for _, a, _ in top(hof.sections(data(games=games)), "room_podiums")} == {1, 2}


def test_a_streak_is_consecutive_calendar_days():
    dailies = [hof.Daily(1, day, False, 0, 0, midnight) for day, midnight in
               [(dt.date(2026, 8, 31), at(1)), (dt.date(2026, 9, 1), at(1)),
                (dt.date(2026, 9, 3), at(1))]]
    assert top(hof.sections(data(dailies=dailies)), "daily_streak") == [(1, 1, 2)]


def test_the_month_counts_only_this_month():
    games = [hof.Game(1, "room", True, None, at(30, month=10)),
             hof.Game(1, "room", True, None, at(2, month=10)),
             hof.Game(2, "room", True, None, at(1, month=11))]
    month = hof.month_of(at(15))
    assert top(hof.sections(data(games=games), month), "room_titles") == [(1, 2, 1)]
    assert top(hof.sections(data(games=games)), "room_titles")[0] == (1, 1, 2)
    assert month.start == dt.datetime(2026, 11, 1, tzinfo=UTC)


def test_puzzle_records_read_the_right_fields():
    def pz(acc, game, solved=True, **detail):
        return hof.Puzzle(acc, game, d(1), 100, 100, solved, None, at(1), detail)
    puzzles = [pz(1, "guess", guesses=1), pz(2, "guess", guesses=2), pz(3, "guess", False, guesses=1),
               pz(1, "xi", wrong=0), pz(2, "xi", wrong=1), pz(3, "xi", False, wrong=0)]
    s = hof.sections(data(puzzles=puzzles))
    assert top(s, "guess_first") == [(1, 1, 1)]
    assert top(s, "xi_flawless") == [(1, 1, 1)]


def test_the_best_bingo_grid_is_reached_when_first_scored():
    # The later equal grid comes first: the loader reads rows in no particular order.
    puzzles = [hof.Puzzle(1, "bingo", d(3), 300, 250, True, None, at(3), {}),
               hof.Puzzle(2, "bingo", d(5), 300, 300, True, None, at(5), {}),
               hof.Puzzle(2, "bingo", d(1), 300, 300, True, None, at(1), {}),
               hof.Puzzle(1, "bingo", d(4), 200, 200, True, None, at(4), {})]
    rows = board(hof.sections(data(puzzles=puzzles)), "bingo_best").top()
    assert [(r, e.account_id, e.reached) for r, e in rows] == [(1, 2, at(1)), (1, 1, at(3))]


def test_a_greatest_careers_row_is_a_career_and_one_player_may_hold_several():
    careers = [hof.Career(1, "k1", "Raj", "Opener", 9000, 5000, 200, 95, True, at(1)),
               hof.Career(1, "k2", "Ravi", "Spinner", 7000, 1000, 300, 90, True, at(2)),
               hof.Career(2, "k3", "Sam", "Finisher", 8000, 8000, 0, 88, False, at(3))]
    s = hof.sections(data(careers=careers))
    assert [(e.label, r) for r, e in board(s, "career_greatest").top()] == [("Raj", 1), ("Sam", 2), ("Ravi", 3)]
    assert top(s, "career_inducted") == [(1, 1, 2)]
    assert [(e.account_id, e.detail) for _, e in board(s, "career_peak").top()] == [(1, "Raj"), (2, "Sam")]


def test_predict_only_appears_once_there_are_scored_cards():
    assert all(s.key != "predict" for s in hof.sections(data()))
    preds = [hof.Prediction(1, 40, at(1)), hof.Prediction(2, 70, at(2))]
    assert top(hof.sections(data(predictions=preds)), "predict") == [(1, 2, 70), (2, 1, 40)]


# --- standing -----------------------------------------------------------------------------------

def test_standing_gives_your_rank_outside_the_top_five_and_what_fifth_holds():
    games = [room(i, j, True) for i in range(1, 8) for j in range(1, 9 - i)]   # p1 7 ... p7 1
    b = board(hof.sections(data(games=games)), "room_titles")
    assert b.standing(7) == {"rank": 7, "value": 1, "fifth": 3, "of": 7, "detail": "", "label": ""}
    assert b.standing(8)["rank"] is None and b.standing(8)["fifth"] == 3


def test_gap_words():
    from web.hall_of_fame import gap_words
    assert gap_words("count", 1, 3, 7) == "2 more to reach the top 5"
    assert gap_words("count", 3, 3, 4) == "In the top 5"
    assert gap_words("days", None, 4, None) == "4 days more to reach the top 5"
    assert gap_words("count", None, None, None) == "Any result puts you in the top 5"
    assert gap_words("pct", 0.2, 0.4, 6) == "The top 5 starts at 40%"
    assert gap_words("legacy", 5065, 6721, 9) == "The top 5 starts at 6,721"


# --- achievements -------------------------------------------------------------------------------

def test_achievements_carry_the_day_they_were_first_earned():
    games = [room(1, i, True) for i in (2, 5, 9)] + [room(1, 1)]
    got = hof.earned(data(games=games), 1)
    assert got["room_title"] == d(2) and got["room_titles_3"] == d(9)
    assert got["room_podium"] == d(2)
    assert "room_titles_10" not in got


def test_perfect_week_needs_seven_met_days_running():
    met = [hof.Daily(1, d(i), True, 1, 0, at(i)) for i in range(1, 7)]           # six days
    assert "daily_week" not in hof.earned(data(dailies=met), 1)
    met.append(hof.Daily(1, d(7), True, 1, 0, at(7)))
    assert hof.earned(data(dailies=met), 1)["daily_week"] == d(7)
    broken = met[:3] + [hof.Daily(1, d(4), False, 1, 0, at(4))] + met[4:]
    assert "daily_week" not in hof.earned(data(dailies=broken), 1)


def test_top_of_the_day_is_judged_without_the_players_kept_off():
    dailies = [hof.Daily(1, d(1), True, 50, 0, at(1)), hof.Daily(2, d(1), True, 10, 0, at(1))]
    assert "daily_top" not in hof.everyone(data(dailies=dailies)).get(2, {})
    assert hof.everyone(data(field={2}, dailies=dailies))[2]["daily_top"] == d(1)
    assert 1 not in hof.everyone(data(field={2}, dailies=dailies))


def test_all_rounder_is_earned_on_the_day_the_last_mode_was_first_played():
    rows = dict(games=[room(1, 3), hof.Game(1, "solo", False, None, at(5))],
                dailies=[hof.Daily(1, d(2), False, 0, 0, at(2))],
                puzzles=[hof.Puzzle(1, "guess", d(1), 0, 0, False, None, at(1), {})])
    assert "all_rounder" not in hof.earned(data(**rows), 1)
    rows["careers"] = [hof.Career(1, "k", "R", "Opener", 0, 0, 0, 80, False, at(8))]
    assert hof.earned(data(**rows), 1)["all_rounder"] == d(8)


def test_the_puzzle_badges_are_folded_in_not_copied():
    from game import badges
    keys = {a.key for a in hof.catalogue()}
    assert {b.key for b in badges.evaluate([])} <= keys
    assert set(hof.BADGE_TIERS) == {b.key for b in badges.evaluate([])}
    puzzles = [hof.Puzzle(1, "guess", d(i), 0, 0, False, None, at(i), {}) for i in range(1, 8)]
    assert hof.earned(data(puzzles=puzzles), 1)["streak_7"] == d(7)


def test_every_achievement_has_a_known_tier_and_a_unique_key():
    cat = hof.catalogue()
    assert len({a.key for a in cat}) == len(cat)
    assert all(a.tier in hof.TIERS for a in cat)


def test_oracle_needs_a_top_three_place_among_the_field():
    preds = [hof.Prediction(i, 100 - i, at(1)) for i in range(1, 6)]
    every = hof.everyone(data(field={2, 3, 4, 5}, predictions=preds))
    assert {a for a, got in every.items() if "predict_podium" in got} == {2, 3, 4}


# --- the page and the wiring --------------------------------------------------------------------

def test_the_page_and_its_routes_are_wired():
    assert '"src": "/hall-of-fame"' in (ROOT / "vercel.json").read_text()
    app = (ROOT / "web/app.py").read_text()
    assert '@app.get("/hall-of-fame"' in app and "include_router(hall_routes.router)" in app
    page = (ROOT / "web/static/hall-of-fame.html").read_text()
    assert "hall-of-fame.js" in page
    js = (ROOT / "web/static/hall-of-fame.js").read_text()
    assert "/api/hall-of-fame?period=" in js and "/api/hall-of-fame/me?period=" in js
    assert "/hall-of-fame" in (ROOT / "web/static/sitemap.xml").read_text()


def test_admins_are_never_in_the_field(monkeypatch):
    from web import hall_of_fame as h

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class Conn:
        def execute(self, sql, *a):
            if "from accounts" in sql:
                return Rows([(1, "boss", None, None, None, False), (2, "asha", None, None, None, False),
                             (3, "shy", None, None, None, True)])
            return Rows([])

    monkeypatch.setenv("ADMIN_ACCOUNT_IDS", "1")
    monkeypatch.setattr(h, "_facts", lambda: None)
    from web import predict as store
    monkeypatch.setattr(store, "contest", lambda conn: (_ for _ in ()).throw(store.PredictUnavailable("x")))
    loaded = h.load(Conn())
    assert loaded.field == {2}
    assert h.standing(loaded, 1, "all")["state"] == "admin"
    assert h.standing(loaded, 3, "all")["state"] == "hidden"
    assert h.standing(loaded, 2, "all")["state"] == "ranked"


# --- a real Postgres ---------------------------------------------------------------------------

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
    from web import accounts
    return accounts.create_account(pg, name, f"{name}@example.com", "password1").account_id


@needs_pg
def test_rarity_counts_and_rare_days_agree_with_the_puzzle_boards_own(pg):
    from web import hall_of_fame as h
    from web import puzzle_results as wpr
    day = dt.date(2031, 1, 5)
    me = _acc(pg, "hof_rare_me")
    rows = []
    for i in range(30):                         # 30 voters: everyone picks X, one picks Y in slot 1
        voter = f"d:{i:032x}"
        rows.append(("bingo", day, "0", "X", voter))
        rows.append(("xi", day, "3", "P", voter))
    rows.append(("bingo", day, "1", "Y", f"a:{me}"))
    rows.append(("xi", day, "3", "Q", f"a:{me}"))
    for game, dd, slot, pid, voter in rows:
        pg.execute("insert into puzzle_picks (game, day, slot, voter, person_id) values (%s,%s,%s,%s,%s)",
                   (game, dd, slot, voter, pid))
    counts, mine = h.pick_counts(pg.execute(
        "select game, day, slot, person_id, voter from puzzle_picks where day = %s", (day,)).fetchall())
    for game in ("bingo", "xi"):
        want = wpr.counts(pg, game, day)
        got = counts[(game, day)]
        assert (got.by_pick, got.by_slot, got.voters) == (want.by_pick, want.by_slot, want.voters)
    # Bingo slot 1 has only one voter (no sample); Name the XI's Q is 1 in 31: rare.
    assert h.rare_days(counts, mine).get(me, []) == wpr.rare_pick_days(pg, me) == [day]


@needs_pg
def test_the_loader_reads_every_table_and_leaves_out_boosted_careers(pg, monkeypatch):
    from psycopg.types.json import Jsonb

    from web import hall_of_fame as h
    monkeypatch.setenv("ADMIN_ACCOUNT_IDS", "")
    monkeypatch.setenv("DAILY_RESET_ACCOUNT_ID", "")
    monkeypatch.setattr(h, "_facts", lambda: None)
    a, b = _acc(pg, "hof_ld_a"), _acc(pg, "hof_ld_b")
    pg.execute("insert into game_results (account_id, source, natural_key, champion, matches_played, "
               "matches_won, finish) values (%s, 'room', 'hofld1', true, 14, 9, 1)", (a,))
    pg.execute("update accounts set hall_hidden = true where account_id = %s", (b,))
    for key, boosted in (("a" * 64, False), ("b" * 64, True)):
        pg.execute(
            "insert into career_results (account_id, natural_key, player_name, role, debut, overseas, "
            "seasons, matches, runs, wickets, titles, peak_card, peak_year, ending, card) values "
            "(%s, %s, 'Raj', 'opener', 2010, false, 12, 150, 4000, 10, 2, 93, 2015, 'retired', %s)",
            (a, key, Jsonb({"boosted": boosted, "peak_rating": 94, "orange_caps": 1})))
    loaded = h.load(pg)
    assert a in loaded.field and b not in loaded.field
    mine = [c for c in loaded.careers if c.account_id == a]
    assert len(mine) == 1 and mine[0].peak == 94 and mine[0].legacy == 4200 and mine[0].inducted
    assert [g for g in loaded.games if g.account_id == a][0].finish == 1


@needs_pg
def test_hiding_takes_you_off_and_back(pg):
    from web import hall_of_fame as h
    a = _acc(pg, "hof_hide_a")
    assert not h.is_hidden(pg, a)
    h.set_hidden(pg, a, True)
    assert h.is_hidden(pg, a) and a not in h.load(pg).field
    h.set_hidden(pg, a, False)
    assert a in h.load(pg).field


def test_recently_earned_lists_the_newest_first_and_the_higher_tier_first_within_a_day():
    from web import hall_of_fame as h
    games = [room(1, 5, True, hour=h_) for h_ in (9, 10, 11)] + [room(2, 3, True)]
    p = h.public(data(games=games), "all")
    first = [(r["username"], r["tier"], r["on"]) for r in p["recent"]]
    assert first[0] == ("p1", "silver", "2026-11-05")              # triple crown, same day as two bronzes
    assert [t for _, t, d_ in first if d_ == "2026-11-05"][-1] == "bronze"
    assert first[-1][0] == "p2"


def test_an_admins_player_page_shows_no_achievements(monkeypatch):
    from web import hall_of_fame as h
    from web import social_routes
    monkeypatch.setenv("ADMIN_ACCOUNT_IDS", "1")
    monkeypatch.setattr(h, "data", lambda conn: data(games=[room(1, 1, True), room(2, 1, True)]))
    assert social_routes._achievements(None, 1) == []
    assert [a["key"] for a in social_routes._achievements(None, 2)][-1] in {"room_title", "room_podium"}
