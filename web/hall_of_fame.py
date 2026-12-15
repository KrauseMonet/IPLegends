"""The Hall of Fame's reading of the results tables, and what the page is sent [A388].

`load` reads every results table once, in a handful of statements on small tables, into the
plain rows `game.hall_of_fame` ranks. The answer is kept in this process for `CACHE_S`
seconds, so a busy page costs one read a minute however many people look, and the public
route is cached at the edge on top of that.

**Who may be ranked is decided here, once**: every account except the site's admins
(`web.admin`, read from the environment) and anyone who asked to be kept off
(`accounts.hall_hidden`, migration 075). Their results are still read -- a player's own
standing and achievements need them -- but they never reach a board, a count or a list.

Points on the puzzle boards are the day's board's own (`web.puzzle_results.board`): score
plus the rarity bonus, Three to Make's closeness alone. The rarity counts are built here from
one read of every pick rather than one query per day, the same arrangement as
`rare_pick_days`, and a test holds both against the database's own functions.
"""

from __future__ import annotations

import datetime
import threading
import time
from collections import defaultdict

from game import badges, rarity
from game import career as C
from game import hall_of_fame as hof
from game import predict as pred
from game import puzzle_results as pr
from web import admin, career_results
from web import predict as store
from web import puzzle_results as wpr

CACHE_S = 60
UTC = datetime.timezone.utc


def _kit(name, monogram, colour) -> dict | None:
    return {"name": name, "monogram": monogram, "colour": colour} if name is not None else None


def pick_counts(rows) -> tuple[dict, dict]:
    """Every (game, day)'s `rarity.Counts`, and each account's picks, from one read of
    `puzzle_picks`: rows of (game, day, slot, person_id, voter)."""
    counts: dict[tuple, rarity.Counts] = defaultdict(rarity.Counts)
    voters: dict[tuple, set] = defaultdict(set)
    mine: dict[int, list] = defaultdict(list)
    for game, day, slot, pid, voter in rows:
        c = counts[(game, day)]
        c.by_pick[(slot, pid)] = c.by_pick.get((slot, pid), 0) + 1
        c.by_slot[slot] = c.by_slot.get(slot, 0) + 1
        voters[(game, day)].add(voter)
        if voter.startswith("a:"):
            mine[int(voter[2:])].append((game, day, slot, pid))
    for k, v in voters.items():
        counts[k].voters = len(v)
    return dict(counts), mine


def rare_days(counts: dict, mine: dict) -> dict[int, list[datetime.date]]:
    """The days each account made a correct pick fewer than 1 player in
    `badges.RARE_SHARE_ONE_IN` made, among at least `rarity.MIN_VOTERS` -- `rare_pick_days`'s
    rule, for everybody at once."""
    out: dict[int, set] = defaultdict(set)
    for account, picks in mine.items():
        for game, day, slot, pid in picks:
            c = counts[(game, day)]
            chose = c.by_pick.get((slot, pid), 0)
            den = rarity.denominator(game, slot, c)
            if den >= rarity.MIN_VOTERS and chose * badges.RARE_SHARE_ONE_IN <= den:
                out[account].add(day)
    return {a: sorted(d) for a, d in out.items()}


