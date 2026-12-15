"""The Hall of Fame: every player's results ranked across the whole site [A388].

Pure: no database, no clock. `web/hall_of_fame.py` reads the results tables into the plain
rows below and hands them over with the `field` -- the accounts that may be ranked, which is
every account but the site's admins and anyone who asked to be kept off. Everything here is
derived from those rows when asked (A19): nothing about a ranking is stored, so a change to a
rule re-ranks everybody at once and a deleted result simply stops counting.

**The ranking rule, one for every board.** More is better on every board. Players with the
same value share a rank -- the rank is one more than the number of players strictly ahead --
and are listed in the order they REACHED that value, the earlier first, then by account id so
the order is total. A board shows everybody ranked fifth or better (`TOP`), so a tie for fifth
can show more than five rows, never more than `SHOW_MAX`.

**The field is removed BEFORE anything is ranked**, including the boards that are themselves
made of rankings (days won on the daily challenge, days won on the puzzles' overall board):
if an admin topped a day, the day goes to whoever was next. A rate needs volume first
(`RATE_MIN`), the A33 shape: two titles from two rooms is not a 100% record.

Thresholds and the achievements' tiers are declared game design, like `REPUTATION`.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from game import badges

TOP = 5                      # a board shows everyone ranked this or better
SHOW_MAX = 10                # ... but never more rows than this, however many tie
RATE_MIN = 5                 # games before a title rate counts
RECENT = 10                  # recently earned achievements shown
RAREST = 6                   # rarest achievements shown
HOLDERS_SHOWN = 3            # names shown under an achievement

UTC = datetime.timezone.utc


# --- the rows ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Player:
    account_id: int
    username: str
    kit: dict | None = None


@dataclass(frozen=True)
class Game:
    """A saved solo season or room tournament (migration 027)."""
    account_id: int
    source: str                      # 'solo' | 'room'
    champion: bool
    finish: int | None               # rooms since A344; None before
    at: datetime.datetime


@dataclass(frozen=True)
class Daily:
    """A daily challenge result (migration 032)."""
    account_id: int
    day: datetime.date
    met: bool
    margin: int
    bonus: int
    at: datetime.datetime


@dataclass(frozen=True)
class Puzzle:
    """A finished daily puzzle (migration 046), with its points as the day's board shows them."""
    account_id: int
    game: str
    day: datetime.date
    points: int
    score: int
    solved: bool
    elapsed_ms: int | None
    at: datetime.datetime
    detail: dict


@dataclass(frozen=True)
class Career:
    """A saved Build a Career career (migration 049). Careers played with pass boosts (A310)
    are left out by the loader: a paid perk never reaches a public board."""
    account_id: int
    key: str
    name: str
    role: str
    legacy: int
    runs: int
    wickets: int
    peak: int
    inducted: bool
    at: datetime.datetime


@dataclass(frozen=True)
class Prediction:
    """A scored Predict the Auction card, once the results are in."""
    account_id: int
    points: int
    at: datetime.datetime


@dataclass
class Data:
    players: dict[int, Player]
    field: set[int]                                   # who may be ranked
    games: list[Game] = field(default_factory=list)
    dailies: list[Daily] = field(default_factory=list)
    puzzles: list[Puzzle] = field(default_factory=list)
    careers: list[Career] = field(default_factory=list)
    predictions: list[Prediction] = field(default_factory=list)
    puzzle_day_wins: list[tuple[int, datetime.date, datetime.datetime]] = field(default_factory=list)
    rare_days: dict[int, list[datetime.date]] = field(default_factory=dict)


@dataclass(frozen=True)
class Window:
    """The period a board counts: `start` inclusive, None for all time."""
    start: datetime.datetime | None = None

    def holds(self, at: datetime.datetime) -> bool:
        return self.start is None or at >= self.start


ALL_TIME = Window()


def month_of(now: datetime.datetime) -> Window:
    """This calendar month in UTC -- one boundary for everybody, as the daily's day is (A128)."""
    return Window(datetime.datetime(now.year, now.month, 1, tzinfo=UTC))


def midnight(day: datetime.date) -> datetime.datetime:
    return datetime.datetime(day.year, day.month, day.day, tzinfo=UTC)


# --- boards -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Entry:
    account_id: int
    value: float
    reached: datetime.datetime
    detail: str = ""
    label: str = ""                  # a row that is a career, not a player, names it
    key: str = ""


