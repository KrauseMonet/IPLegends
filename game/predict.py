"""Predict the Auction: the card, its scoring, the board and the prize [A379].

Pure: answers and results in, points and a ranking out. Everything about the database
lives in `web/predict.py`, so every rule here is testable on hand-built cards.

**The card** (A324's ratified shape): each franchise's biggest buy, the auction's record
buy and its price band, how many players are sold, and one star who goes unsold.

**Scoring, out of 200**, declared game design rather than measured (there is nothing to
measure it against): 10 a franchise's biggest buy (100), 30 the record buy, 20 its band,
up to 30 for the number sold (3 off per player away), 20 the unsold star. A team that
buys nobody has no biggest buy, so nobody scores for it; a tie for a team's biggest buy
or for the record counts every player at that price.

**The board** ranks on points, then the closer guess at the number sold, then whoever
saved their card first. **The prize** (the owner's rule, 2026-12-14): a Founder Pass to
each of the top three, and only if MORE THAN 20 people entered. Admins cannot win and do
not count toward the twenty; a winner who already holds a Founder Pass hands the prize on
to the next eligible player.
"""
from __future__ import annotations

from dataclasses import dataclass

CONTEST = "ipl2027"
TEAMS = ("CSK", "DC", "GT", "KKR", "LSG", "MI", "PBKS", "RCB", "RR", "SRH")

PTS_BIGGEST = 10
PTS_RECORD = 30
PTS_BAND = 20
PTS_SOLD = 30
SOLD_STEP = 3                 # points off per player the guess is away
PTS_UNSOLD = 20
MAX_POINTS = PTS_BIGGEST * len(TEAMS) + PTS_RECORD + PTS_BAND + PTS_SOLD + PTS_UNSOLD

# The record buy's price, in lakh: [lo, hi). The last band has no top.
BANDS = ((0, 1500), (1500, 2000), (2000, 2500), (2500, 3000), (3000, None))
BAND_LABELS = ("Under ₹15 cr", "₹15–20 cr", "₹20–25 cr", "₹25–30 cr", "₹30 cr or more")

STAR_RESERVE = 150            # an unsold "star" must have a reserve of ₹1.5 cr or more

PRIZES = 3                    # Founder Passes, to the top three eligible
MIN_ENTRIES = 20              # the prize needs MORE than this many entries


class PredictError(ValueError):
    pass


def band_of(lakh: int) -> int:
    for i, (lo, hi) in enumerate(BANDS):
        if lakh >= lo and (hi is None or lakh < hi):
            return i
    raise ValueError(lakh)


@dataclass(frozen=True)
class Choice:
    """One player a card may name: from the official auction list."""
    id: str
    name: str
    reserve: int              # lakh
    overseas: bool


def check(answers: dict, players: dict[str, Choice], places: int) -> dict:
    """A complete, legal card, normalised; PredictError with a sentence a player can read.
    Every question must be answered: a half-filled card is not an entry."""
    if not isinstance(answers, dict):
        raise PredictError("send your card")
    big = answers.get("biggest")
    if not isinstance(big, dict) or set(big) != set(TEAMS):
        raise PredictError("pick a biggest buy for all ten teams")
    seen: dict[str, str] = {}
    for team in TEAMS:
        pid = big[team]
        if pid not in players:
            raise PredictError(f"pick a player on the auction list for {team}")
        if pid in seen:
            raise PredictError(f"{players[pid].name} is already your pick for {seen[pid]}; "
                               "a player can only join one team")
        seen[pid] = team
    record = answers.get("record")
    if record not in players:
        raise PredictError("pick the record buy from the auction list")
    band = answers.get("band")
    if not isinstance(band, int) or isinstance(band, bool) or not 0 <= band < len(BANDS):
        raise PredictError("pick a price band for the record buy")
    sold = answers.get("sold")
    if not isinstance(sold, int) or isinstance(sold, bool) or not 0 <= sold <= places:
        raise PredictError(f"the number sold is between 0 and {places}, the places open")
    unsold = answers.get("unsold")
    if unsold not in players or players[unsold].reserve < STAR_RESERVE:
        raise PredictError("pick an unsold star: a player with a reserve of ₹1.5 cr or more")
    return {"biggest": {t: big[t] for t in TEAMS}, "record": record, "band": band,
            "sold": sold, "unsold": unsold}