def puzzle_day_wins(puzzles: list[hof.Puzzle], players: dict[int, hof.Player],
                    field: set[int]) -> list[tuple[int, datetime.date, datetime.datetime]]:
    """Who topped each day's overall puzzle board, ranked among the field only, by the overall
    board's own rule (`web.puzzle_results.combine`)."""
    days: dict[datetime.date, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for p in puzzles:
        if p.account_id in field:
            days[p.day][p.game].append({
                "account_id": p.account_id, "username": players[p.account_id].username,
                "kit": None, "points": p.points, "score": p.score, "bonus": p.points - p.score,
                "elapsed_ms": p.elapsed_ms, "finished_at": p.at, "detail": p.detail})
    out = []
    for day in sorted(days):
        boards = {}
        for game, rows in days[day].items():
            rows.sort(key=lambda r: wpr.rank_key(r, game))
            for i, r in enumerate(rows, 1):
                r["rank"] = i
            boards[game] = rows
        best = wpr.combine(boards)
        if best and best[0]["total"] > 0:
            out.append((best[0]["account_id"], day, best[0]["last"]))
    return out


def _facts():
    from web.career_routes import _facts as facts
    return facts()


def load(conn) -> hof.Data:
    players, field = {}, set()
    for acc, u, kn, km, kc, hidden in conn.execute(
            "select account_id, username, kit_name, kit_monogram, kit_colour, hall_hidden "
            "from accounts").fetchall():
        players[acc] = hof.Player(acc, u, _kit(kn, km, kc))
        if not hidden and not admin.is_admin(acc):
            field.add(acc)

    games = [hof.Game(a, s, ch, fin, at) for a, s, ch, fin, at in conn.execute(
        "select account_id, source, champion, finish, completed_at from game_results").fetchall()]
    dailies = [hof.Daily(a, d, met, m, b, at) for a, d, met, m, b, at in conn.execute(
        "select account_id, challenge_date, objective_met, margin, bonus_points, completed_at "
        "from daily_results").fetchall()]

    counts, mine = pick_counts(conn.execute(
        "select game, day, slot, person_id, voter from puzzle_picks").fetchall())
    puzzles = []
    for a, game, day, score, solved, elapsed, at, detail in conn.execute(
            "select account_id, game, day, score, solved, elapsed_ms, finished_at, detail "
            "from puzzle_results where finished_at is not null").fetchall():
        detail = detail or {}
        c = counts.get((game, day))
        bonus = (rarity.total_bonus(game, detail.get("picks", ()), c)
                 if c is not None and game in pr.PICK_GAMES else 0)
        points = score if game == "trio" else score + bonus
        puzzles.append(hof.Puzzle(a, game, day, points, score, bool(solved), elapsed, at, detail))

    facts = _facts()
    real_runs = [p.runs for p in facts] if facts is not None else None
    real_wkts = [p.wickets for p in facts] if facts is not None else None
    careers = []
    for a, key, name, role, runs, wkts, titles, peak_card, boosted, peak_rating, caps, at in conn.execute(
            """
            select account_id, natural_key, player_name, role, runs, wickets, titles, peak_card,
                   coalesce((card->>'boosted')::boolean, false), (card->>'peak_rating')::int,
                   coalesce((card->>'orange_caps')::int, 0) + coalesce((card->>'purple_caps')::int, 0),
                   completed_at
              from career_results
            """).fetchall():
        if boosted:          # a paid perk never reaches a public board (A310)
            continue
        runs_rank = C.all_time_rank(runs, real_runs) if real_runs is not None else None
        wkts_rank = C.all_time_rank(wkts, real_wkts) if real_wkts is not None else None
        held = career_results.honours(peak_card, titles, caps, runs_rank, wkts_rank)
        careers.append(hof.Career(a, key, name, C.ROLES.get(role, {}).get("label", role),
                                  career_results.legacy(runs, wkts), runs, wkts,
                                  peak_rating if peak_rating is not None else peak_card,
                                  career_results.inducted(held), at))

    predictions = []
    try:
        contest = store.contest(conn)
        if contest.results is not None:
            for e in store.entries(conn):
                predictions.append(hof.Prediction(
                    e.account_id, pred.score(e.card, contest.results).points,
                    datetime.datetime.fromtimestamp(e.saved, UTC)))
    except store.PredictUnavailable:
        pass

    return hof.Data(players=players, field=field, games=games, dailies=dailies, puzzles=puzzles,
                    careers=careers, predictions=predictions,
                    puzzle_day_wins=puzzle_day_wins(puzzles, players, field),
                    rare_days=rare_days(counts, mine))


# --- the cache --------------------------------------------------------------------------------

_LOCK = threading.Lock()
_CACHE: dict = {}


def data(conn) -> hof.Data:
    with _LOCK:
        hit = _CACHE.get("data")
        if hit is not None and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
    d = load(conn)
    with _LOCK:
        _CACHE.clear()
        _CACHE["data"] = (time.monotonic(), d)
    return d


def forget() -> None:
    """After a player changes who may be ranked, so their next read is right."""
    with _LOCK:
        _CACHE.clear()


def _memo(name: str, d: hof.Data, make):
    with _LOCK:
        hit = _CACHE.get(name)
        if hit is not None and hit[0] is d:
            return hit[1]
    v = make()
    with _LOCK:
        _CACHE[name] = (d, v)
    return v


def window(period: str, now: datetime.datetime | None = None) -> hof.Window:
    return hof.month_of(now or datetime.datetime.now(UTC)) if period == "month" else hof.ALL_TIME


def sections(d: hof.Data, period: str) -> list[hof.Section]:
    return _memo(f"sections:{period}", d, lambda: hof.sections(d, window(period)))


def everyone(d: hof.Data) -> dict[int, dict]:
    return _memo("everyone", d, lambda: hof.everyone(d))


# --- what the page is sent --------------------------------------------------------------------

def shown(unit: str, value: float | None) -> str | None:
    """A board value in words, in one place for the board and your standing."""
    if value is None:
        return None
    if unit == "pct":
        return f"{round(value * 100)}%"
    return f"{int(value):,}"


NOUN = {"count": "", "days": " days", "points": " points", "legacy": "", "rating": " Rating"}


def gap_words(unit: str, mine: float | None, fifth: float | None, rank: int | None) -> str:
    """What it takes to reach the top five, in words. Equal to fifth shares fifth place."""
    if rank is not None and rank <= hof.TOP:
        return "In the top 5"
    if fifth is None:
        if unit == "pct":
            return f"A title from {hof.RATE_MIN} or more played puts you on it"
        return "Any result puts you in the top 5"
    if unit == "pct":
        return f"The top 5 starts at {shown(unit, fifth)}"
    need = int(fifth - (mine or 0))
    if unit == "rating":
        return f"The top 5 starts at a Rating of {int(fifth)}"
    if unit == "points":
        return f"The top 5 starts at {int(fifth):,} points"
    if unit == "legacy":
        return f"The top 5 starts at {int(fifth):,}"
    return f"{need:,}{NOUN.get(unit, '')} more to reach the top 5"


def public(d: hof.Data, period: str) -> dict:
    cat = {a.key: a for a in hof.catalogue()}
    held = everyone(d)
    n = len(held)
    holders: dict[str, list[tuple]] = defaultdict(list)
    recent = []
    for acc, got in held.items():
        for key, on in got.items():
            holders[key].append((on, d.players[acc].username, acc))
            recent.append((on, acc, key))

    def person(acc):
        p = d.players[acc]
        return {"username": p.username, "kit": p.kit}

    achievements = []
    for a in cat.values():
        hs = sorted(holders.get(a.key, []))
        achievements.append({"key": a.key, "name": a.name, "blurb": a.blurb, "group": a.group,
                             "tier": a.tier, "holders": len(hs),
                             "share": round(len(hs) / n, 3) if n else 0.0,
                             "first": [person(x[2]) for x in hs[:hof.HOLDERS_SHOWN]]})
    tier_rank = {t: i for i, t in enumerate(hof.TIERS)}
    rarest = sorted((a for a in achievements if a["holders"]),
                    key=lambda a: (a["holders"], -tier_rank[a["tier"]], a["key"]))[:hof.RAREST]
    recent.sort(key=lambda r: (r[0], tier_rank[cat[r[2]].tier]), reverse=True)
    return {
        "period": period,
        "since": window(period).start.date().isoformat() if period == "month" else None,
        "players": n,
        "top": hof.TOP,
        "sections": [{
            "key": s.key, "title": s.title, "blurb": s.blurb,
            "boards": [{"key": b.key, "title": b.title, "blurb": b.blurb, "unit": b.unit,
                        "of": len(b.entries),
                        "rows": [{"rank": r, **person(e.account_id), "value": e.value,
                                  "shown": shown(b.unit, e.value), "detail": e.detail,
                                  "label": e.label}
                                 for r, e in b.top()]}
                       for b in s.boards]} for s in sections(d, period)],
        "achievements": achievements,
        "rarest": [a["key"] for a in rarest],
        "recent": [{**person(acc), "key": key, "name": cat[key].name, "tier": cat[key].tier,
                    "on": on.isoformat()} for on, acc, key in recent[:hof.RECENT]],
    }


def achievements_of(d: hof.Data, account_id: int) -> list[dict]:
    """One account's achievements, newest first -- for its own standing and its player page."""
    cat = {a.key: a for a in hof.catalogue()}
    got = everyone(d).get(account_id)
    if got is None:      # off the field, or nothing yet: worked out on its own
        got = hof.earned(d, account_id, predict_ranks=hof.predict_ranks(d))
    return [{"key": k, "name": cat[k].name, "blurb": cat[k].blurb, "group": cat[k].group,
             "tier": cat[k].tier, "on": on.isoformat()}
            for k, on in sorted(got.items(), key=lambda kv: kv[1], reverse=True)]


def standing(d: hof.Data, account_id: int, period: str) -> dict:
    """Your rank on every board, even outside the top five, and what it takes to get in."""
    if admin.is_admin(account_id):
        return {"state": "admin", "boards": [], "achievements": [], "total": len(hof.catalogue())}
    hidden = account_id not in d.field
    mine = achievements_of(d, account_id)
    out = {"state": "hidden" if hidden else "ranked", "boards": [], "achievements": mine,
           "total": len(hof.catalogue())}
    if hidden:
        return out
    for s in sections(d, period):
        for b in s.boards:
            st = b.standing(account_id)
            out["boards"].append({
                "section": s.key, "key": b.key, "title": b.title, "rank": st["rank"],
                "of": st["of"], "shown": shown(b.unit, st["value"]), "label": st.get("label", ""),
                "fifth": shown(b.unit, st["fifth"]),
                "gap": gap_words(b.unit, st["value"], st["fifth"], st["rank"])})
    return out


def set_hidden(conn, account_id: int, hidden: bool) -> None:
    conn.execute("update accounts set hall_hidden = %s where account_id = %s", (hidden, account_id))
    forget()


def is_hidden(conn, account_id: int) -> bool:
    r = conn.execute("select hall_hidden from accounts where account_id = %s", (account_id,)).fetchone()
    return bool(r and r[0])