@dataclass
class Board:
    key: str
    title: str
    blurb: str
    unit: str                        # how the page words a value: count | pct | points | days | rating
    entries: list[Entry]

    def ranked(self) -> list[tuple[int, Entry]]:
        order = sorted(self.entries, key=lambda e: (-e.value, e.reached, e.account_id, e.key))
        out, rank, prev = [], 0, None
        for i, e in enumerate(order, 1):
            if e.value != prev:
                rank, prev = i, e.value
            out.append((rank, e))
        return out

    def top(self) -> list[tuple[int, Entry]]:
        return [(r, e) for r, e in self.ranked() if r <= TOP][:SHOW_MAX]

    def standing(self, account_id: int) -> dict | None:
        """This player's best row on the board, and what fifth place holds."""
        ranked = self.ranked()
        mine = next(((r, e) for r, e in ranked if e.account_id == account_id), None)
        fifth = ranked[TOP - 1][1].value if len(ranked) >= TOP else None
        if mine is None:
            return {"rank": None, "value": None, "fifth": fifth, "of": len(ranked)}
        return {"rank": mine[0], "value": mine[1].value, "fifth": fifth, "of": len(ranked),
                "detail": mine[1].detail, "label": mine[1].label}


@dataclass
class Section:
    key: str
    title: str
    blurb: str
    boards: list[Board]


def _counted(items: Iterable, at_of: Callable, detail: Callable[[int], str] = lambda n: "") -> list[Entry]:
    """One entry per account: how many items it has, reached when the last of them came."""
    by: dict[int, list[datetime.datetime]] = defaultdict(list)
    for x in items:
        by[x.account_id].append(at_of(x))
    return [Entry(a, len(ats), max(ats), detail(len(ats))) for a, ats in by.items()]


def _rate(games: list[Game]) -> list[Entry]:
    """Titles as a share of games, for a player with `RATE_MIN` games and a title."""
    by: dict[int, list[Game]] = defaultdict(list)
    for g in games:
        by[g.account_id].append(g)
    out = []
    for a, gs in by.items():
        won = sum(g.champion for g in gs)
        if len(gs) >= RATE_MIN and won:
            out.append(Entry(a, won / len(gs), max(g.at for g in gs), f"{won} of {len(gs)}"))
    return out


def podium(g: Game) -> bool:
    """A title, or a room finish in the top three (recorded since A344)."""
    return g.champion or (g.finish is not None and g.finish <= 3)


def daily_winners(dailies: Iterable[Daily]) -> list[Daily]:
    """Each day's best result among those given, by the daily board's own order
    (`web.daily._BOARD_ORDER`): objective met, then margin, then bonus points, then whoever
    finished first."""
    days: dict[datetime.date, list[Daily]] = defaultdict(list)
    for d in dailies:
        days[d.day].append(d)
    return [min(ds, key=lambda d: (not d.met, -d.margin, -d.bonus, d.at, d.account_id))
            for _, ds in sorted(days.items())]


def _streak(days_by: dict[int, list[datetime.date]]) -> list[Entry]:
    out = []
    for a, days in days_by.items():
        n = badges.best_run(days)
        if n:
            out.append(Entry(a, n, midnight(badges.run_reached(days, n)), f"{n} day{'s' * (n != 1)}"))
    return out


def _best(items: Iterable, value: Callable, detail: Callable) -> list[Entry]:
    """One entry per account: its highest value, reached when it first got there."""
    best: dict[int, tuple] = {}
    for x in items:
        v = value(x)
        cur = best.get(x.account_id)
        if cur is None or v > cur[0] or (v == cur[0] and x.at < cur[1].at):
            best[x.account_id] = (v, x)
    return [Entry(a, v, x.at, detail(x)) for a, (v, x) in best.items()]