@dataclass(frozen=True)
class Results:
    sales: tuple[tuple[str, str, int], ...]     # (player, team, lakh)
    withdrawn: frozenset[str] = frozenset()

    @classmethod
    def from_doc(cls, d: dict) -> "Results":
        return cls(tuple((s["p"], s["team"], int(s["lakh"])) for s in d.get("sales", [])),
                   frozenset(d.get("withdrawn", [])))

    def to_doc(self) -> dict:
        return {"sales": [{"p": p, "team": t, "lakh": lk} for p, t, lk in self.sales],
                "withdrawn": sorted(self.withdrawn)}

    @property
    def sold(self) -> int:
        return len(self.sales)

    @property
    def sold_ids(self) -> set[str]:
        return {p for p, _t, _l in self.sales}

    def biggest(self, team: str) -> set[str]:
        prices = [lk for _p, t, lk in self.sales if t == team]
        if not prices:
            return set()
        top = max(prices)
        return {p for p, t, lk in self.sales if t == team and lk == top}

    @property
    def top_price(self) -> int | None:
        return max((lk for _p, _t, lk in self.sales), default=None)

    @property
    def record(self) -> set[str]:
        top = self.top_price
        return set() if top is None else {p for p, _t, lk in self.sales if lk == top}


@dataclass(frozen=True)
class Score:
    points: int
    biggest: dict[str, bool]
    record: bool
    band: bool
    sold: int                 # points for the number sold
    sold_off: int             # how far the guess was
    unsold: bool


def score(card: dict, res: Results) -> Score:
    big = {t: card["biggest"][t] in res.biggest(t) for t in TEAMS}
    rec = card["record"] in res.record
    top = res.top_price
    band = top is not None and card["band"] == band_of(top)
    off = abs(card["sold"] - res.sold)
    sold_pts = max(0, PTS_SOLD - SOLD_STEP * off)
    uns = card["unsold"] not in res.sold_ids and card["unsold"] not in res.withdrawn
    pts = (PTS_BIGGEST * sum(big.values()) + PTS_RECORD * rec + PTS_BAND * band
           + sold_pts + PTS_UNSOLD * uns)
    return Score(pts, big, rec, band, sold_pts, off, uns)


@dataclass(frozen=True)
class Entry:
    account_id: int
    name: str
    card: dict
    saved: float              # epoch seconds of the card's last save
    admin: bool = False
    founder: bool = False     # already holds a Founder Pass


@dataclass(frozen=True)
class Placed:
    rank: int
    entry: Entry
    score: Score
    prize: bool


def board(entries: list[Entry], res: Results) -> list[Placed]:
    """Every entry ranked; the prize marked on the top three ELIGIBLE, if the contest
    reached its minimum. Ranks are 1..n with no shared places: the tie-breaks are total
    in practice, and saving time separates the rest."""
    scored = [(e, score(e.card, res)) for e in entries]
    scored.sort(key=lambda es: (-es[1].points, es[1].sold_off, es[0].saved, es[0].account_id))
    on = prize_on(entries)
    left = PRIZES if on else 0
    out = []
    for i, (e, s) in enumerate(scored, 1):
        win = left > 0 and not e.admin and not e.founder
        if win:
            left -= 1
        out.append(Placed(i, e, s, win))
    return out


def counted(entries: list[Entry]) -> int:
    """Entries that count toward the minimum: everybody but the site's admins."""
    return sum(not e.admin for e in entries)


def prize_on(entries: list[Entry]) -> bool:
    return counted(entries) > MIN_ENTRIES