def sections(data: Data, window: Window = ALL_TIME) -> list[Section]:
    """Every board, ranked among the field, counting what happened inside `window`."""
    keep = lambda x: x.account_id in data.field and window.holds(x.at)
    games = [g for g in data.games if keep(g)]
    rooms = [g for g in games if g.source == "room"]
    solos = [g for g in games if g.source == "solo"]
    dailies = [d for d in data.dailies if keep(d)]
    puzzles = [p for p in data.puzzles if keep(p)]
    careers = [c for c in data.careers if keep(c)]
    by_game = lambda g: [p for p in puzzles if p.game == g]
    plural = lambda word: (lambda n: f"{n} {word}{'s' * (n != 1)}")

    played_days: dict[int, list[datetime.date]] = defaultdict(list)
    for d in dailies:
        played_days[d.account_id].append(d.day)
    puzzle_days: dict[int, list[datetime.date]] = defaultdict(list)
    for p in puzzles:
        puzzle_days[p.account_id].append(p.day)

    out = [
        Section("rooms", "Friends' rooms", "Tournaments played with other people.", [
            Board("room_titles", "Titles", "Room tournaments won.", "count",
                  _counted([g for g in rooms if g.champion], lambda g: g.at)),
            Board("room_podiums", "Podium finishes", "Champion, runner-up or third.", "count",
                  _counted([g for g in rooms if podium(g)], lambda g: g.at)),
            Board("room_rate", "Title rate", f"Titles per room, from {RATE_MIN} rooms played.", "pct",
                  _rate(rooms)),
            Board("room_games", "Rooms played", "Room tournaments finished.", "count",
                  _counted(rooms, lambda g: g.at)),
        ]),
        Section("solo", "Solo seasons", "Seasons against nine real sides.", [
            Board("solo_titles", "Titles", "Solo seasons won.", "count",
                  _counted([g for g in solos if g.champion], lambda g: g.at)),
            Board("solo_rate", "Title rate", f"Titles per season, from {RATE_MIN} seasons played.",
                  "pct", _rate(solos)),
        ]),
        Section("daily", "Daily challenge", "One scenario a day, the same for everybody.", [
            Board("daily_met", "Challenges met", "Days the objective was met.", "count",
                  _counted([d for d in dailies if d.met], lambda d: d.at)),
            Board("daily_wins", "Days won", "Days at the top of the daily board.", "count",
                  _counted(daily_winners(dailies), lambda d: d.at)),
            Board("daily_streak", "Longest streak", "Daily challenges played on consecutive days.",
                  "days", _streak(played_days)),
        ]),
        Section("puzzles", "Puzzles", "The five daily puzzles.", [
            Board("puzzle_wins", "Days won", "Days at the top of the puzzles' overall board.", "count",
                  _counted([_Won(a, at) for a, _day, at in data.puzzle_day_wins
                            if a in data.field and window.holds(at)], lambda w: w.at)),
            Board("puzzle_streak", "Longest streak", "A daily puzzle finished on consecutive days.",
                  "days", _streak(puzzle_days)),
            Board("bingo_best", "Best Bingo grid", "The highest-scoring Bingo grid.", "points",
                  _best(by_game("bingo"), lambda p: p.points, lambda p: f"{p.day.day} {p.day:%b %Y}")),
            Board("guess_first", "First-guess finds", "Guess the Player found with the first guess.",
                  "count", _counted([p for p in by_game("guess")
                                     if p.solved and p.detail.get("guesses") == 1], lambda p: p.at)),
            Board("common_full", "Full Common Ground sets", "Every common teammate found.", "count",
                  _counted([p for p in by_game("common") if p.solved], lambda p: p.at)),
            Board("xi_flawless", "Flawless sides", "A Name the XI side named without a mistake.", "count",
                  _counted([p for p in by_game("xi") if p.solved and p.detail.get("wrong") == 0],
                           lambda p: p.at)),
            Board("trio_exact", "Exact trios", "Three to Make's target made exactly.", "count",
                  _counted([p for p in by_game("trio") if p.solved], lambda p: p.at)),
        ]),
        Section("career", "Build a Career", "Careers played and saved. Careers played with "
                "pass boosts are left out.", [
            Board("career_greatest", "Greatest careers",
                  "Career runs plus twenty for every wicket.", "legacy",
                  [Entry(c.account_id, c.legacy, c.at,
                         f"{c.runs:,} runs · {c.wickets:,} wkts", c.name, c.key) for c in careers]),
            Board("career_inducted", "Careers inducted",
                  "Careers holding two of the four career honours.", "count",
                  _counted([c for c in careers if c.inducted], lambda c: c.at, plural("career"))),
            Board("career_peak", "Highest peak", "A career's best Rating.", "rating",
                  _best(careers, lambda c: c.peak, lambda c: c.name)),
        ]),
    ]
    if data.predictions:
        out.append(Section("predict", "Predict the Auction", "Cards scored against the 2027 "
                           "auction's real results.", [
            Board("predict", "Best cards", "Points scored by a prediction card.", "points",
                  [Entry(p.account_id, p.points, p.at) for p in data.predictions
                   if p.account_id in data.field])]))
    return out


@dataclass(frozen=True)
class _Won:
    account_id: int
    at: datetime.datetime


# --- achievements -----------------------------------------------------------------------------

TIERS = ("bronze", "silver", "gold")


@dataclass(frozen=True)
class Achievement:
    key: str
    name: str
    blurb: str
    group: str
    tier: str


# The puzzle badges (A192) are folded in under their own keys rather than copied: their names,
# rules and dates come from `badges.evaluate`. Only their tiers are declared here.
BADGE_TIERS = {
    "streak_7": "bronze", "streak_30": "silver", "streak_100": "gold",
    "perfect_grid": "silver", "sharp_eye": "bronze", "full_house": "bronze",
    "lightning": "silver", "bang_on": "silver", "full_xi": "bronze", "flawless_xi": "silver",
    "grand_slam": "silver", "regular": "bronze", "veteran": "silver", "against_the_grain": "gold",
}

ROOM_TITLES_SILVER, ROOM_TITLES_GOLD = 3, 10
ROOM_GAMES_SILVER = 25
SOLO_TITLES_SILVER = 5
DAILY_WEEK = 7
DAILY_MET_GOLD = 30
INDUCTED_GOLD = 5
PEAK_GOLD = 99
PREDICT_PODIUM = 3
CENTURY = 100

OWN = [
    Achievement("room_title", "Champion among friends", "Win a room tournament.", "Rooms", "bronze"),
    Achievement("room_podium", "On the podium", "Finish a room tournament in the top three.", "Rooms", "bronze"),
    Achievement("room_titles_3", "Triple crown", f"Win {ROOM_TITLES_SILVER} room tournaments.", "Rooms", "silver"),
    Achievement("room_titles_10", "Room dynasty", f"Win {ROOM_TITLES_GOLD} room tournaments.", "Rooms", "gold"),
    Achievement("room_games_25", "Room regular", f"Finish {ROOM_GAMES_SILVER} room tournaments.", "Rooms", "silver"),
    Achievement("solo_title", "Season champion", "Win a solo season.", "Solo", "bronze"),
    Achievement("solo_titles_5", "Serial winner", f"Win {SOLO_TITLES_SILVER} solo seasons.", "Solo", "silver"),
    Achievement("daily_met", "Challenge met", "Meet a daily challenge's objective.", "Daily", "bronze"),
    Achievement("daily_week", "Perfect week", f"Meet the daily challenge {DAILY_WEEK} days running.", "Daily", "silver"),
    Achievement("daily_top", "Top of the day", "Finish a day at the top of the daily board.", "Daily", "silver"),
    Achievement("daily_30", "Daily devotee", f"Meet {DAILY_MET_GOLD} daily challenges.", "Daily", "gold"),
    Achievement("puzzle_top", "Puzzle king", "Finish a day at the top of the puzzles' overall board.", "Puzzles", "silver"),
    Achievement("career_inducted", "Hall of Famer", "Save a career holding two of the four career honours.", "Career", "silver"),
    Achievement("career_inducted_5", "Legend maker", f"Save {INDUCTED_GOLD} such careers.", "Career", "gold"),
    Achievement("career_99", "Peak 99", f"Take a career to a Rating of {PEAK_GOLD}.", "Career", "gold"),
    Achievement("predict_podium", "Oracle", f"Finish in the top {PREDICT_PODIUM} of Predict the Auction.", "Predict", "gold"),
    Achievement("all_rounder", "All-rounder", "Finish a room tournament, a solo season, a daily "
                "challenge, a daily puzzle and a career.", "Everything", "gold"),
    Achievement("century", "Century", f"Finish {CENTURY} games, challenges, puzzles and careers in all.",
                "Everything", "silver"),
]


def catalogue() -> list[Achievement]:
    """Every achievement, in the order the page shows them."""
    folded = [Achievement(b.key, b.name, b.blurb, "Puzzles", BADGE_TIERS[b.key])
              for b in badges.evaluate([])]
    return OWN[:12] + folded + OWN[12:]


def _day(at: datetime.datetime | datetime.date) -> datetime.date:
    return at.date() if isinstance(at, datetime.datetime) else at


def _nth(ats: list, n: int) -> datetime.date | None:
    ats = sorted(ats)
    return _day(ats[n - 1]) if len(ats) >= n else None


def earned(data: Data, account_id: int, daily_wins: list[Daily] | None = None,
           predict_ranks: dict[int, int] | None = None) -> dict[str, datetime.date]:
    """Every achievement this account holds, with the day it was first earned.

    `daily_wins` (each day's winner among the field) and `predict_ranks` (place in Predict the
    Auction among the field) are the two that depend on other players; pass them once for
    everybody rather than recomputing them per account."""
    mine = lambda xs: [x for x in xs if x.account_id == account_id]
    games, dailies = mine(data.games), mine(data.dailies)
    puzzles, careers = mine(data.puzzles), mine(data.careers)
    rooms = [g for g in games if g.source == "room"]
    solos = [g for g in games if g.source == "solo"]
    if daily_wins is None:
        daily_wins = daily_winners(d for d in data.dailies if d.account_id in data.field)
    out: dict[str, datetime.date | None] = {
        "room_title": _nth([g.at for g in rooms if g.champion], 1),
        "room_podium": _nth([g.at for g in rooms if podium(g)], 1),
        "room_titles_3": _nth([g.at for g in rooms if g.champion], ROOM_TITLES_SILVER),
        "room_titles_10": _nth([g.at for g in rooms if g.champion], ROOM_TITLES_GOLD),
        "room_games_25": _nth([g.at for g in rooms], ROOM_GAMES_SILVER),
        "solo_title": _nth([g.at for g in solos if g.champion], 1),
        "solo_titles_5": _nth([g.at for g in solos if g.champion], SOLO_TITLES_SILVER),
        "daily_met": _nth([d.at for d in dailies if d.met], 1),
        "daily_week": badges.run_reached([d.day for d in dailies if d.met], DAILY_WEEK),
        "daily_top": _nth([d.at for d in daily_wins if d.account_id == account_id], 1),
        "daily_30": _nth([d.at for d in dailies if d.met], DAILY_MET_GOLD),
        "puzzle_top": _nth([at for a, _, at in data.puzzle_day_wins if a == account_id], 1),
        "career_inducted": _nth([c.at for c in careers if c.inducted], 1),
        "career_inducted_5": _nth([c.at for c in careers if c.inducted], INDUCTED_GOLD),
        "career_99": _nth([c.at for c in careers if c.peak >= PEAK_GOLD], 1),
    }
    rank = (predict_ranks or {}).get(account_id)
    mine_pred = next((p for p in data.predictions if p.account_id == account_id), None)
    out["predict_podium"] = (_day(mine_pred.at) if mine_pred and rank is not None
                             and rank <= PREDICT_PODIUM else None)
    firsts = [_nth([g.at for g in rooms], 1), _nth([g.at for g in solos], 1),
              _nth([d.at for d in dailies], 1), _nth([p.at for p in puzzles], 1),
              _nth([c.at for c in careers], 1)]
    out["all_rounder"] = max(firsts) if all(firsts) else None
    out["century"] = _nth([x.at for x in games + dailies + puzzles + careers], CENTURY)

    results = [badges.Result(p.game, p.day, p.score, p.solved, p.elapsed_ms, p.detail)
               for p in sorted(puzzles, key=lambda p: (p.day, p.game))]
    for b in badges.evaluate(results, data.rare_days.get(account_id, ())):
        out[b.key] = b.earned_on
    return {k: v for k, v in out.items() if v is not None}


def predict_ranks(data: Data) -> dict[int, int]:
    """Each field player's place in Predict the Auction, ranked among the field."""
    board = Board("predict", "", "", "points",
                  [Entry(p.account_id, p.points, p.at) for p in data.predictions
                   if p.account_id in data.field])
    return {e.account_id: r for r, e in board.ranked()}


def active(data: Data) -> set[int]:
    """Field players with anything finished: the denominator of an achievement's share."""
    seen = {x.account_id for xs in (data.games, data.dailies, data.puzzles, data.careers,
                                    data.predictions) for x in xs}
    return seen & data.field


def everyone(data: Data) -> dict[int, dict[str, datetime.date]]:
    """Every active field player's achievements."""
    wins = daily_winners(d for d in data.dailies if d.account_id in data.field)
    ranks = predict_ranks(data)
    return {a: earned(data, a, wins, ranks) for a in active(data)}
