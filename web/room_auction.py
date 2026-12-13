"""An auction room: several people and the computer franchises bidding live. [A139]

The room machinery is `web/rooms.py`'s, unchanged in shape: one shared, ordered move log
(`rooms.moves`), the whole auction rebuilt from it on every request, and anything whose
clock has run out resolved by whichever request arrives next. Nothing runs in the
background (A62).

What is different from the single-player auction (`game.auction.run_auction`) is who
decides a lot. There, the one human's whole decision is a single number (their limit),
because the computer teams' limits are fixed before the lot opens and the human bids
first. With several people bidding against each other a lot is a sequence of events:

    {"k": "bid",   "seat": pid, "lot": i, "r": round, "p": price}   raise to the named price
    {"k": "limit", "seat": pid, "lot": i, "r": round, "max": m}     bid for me up to m
    {"k": "pass",  "seat": pid, "lot": i, "r": round}               not interested
    {"k": "skip_set", "seat": host, "lot": i, "r": round}           the HOST skips the rest of
                                                                    this set for everybody
    {"k": "skip_all", "seat": host, "lot": i, "r": round}           ...or everything left
    {"k": "skip_lot", "seat": host, "lot": i, "r": round}           ...or just this player [A249]
    {"k": "pass_set" | "pass_all", ...}                             one player's own skip: no
                                                                    longer accepted (A171), still
                                                                    replayed from older logs
    {"k": "close", "lot": i, "r": round}                            the lot's clock ran out
    {"k": "fill",  "seat": pid, "i": n}                             a fill-round choice
    {"k": "twelve", "seat": pid, "order": [...11], "impact": n}     the chosen twelve

[A249] The host can PAUSE the room in any phase. A pause and its resume are CONTROL moves:
they carry wall-clock times and change only the clock, so `replay` leaves them out and the
auction they describe is the one it was before the pause:

    {"k": "pause", "seat": host, "left": s, "at": t}                stop the clock with s left
    {"k": "resume", "seat": host, "at": t}                          start it again (no seat:
                                                                    resumed by itself after
                                                                    PAUSE_MAX_S)

[A369] The host can change the room's SPEED mid-auction, to get through a set nobody cares
about without taking its players off the table. Also a control move, left out of the replay:

    {"k": "speed", "seat": host, "v": "quick"|"standard"|"relaxed", "at": t}

It changes only how long the NEXT clock runs: the lot clock from the next lot, the time a
bid leaves from the next bid. A deadline already set is never shortened.

[A174] With the room's trade window on (`rooms.trades`) and two or more people bidding,
the fill round is followed by a trade window before the twelves:

    {"k": "offer",  "seat": pid, "to": pid, "give": person, "get": person}  one for one
    {"k": "answer", "seat": pid, "offer": n, "yes": bool}           accept or decline offer n
    {"k": "withdraw", "seat": pid, "offer": n}                      take your own offer back
    {"k": "ready",  "seat": pid, "on": bool}                        done trading (or not)
    {"k": "trade_end", "seat": host}                                the host closes the window
    {"k": "trade_close"}                                            the window's clock ran out

After every human event the AUTOMATIC bidders reply at once: every computer team, from a
limit fixed when the lot opened, and every human who set a limit. So all the people in the
room see the same exchange, and a human can only ever answer it.

**A lot closes the moment every human is done with it** -- passed, set a limit, leading,
or simply unable to buy -- which is decided from the log alone and so needs no recorded
move. Only a close forced by the CLOCK is recorded (`close`), because time is the one input
the log would otherwise lack. Without the early close, 260 lots at fifteen seconds each is
over an hour.

A bid names the price it raises to, so a bid made against a price somebody has already
beaten is refused as "outbid" rather than applied to a room it no longer describes -- the
same reasoning A119 applied to a room's version counter.
"""

from __future__ import annotations

import dataclasses

import time
from collections import OrderedDict
from dataclasses import dataclass, field

import game.auction as au
from etl.feasibility import Card, Deck, order_errors
from web import rooms
from web.rooms import BID_START, CLOCK_GRACE_S, PRE_MARK, StaleMove, in_pre_auction, pre_flow

LOT_SECONDS = 15         # ratified by the user: fifteen seconds a lot...
BID_WINDOW = 10          # ...and a bid guarantees everyone this long to answer it [A158]
FILL_SECONDS = 20        # a fill-round choice
TWELVE_SECONDS = 150     # choosing a twelve from eighteen (was 90; A171)
RETAIN_SECONDS = 150     # [A140] choosing retentions, everybody at once (was 90; A171)
RTM_SECONDS = 15         # [A140] each Right to Match decision: play, raise, match
TRADE_SECONDS = 120      # [A174] the trade window, closed early by the host or by everyone ready
TRADES_PER_TEAM = 2      # [A174] ratified by the user
TRADES_PRO = 3           # [A311] in a Pro room, ratified by the user


def trades_limit(room) -> int:
    """[A311] Trades each team may make: three in a Pro room, two otherwise -- unless the
    Pro room's host set a number as a house rule [A331]."""
    from web import house_rules
    if "trades" in house_rules.changed(room):
        return house_rules.value(room, "trades")
    return TRADES_PRO if getattr(room, "pro", False) else TRADES_PER_TEAM


# [A369] The host's speeds, ratified by the user: (lot clock, time a bid leaves). Standard
# is None -- the room's own clocks, BID_WINDOW or its house rules. Quick never leaves a bid
# under 8 seconds, the floor A331 set for the house rule: a bid from India needs a round
# trip plus CLOCK_GRACE_S to land (A146, A158), and a shorter window hammers lots on bids
# already sent. Its 6-second lot clock is only the wait for a first bid.
SPEEDS = {"quick": (6, 8), "standard": None, "relaxed": (30, 15)}
SPEED_KIND = "speed"
# [A373] The speed sets the fill-round pick too. In room 295TUN (11 December 2026) the host
# pressed Quick five times in a minute during a fill round it did not touch, and the round
# ran three quarters of an hour. Quick and Relaxed are the house rule's own ends (10, 30).
FILL_SPEEDS = {"quick": 10, "relaxed": 30}


def speed(room) -> str:
    """[A369] The room's speed: the latest speed move, else standard."""
    for mv in reversed(room.moves):
        if mv.get("k") == SPEED_KIND:
            return mv["v"]
    return "standard"


def lot_seconds(room) -> int:
    """How long a lot waits for its first bid: the host's speed [A369], else the room's
    house rule [A331], else LOT_SECONDS."""
    s = SPEEDS.get(speed(room))
    if s is not None:
        return s[0]
    from web import house_rules
    return house_rules.value(room, "lot_seconds")


def fill_seconds(room) -> int:
    """[A373] How long a fill-round pick waits: the host's speed, else the room's house rule
    [A331], else FILL_SECONDS."""
    s = FILL_SPEEDS.get(speed(room))
    if s is not None:
        return s
    from web import house_rules
    return house_rules.value(room, "fill_seconds")


def bid_window(room) -> int:
    """[A331] How long a bid leaves everyone to answer it: BID_WINDOW, or the house rule --
    or the host's speed [A369]."""
    s = SPEEDS.get(speed(room))
    if s is not None:
        return s[1]
    from web import house_rules
    return house_rules.value(room, "bid_window")
MAX_OPEN_OFFERS = 3      # [A174] one seat's open offers at once, so nobody floods the others
PAUSE_MAX_S = 300        # [A249] ratified: a pause resumes by itself after five minutes, so a
                         # host who closes the tab cannot freeze the room (A122's reasoning)
RESUME_FLOOR = BID_WINDOW   # [A249] a resume leaves at least this long on the clock
CONTROL_KINDS = ("pause", "resume")

# [A370] The accelerated auction by nomination, in a 2027 mini room. The host names the set
# after which it starts; from then on no set is called in turn. The host opens a window of
# nominations (with its time limit), every person picks up to NOMINATE_MAX names, sealed,
# the computer franchises pick by what they need, and the names are auctioned in the
# official set order. The host may then ask for more names or finish the auction.
#
#     {"k": "accel_at", "seat": host, "set": code | None}      the cutoff (a CONTROL move,
#                                                              left out of the replay, see
#                                                              `accel_after`)
#     {"k": "accel_open", "seat": host, "w": n, "secs": s}     open nomination window n
#     {"k": "nominate", "seat": pid, "w": n, "names": [...], "done": bool}
#                                                              a person's list (the latest
#                                                              counts); done = finished
#     {"k": "nom_close", "w": n}                               window n's clock ran out
#     {"k": "accel_finish", "seat": host}                      no more names: finish
ACCEL_AT = "accel_at"
ACCEL_OPEN = "accel_open"
ACCEL_FINISH = "accel_finish"
NOMINATE = "nominate"
NOM_CLOSE = "nom_close"
NOMINATE_MAX = 15                 # ratified by the user: fifteen names each, each window
NOMINATE_SECONDS = (120, 180, 300, 600)   # the host's choices for a window's time limit
NOMINATE_DEFAULT = 180
ACCEL_GATE_SECONDS = 300          # the host's choice waits this long, then the room moves
                                  # on by itself (A122's reason: an absent host must not
                                  # freeze the room): names the first time, finish after
ACCEL_GAMES = ("mini",)           # ratified: the 2027 mini auction's rooms only

# [A374] Who runs a team can change once the bidding has started. Each change is a move of
# its own, left out of the replay's move list like the control moves above and applied at
# the place in the log where it was recorded (`seat_controls`): the replay switches the
# team there, so every earlier lot replays exactly as it was played.
#
#     {"k": "seat_ctl", "op": "cpu",  "seat": pid, "fr": short}   a person is removed: a
#                                                                 computer team runs it
#     {"k": "seat_ctl", "op": "seat", "seat": pid, "fr": short}   a newcomer takes over a
#                                                                 computer team's franchise
#     {"k": "seat_ctl", "op": "hand", "seat": pid, "to": pid2, "fr": short}
#                                                                 a seat passes to someone
#                                                                 else; `seat` stops working
SEAT_CTL = "seat_ctl"
SEAT_OPS = ("cpu", "seat", "hand")

# [A377] A person may FINISH their own auction once they are happy with their squad, without
# waiting for the host to end it for everyone. Like a seat change it is a move of its own,
# applied where it was recorded (`seat_controls`), so every lot before it replays exactly:
#
#     {"k": "finish", "seat": pid, "on": bool, "at": t}     done (or, before the fill
#                                                           round, back to bidding)
#
# From there the person is done with every lot (main and accelerated), names nobody in a
# nomination window, declines a Right to Match card (and never raises or matches), and has
# any fill-round place they still owe filled with the best option at once. They still pick
# their twelve with everyone else: a trade window can change squads before that.
FINISH = "finish"
FINISH_PHASES = ("bid", "accel_gate", "nominate", "fill", "rtm_use", "rtm_raise", "rtm_match")
UNFINISH_PHASES = ("bid", "accel_gate", "nominate", "rtm_use", "rtm_raise", "rtm_match")
FINISHED = "finished"             # the flag a finished person carries in `flags`

IGNORED_KINDS = (*CONTROL_KINDS, SPEED_KIND, ACCEL_AT, SEAT_CTL, FINISH)   # [A369-A377]


def seat_controls(room) -> list[tuple[int, dict]]:
    """[A374] Every seat change, with the number of replayed moves recorded before it: the
    place in the replay's own move list where it takes effect. [A377] A finish too."""
    out, q = [], 0
    for mv in room.moves:
        k = mv.get("k")
        if k in (SEAT_CTL, FINISH):
            out.append((q, mv))
        elif k not in IGNORED_KINDS:
            q += 1
    return out


def humans_at_start(room) -> dict[str, str]:
    """[A374] Who held each person's franchise when the bidding began: the seats now, with
    every seat change undone, newest first."""
    humans = {pid: p.franchise for pid, p in room.players.items() if not p.is_cpu}
    for _q, mv in reversed(seat_controls(room)):
        if mv.get("k") != SEAT_CTL:
            continue                      # [A377] a finish changes nobody's seat
        op = mv.get("op")
        if op == "cpu":
            humans[mv["seat"]] = mv["fr"]
        elif op == "seat":
            humans.pop(mv["seat"], None)
        elif op == "hand":
            humans.pop(mv["to"], None)
            humans[mv["seat"]] = mv["fr"]
    return humans


def accel_after(room) -> str | None:
    """[A370] The set after which the accelerated auction by nomination starts: the latest
    cutoff the host set, or None (the unsold re-run as before). A change is only ever
    accepted while every lot played so far sits at or before the new cutoff (`set_accel`),
    so reading the LATEST one replays every earlier lot exactly as it was played."""
    if getattr(room, "game", None) not in ACCEL_GAMES:
        return None
    for mv in reversed(room.moves):
        if mv.get("k") == ACCEL_AT:
            return mv.get("set")
    return None


def round_label(round_no: int) -> str:
    """The round a lot is called in, as a page shows and sends it back: 'main', then
    'accelerated', then 'accelerated-2' and on for further windows of names [A370]."""
    if round_no == 0:
        return "main"
    return "accelerated" if round_no == 1 else f"accelerated-{round_no}"

# [A363] New mega and Pro mini rooms open into the untimed pre-auction stage. The timed
# flow stays for rooms opened before it, and for the older tests, which pin it.
PRE_AUCTION_ON = True
AUCTION_GAMES = ("auction", "mega", "mini")   # 'mega' adds retentions and Right to Match
                                               # [A140]; 'mini' is the 2027 mini auction [A301]


def is_auction(room) -> bool:
    return room.game in AUCTION_GAMES


def premoves_on(room) -> bool:
    """[A350] A Pro mini room's trades and retentions before the auction: on unless its host
    turned the house rule off. Never in a room that is not Pro, nor in any other game."""
    from web import house_rules
    return (getattr(room, "game", None) == "mini" and bool(getattr(room, "pro", False))
            and house_rules.value(room, "premoves") == 1)


class AuctionRoomError(ValueError):
    """A move this room cannot accept -- refused with a 4xx, never a 500."""


class StaleAuctionMove(StaleMove, AuctionRoomError):
    """`submit`'s refusal: still an AuctionRoomError to anyone catching one, and a
    `rooms.StaleMove` carrying the caught-up room to the route that answers it [A146]."""


@dataclass
class RoomAuctionReplay:
    auction: au.Auction
    team_of: dict[str, int]                 # human player_id -> team index
    phase: str      # pretrade | preretain | retain | gate | bid | accel_gate | nominate | rtm_use | rtm_raise | rtm_match | fill | trade | twelve | complete | failed
    lot: au.Lot | None = None
    round_no: int = 0
    bids: list[au.Bid] = field(default_factory=list)
    proxies: dict[int, int] = field(default_factory=dict)
    passed: set[int] = field(default_factory=set)
    fill_team: int | None = None
    fill_options: list[Card] = field(default_factory=list)
    twelves: dict[str, tuple[list[Card], Card]] = field(default_factory=dict)
    # [A140] mega rooms: the retention phase, and a Right to Match being decided
    pools: dict[int, list[Card]] = field(default_factory=dict)
    retained: dict[int, list[Card]] = field(default_factory=dict)
    rtm_team: int | None = None             # the human being asked
    rtm_other: int | None = None            # the winner (use, match) or holder (raise)
    rtm_price: int | None = None
    failed_team: int | None = None          # [A150] a team with no legal twelve
    # [A170] Each human's standing passes ("all", or (set, round)), so the API can say
    # that a player is skipping -- `passed` alone is only this lot.
    flags: dict[int, set] = field(default_factory=dict)
    # [A174] the trade window: every offer made (by number), every trade completed, who
    # has said they are done, and how many trades each team has used. `trades` stays on
    # every later phase too, so the room can announce a trade that closed the window.
    offers: list["Offer"] = field(default_factory=list)
    trades_per_team: int = TRADES_PER_TEAM  # [A311] three in a Pro room
    # [A331] a mega room's house rule on retentions, so the retention screen, the timeout's
    # suggestion and the route all read the number the replay played
    max_retentions: int | None = None       # None: the standard number (au.MAX_RETENTIONS)
    trades: list["Trade"] = field(default_factory=list)
    trade_ready: set[int] = field(default_factory=set)
    # [A231] Answers derived from this state, kept with it so a poll does not recompute
    # them. A replay is cached per move count and never changed once built, so whatever
    # is worked out from it stays right until the next move makes a new replay.
    memo: dict = field(default_factory=dict, repr=False, compare=False)
    # [A350] a Pro mini room before the auction: the mini preset as the moves so far have
    # left it (squads, purses, salaries, released lists), and each person's sealed retention
    preset: object = None
    pre_retained: dict = field(default_factory=dict)
    # [A370] the accelerated auction by nomination: windows opened so far, this window's
    # time limit, each person's sealed list (team -> person ids), who has said they are
    # done, and every player who may be named (in the official order)
    accel_window: int = 0
    nom_seconds: int = 0
    nominations: dict = field(default_factory=dict)
    nom_done: set = field(default_factory=set)
    nominable: list = field(default_factory=list)

    @property
    def pid_of(self) -> dict[int, str]:
        return {i: pid for pid, i in self.team_of.items()}

    @property
    def next_price(self) -> int | None:
        if self.lot is None:
            return None
        return au.next_price(self.bids[-1].price) if self.bids else self.lot.base

    @property
    def leader(self) -> int | None:
        return self.bids[-1].team if self.bids else None

    def stage(self) -> tuple:
        """What the room is waiting on, as a comparable value: when it changes, a new
        clock starts."""
        if self.phase == "bid":
            return ("bid", self.round_no, self.lot.index)
        if self.phase == "fill":
            return ("fill", self.fill_team, len(self.auction.teams[self.fill_team].squad))
        if self.phase.startswith("rtm"):
            return (self.phase, self.round_no, self.lot.index)
        if self.phase in ("accel_gate", "nominate"):
            return (self.phase, self.accel_window)          # [A370] a fresh clock each time
        return (self.phase,)

    def can_bid(self, team: au.Team) -> bool:
        return (self.phase == "bid" and team.may_buy(self.lot.card)
                and team.max_bid() >= self.next_price)

    def human_done(self, team_index: int, flags: dict[int, set]) -> bool:
        team = self.auction.teams[team_index]
        return (team_index in self.passed or team_index in self.proxies
                or self.leader == team_index or not self.can_bid(team)
                or "all" in flags.get(team_index, set())
                or FINISHED in flags.get(team_index, set())                       # [A377]
                or (self.lot.set_code, self.round_no) in flags.get(team_index, set()))

    def finished(self, team_index: int | None) -> bool:
        """[A377] Whether this person has finished their own auction."""
        return team_index is not None and FINISHED in self.flags.get(team_index, set())

    def skipping(self, team_index: int) -> str | None:
        """[A170] 'all' or 'set' when this human is passing on the current lot because of
        an earlier Skip, None otherwise. A bid or limit clears it."""
        f = self.flags.get(team_index, set())
        if "all" in f:
            return "all"
        if self.lot is not None and (self.lot.set_code, self.round_no) in f:
            return "set"
        return None

    def waiting_on(self) -> list[str]:
        """The humans the room is waiting for right now."""
        if self.phase == "fill":
            return [self.pid_of[self.fill_team]] if self.fill_team in self.pid_of else []
        if self.phase == "twelve":
            return [pid for pid in self.team_of if pid not in self.twelves]
        if self.phase == "retain":
            return [pid for pid, i in self.team_of.items() if i not in self.retained]
        if self.phase in ("trade", "pretrade"):
            return [pid for pid, i in self.team_of.items() if i not in self.trade_ready]
        if self.phase == "preretain":
            return [pid for pid, i in self.team_of.items() if i not in self.pre_retained]
        if self.phase == "gate":
            return []                     # [A363] the host starts the bidding
        if self.phase == "nominate":      # [A370]
            return [pid for pid, i in self.team_of.items() if i not in self.nom_done]
        if self.phase.startswith("rtm"):
            return [self.pid_of[self.rtm_team]]
        return []

    def trades_used(self, team_index: int) -> int:
        return sum(team_index in (t.a, t.b) for t in self.trades)

    def arrived(self, team_index: int) -> set[str]:
        """People who came to this team in a trade: they may not be traded on."""
        out = set()
        for t in self.trades:
            if t.a == team_index and t.b_gave is not None:      # [A350] a cash trade: none
                out.add(t.b_gave.person_id)
            elif t.b == team_index:
                out.add(t.a_gave.person_id)
        return out

    def all_arrived(self) -> frozenset[str]:
        """[A350] Everybody who has changed hands in a trade, whichever team he is with."""
        return frozenset(p for t in self.trades for p in
                         ((t.a_gave.person_id,) + ((t.b_gave.person_id,) if t.b_gave else ())))

    def pre_offer_errors(self, a: int, b: int, give: Card, get: Card | None) -> list[str]:
        """[A350] Every rule of the window before a mini auction, from `a`'s side: the
        window's own (people only, trades left) and `game.premoves.trade_errors` for the
        squads and the money. `get` None is a cash offer: `b` pays `give`'s salary."""
        from game import premoves as pm
        teams = self.auction.teams
        if a == b:
            return ["you cannot trade with yourself"]
        if b not in self.team_of.values():
            return ["trades are between the people in the room, not the computer franchises"]
        errors = []
        n = self.trades_per_team
        if self.trades_used(a) >= n:
            errors.append(f"you have used your {n} trades")
        if self.trades_used(b) >= n:
            errors.append(f"{teams[b].short} has used its {n} trades")
        return errors + pm.trade_errors(
            self.preset, pm.Trade(teams[a].short, teams[b].short, give.person_id,
                                  get.person_id if get is not None else None),
            self.all_arrived())

    def offer_errors(self, a: int, b: int, give: Card, get: Card) -> list[str]:
        """[A174] Every rule of the window, from `a`'s side. `game.auction.trade_errors` is
        the squad half; the rest is the window's own."""
        teams = self.auction.teams
        errors = []
        if a == b:
            return ["you cannot trade with yourself"]
        if b not in self.team_of.values():
            return ["trades are between the people in the room, not the computer franchises"]
        n = self.trades_per_team
        if self.trades_used(a) >= n:
            errors.append(f"you have used your {n} trades")
        if self.trades_used(b) >= n:
            errors.append(f"{teams[b].short} has used its {n} trades")
        if is_legend(give) or is_legend(get):
            errors.append("a career legend stays with the player who brought him")
        if give.person_id in self.arrived(a):
            errors.append(f"{give.name} arrived in a trade and cannot be traded on")
        if get.person_id in self.arrived(b):
            errors.append(f"{get.name} arrived in a trade and cannot be traded on")
        return errors + au.trade_errors(teams[a], teams[b], give, get)

    @property
    def retention_lost(self) -> dict[int, list[tuple[Card, int]]]:
        """[A141] Legends each human claimed and lost to a better season elsewhere."""
        return getattr(self.auction, "retention_lost", {})


# --- replay --------------------------------------------------------------------------------

_CACHE: "OrderedDict[tuple, RoomAuctionReplay]" = OrderedDict()
_CACHE_SIZE = 64


LEGEND_PREFIX = "legend:"


def is_legend(card: Card) -> bool:
    return card.person_id.startswith(LEGEND_PREFIX)


def legend_name(raw) -> str:
    """A legend's name as other people see it. A career saved before names were checked
    could carry markup, and this name is drawn on every seat's screen, so it is cleaned
    here whatever was stored (A152's rule)."""
    name = "".join(ch for ch in str(raw) if ch not in "<>" and ord(ch) >= 32 and ord(ch) != 127)
    return name.strip()[:30] or "Legend"


def legend_cards(room, pids=None) -> dict[str, list[Card]]:
    """[A215] Each person's career legends as cards: the saved card, with a person id of its
    own (every legend was `career-you`) so two can share a squad list, a scorecard and the
    caps without one being mistaken for the other. [A311] A seat may hold more than one;
    the first keeps the id a room has always given it, the rest add their place."""
    from tools.snapshot_deck import _card_from
    from web.rooms import seat_legends

    out = {}
    for pid in (getattr(room, "legends", None) or {}):
        if pids is not None:
            # [A374] the seats as the bidding began: a legend stays with his franchise
            # whoever runs it now
            if pid not in pids:
                continue
        else:
            p = room.players.get(pid)
            if p is None or p.is_cpu:
                continue
        cards = []
        for i, leg in enumerate(x for x in seat_legends(room, pid) if x):
            card = _card_from(leg["card"])
            cards.append(dataclasses.replace(
                card, person_id=LEGEND_PREFIX + pid + (f":{i}" if i else ""),
                name=legend_name(leg["name"]), fs_id=0, franchise=None))
        if cards:
            out[pid] = cards
    return out


def legend_errors(team: au.Team, chosen: list[Card]) -> list[str]:
    """[A215] Retentions must leave room for the legend: he takes a place and may be
    overseas."""
    if not team.legends:
        return []
    errors = []
    squad = chosen + list(team.legends)
    if sum(c.overseas is True for c in squad) > team.overseas_cap:      # [A334] the room's own
        errors.append("too many overseas players with your legend")
    elif not au.twelve_feasible(squad, team.squad_size - len(squad)):
        errors.append("no legal twelve could be built around them and your legend")
    return errors


def replay(room, deck: Deck) -> RoomAuctionReplay:
    """The room's auction as of its move log. Cached per (room, seed, moves so far): the
    log only ever grows, so that triple names one state exactly, and every seat polling
    the room once a second would otherwise rebuild the same auction over and over."""
    humans = humans_at_start(room)                                  # [A374]
    controls = seat_controls(room)
    mega = room.game == "mega"
    mini = room.game == "mini"
    # [A301] a mini auction's squads are the real retained ones: no legends, no trades
    trades = bool(getattr(room, "trades", False)) and not mini
    limit = trades_limit(room)
    legends = {} if mini else legend_cards(room, humans)
    from web import house_rules
    house = (house_rules.value(room, "retentions"), house_rules.value(room, "rtm_cards"))
    economy = None if mini else house_rules.economy(room)          # [A334]
    pre = premoves_on(room)                                         # [A350]
    key = (room.code, room.seed, len(room.moves), tuple(sorted(humans.items())), mega, mini, trades,
           limit, house, economy, pre, pre_flow(room),       # [A363] which flow it opened in
           accel_after(room),                                 # [A370] the host's cutoff
           tuple(sorted((pid, c.person_id, c.display, c.bat_scoring, c.bowl_scoring)
                        for pid, cs in legends.items() for c in cs)))
    hit = _CACHE.get(key)
    if hit is not None:
        _CACHE.move_to_end(key)
        return hit
    moves = [m for m in room.moves if m.get("k") not in IGNORED_KINDS]   # [A249, A369]
    result = _replay(room.seed, humans, moves, deck, mega, trades, legends, mini, limit,
                     max_retentions=house[0], rtm_cards=house[1], economy=economy, premoves=pre,
                     accel=accel_after(room), controls=controls)
    _CACHE[key] = result
    if len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return result


def settle_shared(retained: dict[int, list[Card]], pools: dict[int, list[Card]], seed: int):
    """[A141] A legend two humans both claimed goes to the franchise with his BETTER
    SEASON -- the higher-rated of that franchise's own seasons of him, whichever season
    either side actually asked to keep. Ratified by the user in place of first-come, which
    rewarded whoever clicked fastest.

    Ties go to the higher-rated season actually claimed, then to a hash of the room's seed:
    a tie is rare (it needs two franchises with equally rated best seasons of one man) and
    must still be decided the same way on every replay.

    Returns ({team: the retentions it keeps, in its own order}, {team: [(card, winner)]}).
    A loser keeps the rest in the order they chose them, so their slabs close up and the
    place they lost becomes a Right to Match card."""
    claims: dict[str, list[tuple[int, Card]]] = {}
    for t, cards in retained.items():
        for c in cards:
            claims.setdefault(c.person_id, []).append((t, c))
    lost: dict[int, list[tuple[Card, int]]] = {}
    for pid, contenders in claims.items():
        if len(contenders) < 2:
            continue

        def best(team_index):
            return max(((x.display or 0), x.rating)
                       for x in pools[team_index] if x.person_id == pid)

        winner = max(contenders, key=lambda tc: (best(tc[0]), ((tc[1].display or 0),
                                                               tc[1].rating),
                                                 au._mix(seed, au._pid(pid), tc[0], 7)))[0]
        for t, c in contenders:
            if t != winner:
                lost.setdefault(t, []).append((c, winner))
    settled = {t: [c for c in cards if not any(c is lc for lc, _ in lost.get(t, []))]
               for t, cards in retained.items()}
    return settled, lost


@dataclass
class Offer:
    """[A174] One offer: team `a` gives `give` to team `b` for `get`. Open until answered,
    withdrawn, or VOID -- an offer goes void the moment either side completes some other
    trade, because the squads it was made against no longer exist, and accepting it would
    apply a swap neither person saw."""
    n: int
    a: int
    b: int
    give: Card
    get: Card | None                # [A350] None: a cash offer, before a mini auction only
    # `state`, not `status`: tests/test_room_schema.py reads every status assignment in
    # this file as a ROOM status, which is the guard it exists to be.
    state: str = "open"             # open | accepted | declined | withdrawn | void


@dataclass
class Trade:
    """[A174] A completed trade, in the order trades completed."""
    n: int
    offer: int
    a: int
    b: int
    a_gave: Card
    b_gave: Card | None             # [A350] None: `b` paid `a_gave`'s salary in cash
    a_paid: int                     # what `a` had paid for the player it gave (before a
    b_paid: int                     # mini auction: his salary)


def _person(squad: list[Card], person_id) -> Card:
    card = next((c for c in squad if c.person_id == person_id), None)
    if card is None:
        raise AuctionRoomError("that player is not in the squad")
    return card


def _window_over(state: RoomAuctionReplay, humans: set[int]) -> bool:
    """[A174] The window closes itself once everyone has said they are done, or once no two
    people can still trade with each other -- decided from the log alone, like a lot that
    every human is done with, so neither needs a recorded move."""
    if humans <= state.trade_ready:
        return True
    return sum(state.trades_used(h) < state.trades_per_team for h in humans) < 2


class _Pause(Exception):
    def __init__(self, kind: str, team: int, other: int, price: int):
        super().__init__(kind)
        self.kind, self.team, self.other, self.price = kind, team, other, price


class _RoomRtm(au.Human):
    """The humans' side of a Right to Match, read from the room's log. Handed to the
    engine's own `_right_to_match`, so the rule is the single-player one exactly -- only
    where each human answer comes from differs."""

    def __init__(self, moves, pos, team_of, flags, sync=None):
        self.moves, self.pos, self.team_of = moves, pos, team_of
        self.flags, self.sync = flags, sync

    def _take(self, kind, team, other, price):
        if self.sync is not None:
            self.sync(self.pos)           # [A374] only a handover can land here
        if self.pos >= len(self.moves):
            raise _Pause(kind, team.index, other.index, price)
        mv = self.moves[self.pos]
        pid_of = {i: p for p, i in self.team_of.items()}
        if mv.get("k") != kind or mv.get("seat") != pid_of.get(team.index):
            raise AuctionRoomError(f"move {self.pos}: expected {team.short}'s {kind}")
        self.pos += 1
        return mv

    def rtm_use(self, auction, team, lot, price, winner):
        # Someone who skipped to the end is not held up by questions: exactly single
        # player's `pall`, which declines every card without asking.
        if "all" in self.flags.get(team.index, set()) or self._finished(team):
            return False
        return bool(self._take("rtm_use", team, winner, price)["use"])

    def rtm_raise(self, auction, team, lot, price, holder):
        if self._finished(team):          # [A377] no raise: the card is matched at the hammer
            return price
        return int(self._take("rtm_raise", team, holder, price)["price"])

    def rtm_match(self, auction, team, lot, price, winner):
        if self._finished(team):          # [A377]
            return False
        return bool(self._take("rtm_match", team, winner, price)["yes"])

    def _finished(self, team) -> bool:
        """[A377] Finished, counting a finish recorded while this question waits."""
        if self.sync is not None:
            self.sync(self.pos)
        return FINISHED in self.flags.get(team.index, set())


_RESERVE: dict[int, list[Card]] = {}


def _reserve(deck: Deck) -> list[Card]:
    """Every card in the deck, built once per deck rather than once per replay."""
    key = id(deck)
    if key not in _RESERVE:
        if len(_RESERVE) > 4:           # [A335] the whole deck and an era's, side by side
            _RESERVE.clear()
        _RESERVE[key] = au.reserve_of(deck)
    return _RESERVE[key]


def mini_preset():
    """[A301] The committed 2027 preset (A297), or an AuctionRoomError when the deployment
    lacks it -- a mini room cannot be played without the real retained squads."""
    from tools.snapshot_mini import load_preset
    preset = load_preset()
    if preset is None:
        raise AuctionRoomError("the 2027 mini auction is not available on this server")
    return preset


def _replay(seed: int, humans: dict[str, str], moves: list[dict], deck: Deck,
            mega: bool = False, trades: bool = False,
            legends: dict[str, list[Card]] | None = None, mini: bool = False,
            trades_per_team: int = TRADES_PER_TEAM, *,
            max_retentions: int | None = None,
            rtm_cards: int | None = None,
            economy: "au.Economy | None" = None,
            premoves: bool = False,
            accel: str | None = None,
            controls: list[tuple[int, dict]] | None = None) -> RoomAuctionReplay:
    """[A301] `mini` plays the 2027 mini auction: the real retained squads, purses and
    places (`game.mini2027.Preset`), the official list (A356), the mini computer bidding
    (`game.auction.mini_ceiling`), and a fill round that stops at a squad of 18 -- exactly
    `game.auction.run_mini_auction`'s rules, with people in the seats. No Right to Match, no
    legends, no trades after the auction.

    [A350] `premoves` (a Pro mini room's house rule) puts a trade window and then a sealed
    retention step BEFORE the auction (`_pre_moves`); the auction runs on the preset they
    leave behind, exactly as on the real one.

    [A370] `accel` (a set code) ends the main round after that set; the accelerated auction
    then runs by nomination, window by window (see ACCEL_AT). None keeps the re-run of every
    unsold player, as every room before it."""
    if max_retentions is None:          # [A331] read when called, never frozen at import
        max_retentions = au.MAX_RETENTIONS
    preset = mini_preset() if mini else None
    # [A363] Opened under the pre-auction flow: no clock before bidding, retentions are a
    # SET (each seat's latest counts, so a seat may change its mind until bidding starts,
    # and a seat that has left or moved franchise simply has none), and the first lot waits
    # for the host's BID_START.
    pre = bool(moves) and moves[0].get("k") == PRE_MARK
    pos = 1 if pre else 0
    pre_trades: list = []
    pre_kept: dict = {}
    pre_preset = None
    if mini and premoves and humans:
        paused, adjusted, pos, pre_trades, pre_kept, pre_preset = _pre_moves(
            seed, preset, humans, moves, trades_per_team, start=pos, pre=pre)
        if paused is not None:
            return paused
        preset = adjusted
    teams = (au.make_mini_teams(preset, seed, humans=frozenset(humans.values())) if mini
             else au.make_teams(seed, humans=frozenset(humans.values()), economy=economy))
    by_short = {t.short: t.index for t in teams}
    team_of = {pid: by_short[short] for pid, short in humans.items()}
    human_idx = set(team_of.values())
    for pid, cards in (legends or {}).items():
        if pid in team_of:
            teams[team_of[pid]].legends = list(cards)
    # [A335] A Pro room's era: retentions, the catalogue, the register and the fill round's
    # reserve come from its seasons, and the whole deck only as the very last resort.
    whole = deck
    deck = au.era_deck(deck, economy.era if economy is not None else None)

    kept: set[str] = set()
    lost: dict = {}
    if mega:
        # [A140, A141] Retentions, everybody at once and SEALED: nobody sees anyone
        # else's picks, so speed decides nothing. Once every human is in, a legend two of
        # them claimed goes to the franchise with his better season (`settle_shared`);
        # the computer teams then keep theirs from what is left.
        pools = {t.index: au.retention_pool(deck, t.franchise) for t in teams}
        retained: dict[int, list[Card]] = {}
        if pre:
            end = _pre_end(moves, pos)
            latest: dict[int, dict] = {}
            for mv in moves[pos:end]:
                if mv.get("k") != "retain":
                    raise AuctionRoomError("expected a retention before the bidding")
                h = team_of.get(mv.get("seat"))
                if h is None or mv.get("fr", teams[h].short) != teams[h].short:
                    continue                  # left, or picked for a franchise since given up
                latest[h] = mv
            for h, mv in latest.items():
                retained[h] = _retained_cards(pools[h], teams[h], mv["picks"], max_retentions)
            if len(retained) < len(human_idx):
                return RoomAuctionReplay(au.Auction(seed, [], teams), team_of, "retain",
                                         pools=pools, retained=dict(retained),
                                         max_retentions=max_retentions)
            pos = end
        while len(retained) < len(human_idx):
            if pos >= len(moves):
                return RoomAuctionReplay(au.Auction(seed, [], teams), team_of, "retain",
                                         pools=pools, retained=dict(retained),
                                         max_retentions=max_retentions)
            mv = moves[pos]
            pos += 1
            h = team_of.get(mv.get("seat"))
            if mv.get("k") != "retain" or h is None or h in retained:
                raise AuctionRoomError(f"move {pos - 1}: expected a retention")
            if any(not 0 <= i < len(pools[h]) for i in mv["picks"]):
                raise AuctionRoomError("no such player to retain")
            chosen = [pools[h][i] for i in mv["picks"]]
            errors = (au.retention_errors(teams[h], chosen, max_retentions)
                      + legend_errors(teams[h], chosen))
            if errors:
                raise AuctionRoomError("; ".join(errors))
            retained[h] = chosen
        settled, lost = settle_shared(retained, pools, seed)
        for h, chosen in settled.items():
            au.retain(teams[h], chosen, rtm_cards)
            kept |= {c.person_id for c in chosen}
        for t in teams:
            if not t.human:
                chosen = au.cpu_retain(t, [c for c in pools[t.index] if c.person_id not in kept],
                                       kept, max_retentions)
                au.retain(t, chosen, rtm_cards)
                kept |= {c.person_id for c in chosen}

    # [A215] A career legend joins his player's squad before the bidding: free, outside the
    # purse, one of the eighteen places. After retentions, which were checked to leave room.
    for t in teams:
        for lg in t.legends:
            t.squad.append(lg)
            t.paid.append(0)
    if mini:
        lots = au.mini_catalogue(preset.lots, seed, preset.sets)
        auction = au.Auction(seed, lots, teams, register=[], reserve=[lot.card for lot in lots],
                             market=au.mini_market(preset))
        auction.pre_trades = pre_trades           # [A350] announced and listed for the room
    else:
        lots = au.build_catalogue(deck, seed, frozenset(kept), economy)
        listed = {lot.card.person_id for lot in lots} | kept
        register = [c for c in au.draw_seasons(deck, seed) if c.person_id not in listed]
        auction = au.Auction(seed, lots, teams, mega=mega, register=register,
                             reserve=_reserve(deck),
                             outside=_reserve(whole) if deck is not whole else [])
    if mega:
        auction.retention_lost = lost
    if pre:
        # [A363] Everything before the bidding is settled; the first lot waits for the host.
        if pos < len(moves) and moves[pos].get("k") == BID_START:
            pos += 1
        else:
            return RoomAuctionReplay(auction, team_of, "gate",
                                     pools=pools if mega else {},
                                     retained=dict(retained) if mega else {},
                                     max_retentions=max_retentions, preset=pre_preset,
                                     pre_retained=dict(pre_kept), trades=list(pre_trades))
    flags: dict[int, set] = {i: set() for i in human_idx}

    # [A374] Seat changes, applied where they were recorded. Every place below that waits
    # on a person calls `sync` first: the replay reaches that place with `pos` equal to the
    # number of moves recorded before the change, so a change lands at the same point on
    # every replay, and nothing before it moves.
    pending = list(controls or ())
    applied = 0

    def sync(at: int) -> list[tuple[str, int, dict]]:
        nonlocal applied
        out = []
        while applied < len(pending) and pending[applied][0] <= at:
            mv = pending[applied][1]
            applied += 1
            if mv.get("k") == FINISH:                                   # [A377]
                h = team_of.get(mv.get("seat"))
                if h is None:
                    raise AuctionRoomError("only a person playing can finish")
                if mv.get("on", True):
                    flags[h].add(FINISHED)
                else:
                    flags[h].discard(FINISHED)
                out.append(("finish" if mv.get("on", True) else "unfinish", h, mv))
                continue
            h = by_short.get(mv.get("fr"))
            op = mv.get("op")
            if h is None or op not in SEAT_OPS:
                raise AuctionRoomError("not a seat change")
            if op == "cpu":
                if team_of.get(mv.get("seat")) != h:
                    raise AuctionRoomError("that seat does not run this franchise")
                del team_of[mv["seat"]]
                human_idx.discard(h)
                teams[h].human = False
            elif op == "seat":
                if teams[h].human or mv.get("seat") in team_of:
                    raise AuctionRoomError("that franchise already has a person")
                team_of[mv["seat"]] = h
                human_idx.add(h)
                teams[h].human = True
                flags[h] = set()
            else:
                if team_of.get(mv.get("seat")) != h or mv.get("to") in team_of:
                    raise AuctionRoomError("that seat does not run this franchise")
                del team_of[mv["seat"]]
                team_of[mv["to"]] = h
                flags.get(h, set()).discard(FINISHED)   # [A377] the newcomer has not finished
            out.append((op, h, mv))
        return out

    def full() -> bool:
        return all(t.open_places == 0 for t in teams)

    def bid_lot(lot: au.Lot, round_no: int, round_name: str) -> RoomAuctionReplay | None:
        """One lot from its opening to its hammer: the state to pause on if the room is
        waiting for somebody, else None once it is decided."""
        nonlocal pos
        state = RoomAuctionReplay(auction, team_of, "bid", lot=lot, round_no=round_no,
                                  flags=flags)
        def ceiling(t: au.Team) -> int:
            return (au.mini_ceiling(t, lot, seed, round_no, auction.market) if mini
                    else au.cpu_ceiling(t, lot, seed, round_no, mega))

        auto = {t.index: ceiling(t) for t in teams if not t.human}

        def reply():
            state.bids = au.continue_bidding(lot, state.bids, {**auto, **state.proxies},
                                             seed, round_no)

        reply()                           # the computer teams open the bidding
        closed = False
        while True:
            if all(state.human_done(h, flags) for h in human_idx):
                break
            # [A374] A seat changed hands while this lot was open: a computer team takes
            # over at once with its own limit; a newcomer starts free to bid, keeping a
            # lead the computer team had. Only HERE, where the room waits: a lot every
            # person is already done with was decided before the change was made.
            changes = sync(pos)
            for op, h, _mv in changes:
                if op == "cpu":
                    auto[h] = ceiling(teams[h])
                    state.proxies.pop(h, None)
                    state.passed.discard(h)
                elif op == "seat":
                    auto.pop(h, None)
            if changes:
                reply()
                if all(state.human_done(h, flags) for h in human_idx):
                    break
            if pos >= len(moves):
                return state              # waiting on the people
            mv = moves[pos]
            if mv.get("lot") != lot.index or mv.get("r") != round_no:
                if _earlier(mv, lot.index, round_no):
                    raise AuctionRoomError(f"move {pos} is for another lot")
                # [A170] A log written before a bid could undo a pass: back then this
                # lot closed the moment the bidder led, with nothing recorded, and the
                # next move is for whatever came after it. `submit` only ever records
                # a move for the lot on screen, so a log written since never gets here.
                break
            pos += 1
            kind = mv["k"]
            if kind == "close":
                closed = True
                break
            if kind == "skip_lot":
                # [A249] The host skips this one player for the whole room: every human
                # is out of the lot and nobody bids again. Nothing else needs undoing --
                # every reply already ran the automatic bidding (computer teams and
                # human limits alike) to its end -- so a human leading keeps him there.
                state.passed.update(human_idx)
                continue
            if kind in ("skip_set", "skip_all"):
                # [A171] The host's skip is the ROOM's: every human passes this lot and
                # the rest of the set (or everything), so nobody is left half-in a set
                # the others have abandoned -- the shape A170 had to untangle.
                mark = (lot.set_code, round_no) if kind == "skip_set" else "all"
                for x in human_idx:
                    state.passed.add(x)
                    flags[x].add(mark)
                reply()
                continue
            h = team_of[mv["seat"]]
            team = teams[h]
            if kind in ("bid", "limit"):
                # [A170] Bidding puts you back in. A pass, a skipped set or a skip to
                # the end used to stand while the same player kept bidding, so the
                # moment the other side led the lot was hammered with no chance to
                # answer -- room KF3LLG lost lots 8, 14, 16 and 29 that way.
                state.passed.discard(h)
                flags[h].discard((lot.set_code, round_no))
                flags[h].discard("all")
            if kind == "bid":
                if not state.can_bid(team) or mv["p"] != state.next_price:
                    raise AuctionRoomError(f"move {pos - 1}: not a valid bid")
                state.bids.append(au.Bid(h, mv["p"]))
            elif kind == "limit":
                state.proxies[h] = min(mv["max"], team.max_bid())
            else:
                state.passed.add(h)
                if kind == "pass_set":
                    flags[h].add((lot.set_code, round_no))
                elif kind == "pass_all":
                    flags[h].add("all")
            reply()
        if not closed and pos < len(moves) and moves[pos].get("k") == "close" \
                and moves[pos].get("lot") == lot.index and moves[pos].get("r") == round_no:
            pos += 1                      # a clock close that raced the last human
        if not (mega and state.bids):
            _commit(auction, lot, round_name, state.bids)
            return None
        policy = _RoomRtm(moves, pos, team_of, flags, sync)
        auction.current_bids = state.bids
        try:
            buyer, price, event = au._right_to_match(
                auction, lot, state.bids[-1].team, state.bids[-1].price,
                {**auto, **state.proxies}, policy)
        except _Pause as p:
            state.phase = p.kind
            state.rtm_team, state.rtm_other, state.rtm_price = p.team, p.other, p.price
            return state
        pos = policy.pos
        team = teams[buyer]
        team.squad.append(lot.card)
        team.paid.append(price)
        team.purse -= price
        auction.sales.append(au.Sale(lot, round_name, buyer, price, list(state.bids), event))
        return None

    cutoff = accel and _upto(auction.lots, accel)
    for lot in (cutoff if cutoff else auction.lots):
        if full():
            break
        paused = bid_lot(lot, 0, "main")
        if paused is not None:
            return paused
    if not cutoff:
        for lot in auction.unsold:
            if full():
                break
            paused = bid_lot(lot, 1, "accelerated")
            if paused is not None:
                return paused
    else:
        # [A370] The accelerated auction by nomination, window by window.
        auction.accel_lists = []
        w = 0
        while not full() and auction.unsold:
            sync(pos)                                                   # [A374]
            if pos >= len(moves):
                return RoomAuctionReplay(auction, team_of, "accel_gate", accel_window=w,
                                         flags=flags)
            mv = moves[pos]
            if mv.get("k") == ACCEL_FINISH:
                pos += 1
                break
            if mv.get("k") != ACCEL_OPEN or mv.get("w", w + 1) != w + 1:
                raise AuctionRoomError(f"move {pos}: expected the host's call on more names")
            pos += 1
            w += 1
            secs = mv.get("secs", NOMINATE_DEFAULT)
            eligible = auction.unsold
            ids = {x.card.person_id for x in eligible}
            noms: dict[int, list[str]] = {}
            # [A377] a person who has finished names nobody and is not waited for
            done: set[int] = {h for h in human_idx if FINISHED in flags.get(h, set())}
            while not human_idx <= done:
                for op, h, _mv in sync(pos):                            # [A374]
                    if op == "cpu":
                        noms.pop(h, None)
                        done.discard(h)
                    elif op == "finish":
                        noms.pop(h, None)
                        done.add(h)
                    elif op == "unfinish":
                        done.discard(h)
                if human_idx <= done:
                    break
                if pos >= len(moves):
                    return RoomAuctionReplay(auction, team_of, "nominate", accel_window=w,
                                             nom_seconds=secs, nominations=dict(noms),
                                             nom_done=set(done), nominable=list(eligible),
                                             flags=flags)
                mv = moves[pos]
                if mv.get("k") == NOM_CLOSE and mv.get("w") == w:
                    pos += 1
                    break
                if mv.get("k") != NOMINATE or mv.get("w") != w or mv.get("seat") not in team_of:
                    raise AuctionRoomError(f"move {pos}: expected a nomination")
                pos += 1
                names = list(dict.fromkeys(mv.get("names") or []))
                if len(names) > NOMINATE_MAX:
                    raise AuctionRoomError(f"at most {NOMINATE_MAX} names")
                if any(n not in ids for n in names):
                    raise AuctionRoomError("that player cannot be named")
                h = team_of[mv["seat"]]
                noms[h] = names
                if mv.get("done"):
                    done.add(h)
                else:
                    done.discard(h)
            chosen = {n for names in noms.values() for n in names}
            for t in teams:
                if not t.human:
                    chosen |= set(cpu_nominations(auction, t, eligible, seed, w))
            listed = [x for x in eligible if x.card.person_id in chosen]
            auction.accel_lists.append([x.index for x in listed])
            for x in human_idx:               # a skip to the end ends one window only
                flags[x].discard("all")
            for lot in listed:
                if full():
                    break
                paused = bid_lot(lot, w, "accelerated")
                if paused is not None:
                    paused.accel_window = w
                    return paused

    # The fill round: every team still short takes a player at the minimum price,
    # fewest-players first, from `game.auction.fill_options` -- the one rule both the
    # single-player auction and a room use, so the two cannot drift [A150].
    stranded: set[int] = set()
    while True:
        # places a team MUST fill: all of them, or up to 18 in a mini auction [A301]
        short = [t for t in teams if t.required_places > 0 and t.index not in stranded]
        if not short:
            break
        team = min(short, key=lambda t: (len(t.squad), t.index))
        options = au.fill_options(auction, team)
        if not options:
            stranded.add(team.index)
            auction.stranded.append(team.index)
            continue
        if team.human:
            sync(pos)                       # [A374] only where the room would wait
        if team.human and FINISHED in flags.get(team.index, set()):
            # [A377] finished: the best option, as an absent seat's pick (A373), unrecorded
            # because the finish already in the log decides it on every replay
            card = options[0]
        elif team.human:
            if pos >= len(moves):
                return RoomAuctionReplay(auction, team_of, "fill", fill_team=team.index,
                                         fill_options=options, flags=flags)
            mv = moves[pos]
            if mv.get("k") != "fill" or team_of.get(mv.get("seat")) != team.index:
                raise AuctionRoomError(f"move {pos}: expected {team.short}'s fill choice")
            pos += 1
            if not 0 <= mv["i"] < len(options):
                raise AuctionRoomError("no such fill option")
            card = options[mv["i"]]
        else:
            card = max(options, key=lambda c: au.need(team, c) * au.value_curve(c.display, mega, mini))
        team.squad.append(card)
        team.paid.append(au.MIN_PRICE)
        team.purse -= au.MIN_PRICE
        auction.fills += 1
        lot = next((x for x in auction.unsold if x.card is card),
                   au.Lot(-1, card, "REG", au.MIN_PRICE))
        auction.sales.append(au.Sale(lot, "fill", team.index, au.MIN_PRICE,
                                     [au.Bid(team.index, au.MIN_PRICE)]))

    # [A150] The last line of defence. `fill_options` widens to the whole deck, so a team
    # left without a legal twelve should not happen -- but if one ever is, the room ENDS
    # with a reason rather than raising on every poll (the twelve step and `room_sides`
    # both need a legal twelve for every team, human or computer, and would crash).
    # `twelve_feasible(squad, 0)` is the exact legality test (no wildcard places left to
    # assume anything about), and ~500x cheaper than building the best twelve itself --
    # measured 0.03 ms a team against 16 ms, on every uncached replay of this phase.
    unfieldable = [t for t in teams if not au.twelve_feasible(t.squad, 0)]
    if unfieldable:
        return RoomAuctionReplay(auction, team_of, "failed", failed_team=unfieldable[0].index)

    # [A174] The trade window, between the people only, if the room has one.
    window = RoomAuctionReplay(auction, team_of, "trade", trades_per_team=trades_per_team,
                               flags=flags)
    if trades and len(human_idx) >= 2:
        pos = _trade_window(window, moves, pos, human_idx, team_of, sync=sync)
        if pos is None:
            return window

    # Every human picks a twelve, in any order.
    result = RoomAuctionReplay(auction, team_of, "twelve", offers=window.offers,
                               trades=window.trades, trade_ready=window.trade_ready,
                               trades_per_team=trades_per_team, flags=flags)
    while True:
        # [A374] only while someone's twelve is awaited: the room is waiting there
        for op, _h, ctl in (sync(pos) if len(result.twelves) < len(team_of) else ()):
            if op == "cpu":
                result.twelves.pop(ctl["seat"], None)
            elif op == "hand" and ctl["seat"] in result.twelves:
                result.twelves[ctl["to"]] = result.twelves.pop(ctl["seat"])
        if pos >= len(moves):
            break
        mv = moves[pos]
        pos += 1
        if mv.get("k") != "twelve" or mv.get("seat") not in team_of:
            raise AuctionRoomError(f"move {pos - 1}: expected a twelve")
        squad = teams[team_of[mv["seat"]]].squad
        result.twelves[mv["seat"]] = _twelve_from(squad, mv["order"], mv["impact"])
    if len(result.twelves) == len(team_of):
        result.phase = "complete"
    return result


def _trade_window(state: RoomAuctionReplay, moves: list[dict], pos: int,
                  humans: set[int], team_of: dict[str, int], pre=None,
                  sync=None) -> int | None:
    """Replay the trade window into `state`. Returns where the twelves' moves begin, or
    None while the window is still open.

    [A350] `pre` (a `_PreBook`) is the same window before a mini auction: a cash offer is
    allowed, the rules are `game.premoves`', and an accepted trade rebuilds every squad
    from the adjusted preset. Offers, answers, withdrawals and voiding stay here, once."""
    teams = state.auction.teams
    while not _window_over(state, humans):
        # [A374] a person removed takes their open offers, and anyone's to them, with them
        for op, h, _mv in (sync(pos) if sync is not None else ()):
            if op == "cpu":
                state.trade_ready.discard(h)
                for o in state.offers:
                    if o.state == "open" and h in (o.a, o.b):
                        o.state = "void"
        if _window_over(state, humans):
            break
        if pos >= len(moves):
            return None
        mv = moves[pos]
        kind = mv.get("k")
        if kind not in ("offer", "answer", "withdraw", "ready", "trade_end", "trade_close"):
            raise AuctionRoomError(f"move {pos}: expected a trade-window move")
        pos += 1
        if kind in ("trade_end", "trade_close"):
            break
        h = team_of.get(mv.get("seat"))
        if h is None:
            raise AuctionRoomError(f"move {pos - 1}: not a seat in this room")
        if kind == "ready":
            if mv.get("on", True):
                state.trade_ready.add(h)
            else:
                state.trade_ready.discard(h)
            continue
        if kind == "offer":
            b = team_of.get(mv.get("to"))
            if b is None:
                raise AuctionRoomError("trades are between the people in the room")
            teams = state.auction.teams
            give = _person(teams[h].squad, mv["give"])
            if pre is not None and not mv.get("get"):
                get = None                                     # [A350] a cash offer
            else:
                get = _person(teams[b].squad, mv["get"])
            errors = (pre.errors(state, h, b, give, get) if pre is not None
                      else state.offer_errors(h, b, give, get))
            if errors:
                raise AuctionRoomError("; ".join(errors))
            state.offers.append(Offer(len(state.offers), h, b, give, get))
            continue
        n = mv.get("offer")
        if not isinstance(n, int) or not 0 <= n < len(state.offers):
            raise AuctionRoomError("no such offer")
        offer = state.offers[n]
        if offer.state != "open":
            raise AuctionRoomError("that offer is no longer on the table")
        if kind == "withdraw":
            if offer.a != h:
                raise AuctionRoomError("only the side that made an offer can withdraw it")
            offer.state = "withdrawn"
            continue
        if offer.b != h:                               # an answer
            raise AuctionRoomError("that offer was not made to you")
        if not mv.get("yes"):
            offer.state = "declined"
            continue
        if pre is not None:
            a_paid, b_paid = pre.accept(state, offer)
        else:
            a_paid, b_paid = au.apply_trade(teams[offer.a], teams[offer.b], offer.give, offer.get)
        offer.state = "accepted"
        state.trades.append(Trade(len(state.trades), offer.n, offer.a, offer.b,
                                  offer.give, offer.get, a_paid, b_paid))
        # Every other open offer either side was party to was made against squads that no
        # longer exist.
        for o in state.offers:
            if o.state == "open" and {o.a, o.b} & {offer.a, offer.b}:
                o.state = "void"
    # [A363] A window that closed because everyone was done carries a recorded close, so a
    # person who joins later (before the bidding) cannot reopen it.
    if pos < len(moves) and moves[pos].get("k") == "trade_close":
        pos += 1
    return pos


class _PreBook:
    """[A350] The trade window's rules before a mini auction, for `_trade_window`: an offer
    is checked by `game.premoves`, and an accepted one adjusts the preset and rebuilds every
    squad from it, so the next offer is judged against the squads as they now are."""

    def __init__(self, seed: int, humans: dict[str, str]):
        self.seed = seed
        self.humans = frozenset(humans.values())

    def board(self, preset) -> list[au.Team]:
        return au.make_mini_teams(preset, self.seed, humans=self.humans)

    def errors(self, state: RoomAuctionReplay, a: int, b: int, give: Card, get: Card | None):
        return state.pre_offer_errors(a, b, give, get)

    def accept(self, state: RoomAuctionReplay, offer: "Offer") -> tuple[int, int]:
        from game import premoves as pm
        teams = state.auction.teams
        t = pm.Trade(teams[offer.a].short, teams[offer.b].short, offer.give.person_id,
                     offer.get.person_id if offer.get is not None else None)
        try:
            state.preset = pm.apply_trade(state.preset, t, state.all_arrived())
        except pm.PreMoveError as exc:
            raise AuctionRoomError("; ".join(exc.errors)) from exc
        state.auction = au.Auction(self.seed, [], self.board(state.preset))
        pay = state.preset.salary
        return pay[offer.give.person_id], pay[offer.get.person_id] if offer.get is not None else 0


def _pre_end(moves: list[dict], pos: int) -> int:
    """[A363] Where the pre-auction section ends: at the host's BID_START, or the log's end."""
    for i in range(pos, len(moves)):
        if moves[i].get("k") == BID_START:
            return i
    return len(moves)


def _retained_cards(pool: list[Card], team: au.Team, picks: list[int],
                    max_retentions: int | None) -> list[Card]:
    if any(not 0 <= i < len(pool) for i in picks):
        raise AuctionRoomError("no such player to retain")
    chosen = [pool[i] for i in picks]
    errors = au.retention_errors(team, chosen, max_retentions) + legend_errors(team, chosen)
    if errors:
        raise AuctionRoomError("; ".join(errors))
    return chosen


def _pre_moves(seed: int, preset, humans: dict[str, str], moves: list[dict],
               trades_per_team: int, start: int = 0, pre: bool = False):
    """[A350] Before a Pro mini room's auction: a trade window between the people (when
    there are two or more), then every person's retention, SEALED -- each only touches his
    own squad and purse, so nobody's choice can depend on anybody else's.

    Returns (the paused state, None once both steps are done; the preset they leave; where
    the auction's own moves begin; the trades completed; each person's retention; the
    preset as the trades left it, before any retention).

    [A363] `pre`: the retentions are a set, each seat's latest one counting, up to the host's
    BID_START -- so a seat may change its retention until the bidding starts, and a seat that
    has left has none."""
    from game import premoves as pm
    book = _PreBook(seed, humans)
    teams = book.board(preset)
    by_short = {t.short: t.index for t in teams}
    team_of = {pid: by_short[short] for pid, short in humans.items()}
    human_idx = set(team_of.values())
    state = RoomAuctionReplay(au.Auction(seed, [], teams), team_of, "pretrade",
                              trades_per_team=trades_per_team, preset=preset)
    pos = start
    if len(human_idx) >= 2:
        pos = _trade_window(state, moves, pos, human_idx, team_of, pre=book)
        if pos is None:
            return state, state.preset, 0, state.trades, {}, state.preset
    ret = RoomAuctionReplay(state.auction, team_of, "preretain", offers=state.offers,
                            trades=state.trades, trade_ready=state.trade_ready,
                            trades_per_team=trades_per_team, preset=state.preset)
    if pre:
        end = _pre_end(moves, pos)
        latest: dict[int, dict] = {}
        for mv in moves[pos:end]:
            if mv.get("k") != "pre_retain":
                raise AuctionRoomError("expected a retention before the bidding")
            h = team_of.get(mv.get("seat"))
            if h is not None:
                latest[h] = mv
        for h, mv in latest.items():
            r = pm.Retention(ret.auction.teams[h].short, tuple(mv.get("release") or ()),
                             tuple(mv.get("resign") or ()))
            errors = pm.retention_errors(ret.preset, r)
            if errors:
                raise AuctionRoomError("; ".join(errors))
            ret.pre_retained[h] = r
        if len(ret.pre_retained) < len(human_idx):
            return ret, ret.preset, pos, ret.trades, dict(ret.pre_retained), ret.preset
        pos = end
    while len(ret.pre_retained) < len(human_idx):
        if pos >= len(moves):
            return ret, ret.preset, pos, ret.trades, dict(ret.pre_retained), ret.preset
        mv = moves[pos]
        pos += 1
        h = team_of.get(mv.get("seat"))
        if mv.get("k") != "pre_retain" or h is None or h in ret.pre_retained:
            raise AuctionRoomError(f"move {pos - 1}: expected a retention")
        r = pm.Retention(ret.auction.teams[h].short, tuple(mv.get("release") or ()),
                         tuple(mv.get("resign") or ()))
        errors = pm.retention_errors(ret.preset, r)
        if errors:
            raise AuctionRoomError("; ".join(errors))
        ret.pre_retained[h] = r
    adjusted = ret.preset
    for h in sorted(ret.pre_retained):
        adjusted = pm.apply_retention(adjusted, ret.pre_retained[h])
    return None, adjusted, pos, ret.trades, dict(ret.pre_retained), ret.preset


def _upto(lots: list[au.Lot], set_code: str) -> list[au.Lot] | None:
    """[A370] The main round with a cutoff: every lot up to and including the last of
    `set_code`, in calling order. None if no such set (the cutoff then does nothing)."""
    last = max((i for i, x in enumerate(lots) if x.set_code == set_code), default=None)
    return None if last is None else lots[:last + 1]


def set_codes(lots: list[au.Lot]) -> list[str]:
    """The sets in calling order."""
    out: list[str] = []
    for x in lots:
        if not out or out[-1] != x.set_code:
            out.append(x.set_code)
    return out


def cpu_nominations(auction: au.Auction, team: au.Team, eligible: list[au.Lot], seed: int,
                    window: int) -> list[str]:
    """[A370] Who a computer franchise names: the players it would bid on at all (a ceiling
    at or above the base, and a place it could take him into), the most wanted first -- up
    to NOMINATE_MAX, and no more than its open places, so a team that needs two names two.
    Decided from the auction as it stands when the window opens, so it never depends on
    what the people in the room have named."""
    if team.human or team.open_places <= 0:
        return []
    scored = []
    for lot in eligible:
        if not team.may_buy(lot.card) or team.max_bid() < lot.base:
            continue
        ceiling = (au.mini_ceiling(team, lot, seed, window, auction.market)
                   if auction.market is not None
                   else au.cpu_ceiling(team, lot, seed, window, auction.mega))
        if ceiling >= lot.base:
            scored.append((-ceiling, lot.index, lot.card.person_id))
    scored.sort()
    return [pid for _, _, pid in scored[:min(NOMINATE_MAX, team.open_places)]]


def _earlier(mv: dict, lot_index: int, round_no: int) -> bool:
    """A bidding move for a lot this replay has already passed: a corrupt log, not an
    old one. Moves with no lot (Right to Match, fill, twelve) are never earlier."""
    if "lot" not in mv:
        return False
    return (mv.get("r", 0), mv["lot"]) < (round_no, lot_index)


def _commit(auction: au.Auction, lot: au.Lot, round_name: str, bids: list[au.Bid]) -> None:
    if not bids:
        auction.sales.append(au.Sale(lot, round_name, None, 0, bids))
        return
    team = auction.teams[bids[-1].team]
    team.squad.append(lot.card)
    team.paid.append(bids[-1].price)
    team.purse -= bids[-1].price
    auction.sales.append(au.Sale(lot, round_name, team.index, bids[-1].price, list(bids)))


def _twelve_from(squad: list[Card], order: list[int], impact: int):
    idx = list(order) + [impact]
    if len(idx) != 12 or len(set(idx)) != 12 or any(not 0 <= i < len(squad) for i in idx):
        raise AuctionRoomError("the twelve must be twelve different players from your squad")
    xi, imp = [squad[i] for i in order], squad[impact]
    errors = order_errors(xi, imp, squad)
    if errors:
        raise AuctionRoomError("; ".join(errors))
    return xi, imp


def suggestion(auction: au.Auction, team_index: int) -> tuple[list[int], int] | None:
    team = auction.teams[team_index]
    chosen = au.best_twelve(team.squad)
    arranged = au.arrange(chosen) if chosen else None
    if arranged is None:
        return None
    pos = {id(c): i for i, c in enumerate(team.squad)}
    return [pos[id(c)] for c in arranged[0]], pos[id(arranged[1])]


def suggestion_for(r: RoomAuctionReplay, team_index: int) -> tuple[list[int], int] | None:
    """`suggestion` for one replay, worked out once [A231]. In the twelve phase every
    seat's poll asks for its suggestion each second, and a best twelve costs ~30 ms."""
    key = ("suggestion", team_index)
    if key not in r.memo:
        r.memo[key] = suggestion(r.auction, team_index)
    return r.memo[key]


def best_twelve_for(r: RoomAuctionReplay, team: au.Team):
    """A computer team's best twelve for one replay, worked out once [A231]. A finished
    auction's every poll needed all of them, ~80 ms of CPU each time even when warm,
    which at one poll a second per seat was what made the end of an auction slow."""
    key = ("twelve", team.index)
    if key not in r.memo:
        r.memo[key] = r.auction.twelve(team)
    return r.memo[key]


# --- moves ---------------------------------------------------------------------------------


def _stage_seconds(r: RoomAuctionReplay, room) -> int:
    """How long this stage's clock runs: the standard clocks, or the room's house rules
    [A331] for a lot, a fill-round pick and choosing a twelve."""
    from web import house_rules as hr
    if r.phase.startswith("rtm"):
        return RTM_SECONDS
    return {"bid": lot_seconds(room), "fill": fill_seconds(room),
            "twelve": hr.value(room, "twelve_seconds"),
            "retain": RETAIN_SECONDS, "trade": TRADE_SECONDS,
            # [A350] the same clocks before a mini auction
            "pretrade": TRADE_SECONDS, "preretain": RETAIN_SECONDS,
            # [A370] the host's own time limit for a window of names
            "accel_gate": ACCEL_GATE_SECONDS, "nominate": r.nom_seconds}.get(r.phase, 0)


def record(room, deck: Deck, move: dict, now: float | None = None) -> RoomAuctionReplay:
    """Append one move, then move the clock: a new stage starts a fresh clock, and a bid on
    the same lot tops the clock up to BID_WINDOW seconds if it had less -- never adds to it.
    [A158] Adding five a bid made a rapid war run the clock out to minutes; a floor gives
    every bid the same time to be answered however fast the bids before it came.
    `room.turn_started_at` holds the current DEADLINE in an auction room (epoch seconds),
    not a start time."""
    now = time.time() if now is None else now
    before = replay(room, deck)
    room.moves = room.moves + [move]
    after = replay(room, deck)                 # raises if invalid; `submit` restores the log
    if after.phase == "failed":
        _fail(room, after)
    elif after.phase == "complete":
        room.status = "complete"
    elif after.stage() != before.stage():
        room.turn_started_at = now + _stage_seconds(after, room)
        if (pre_flow(room) and before.phase == "pretrade" and after.phase != "pretrade"
                and move["k"] not in ("trade_end", "trade_close")):
            room.moves = room.moves + [{"k": "trade_close"}]      # [A363] see _trade_window
    elif move["k"] in ("bid", "limit"):
        room.turn_started_at = max(room.turn_started_at, now + bid_window(room))
    return after


def _fail(room, r: RoomAuctionReplay) -> None:
    """[A150] End the room: a team that cannot field a legal twelve cannot play a season,
    and every step after this one needs its twelve. Reported to every seat, never a crash."""
    team = r.auction.teams[r.failed_team]
    room.status = "failed"
    room.failure_reason = (f"{team.franchise} could not field a legal twelve from its squad, "
                           f"so the season cannot be played")


def _seat(r: RoomAuctionReplay, player_id: str) -> au.Team:
    if player_id not in r.team_of:
        raise AuctionRoomError("you are not bidding in this room")
    return r.auction.teams[r.team_of[player_id]]


def _check_lot(r: RoomAuctionReplay, lot: int | None, round_name: str | None) -> None:
    """[A146] A bid, limit or pass is ABOUT one lot. Without saying which, a click that
    arrives after its lot closed -- by the clock, or because the last other person passed
    -- landed on the NEXT one: a pass on a player never seen, a limit on the wrong man, and
    even a bid, whenever the next lot happened to open at the same price. The page sends
    the lot it was showing; an old client that sends nothing is checked as before."""
    if r.phase != "bid":
        raise AuctionRoomError("that lot has closed")
    if lot is not None and (lot != r.lot.index
                            or (round_name is not None and round_name != round_label(r.round_no))):
        raise AuctionRoomError("that lot has closed")


def _not_finished(r: RoomAuctionReplay, team: au.Team) -> None:
    """[A377] A person who finished their auction is out of the bidding until they come
    back to it, which is its own move: a bid must not quietly undo a finish."""
    if r.finished(team.index):
        raise AuctionRoomError("you have finished your auction -- press Back to bidding first")


def bid(room, deck: Deck, player_id: str, price: int, lot: int | None = None,
        round_name: str | None = None) -> RoomAuctionReplay:
    r = replay(room, deck)
    team = _seat(r, player_id)
    _not_finished(r, team)
    _check_lot(r, lot, round_name)
    if price != r.next_price:
        # Your own bid already in (a retry after a lost response) is not an error.
        if r.bids and r.bids[-1].team == team.index and r.bids[-1].price == price:
            return r
        raise AuctionRoomError("outbid -- the price has moved")
    if not r.can_bid(team):
        raise AuctionRoomError("you cannot bid on this lot")
    return record(room, deck, {"k": "bid", "seat": player_id, "lot": r.lot.index,
                               "r": r.round_no, "p": price})


def limit(room, deck: Deck, player_id: str, maximum: int, lot: int | None = None,
          round_name: str | None = None) -> RoomAuctionReplay:
    r = replay(room, deck)
    team = _seat(r, player_id)
    _not_finished(r, team)
    _check_lot(r, lot, round_name)
    if r.proxies.get(team.index) == min(maximum, team.max_bid()):
        return r                              # already set: a retried request, not a move
    if not r.can_bid(team) or maximum < r.next_price:
        raise AuctionRoomError("that limit is below the next bid")
    if team.index in r.proxies and maximum < r.proxies[team.index]:
        raise AuctionRoomError("a limit once set cannot be lowered")
    return record(room, deck, {"k": "limit", "seat": player_id, "lot": r.lot.index,
                               "r": r.round_no, "max": maximum})


def pass_lot(room, deck: Deck, player_id: str, scope: str, lot: int | None = None,
             round_name: str | None = None) -> RoomAuctionReplay:
    r = replay(room, deck)
    if scope != "lot" and player_id != room.host_id:
        # [A171] Skipping a set or skipping to the end moves the whole room on, so it is
        # the host's call alone, like advancing a round. [A249] So is skipping one player.
        raise AuctionRoomError("only the host can skip ahead")
    # [A345] a skip needs no team: the host may be running the room without playing
    team = _seat(r, player_id) if scope == "lot" else None
    _check_lot(r, lot, round_name)
    if scope == "lot" and team.index in r.passed:
        return r                              # already passed: a retried request
    kind = {"lot": "pass", "set": "skip_set", "all": "skip_all", "player": "skip_lot"}[scope]
    return record(room, deck, {"k": kind, "seat": player_id, "lot": r.lot.index,
                               "r": r.round_no})


def finish(room, deck: Deck, player_id: str, on: bool = True,
           now: float | None = None) -> RoomAuctionReplay:
    """[A377] A person finishes their own auction (or, before the fill round, comes back to
    it). Any person playing, never the host's call for them: it decides nothing for anyone
    else. Allowed from the first lot until the fill round is over; coming back only while
    lots are still being sold. A repeat records nothing, so a resent request is harmless."""
    r = replay(room, deck)
    team = _seat(r, player_id)
    if on == r.finished(team.index):
        return r
    phases = FINISH_PHASES if on else UNFINISH_PHASES
    if r.phase not in phases:
        raise AuctionRoomError("you can finish once the bidding has started and before the twelves"
                               if on else "the bidding is over")
    if r.phase.startswith("rtm") and r.rtm_team == team.index:
        raise AuctionRoomError("answer the Right to Match question first")
    now = time.time() if now is None else now
    room.moves = room.moves + [{"k": FINISH, "seat": player_id, "on": bool(on),
                                "at": round(now, 3)}]
    after = replay(room, deck)               # raises if invalid; `submit` restores the log
    if after.phase == "failed":
        _fail(room, after)
    elif after.phase == "complete":
        room.status = "complete"
    elif after.stage() != r.stage():
        room.turn_started_at = now + _stage_seconds(after, room)
    return after


def pause_state(room) -> dict | None:
    """[A249] The pause the room is in, or None: the latest control move, if a pause."""
    for mv in reversed(room.moves):
        if mv.get("k") in CONTROL_KINDS:
            return mv if mv["k"] == "pause" else None
    return None


def _resume(room, at: float) -> None:
    left = pause_state(room)["left"]
    room.moves = room.moves + [{"k": "resume", "at": at}]
    room.turn_started_at = at + max(left, bid_window(room))     # [A249] RESUME_FLOOR, per room


def set_paused(room, deck: Deck, player_id: str, on: bool, now: float | None = None):
    """[A249] The host pauses or resumes the room. While paused `turn_started_at` holds the
    moment it resumes by itself, so a poll finds nothing overdue until then and takes no
    lock (A92); the time that was left is kept on the pause move. A repeat is a no-op, so
    a resent request cannot pause a room its first copy already resumed."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can pause the auction")
    if in_pre_auction(room):
        raise AuctionRoomError("nothing is timed before the bidding")       # [A363]
    now = time.time() if now is None else now
    r = replay(room, deck)
    if on == (pause_state(room) is not None):
        return r
    if on:
        left = max(0.0, room.turn_started_at - now)
        room.moves = room.moves + [{"k": "pause", "seat": player_id, "left": round(left, 3),
                                    "at": now}]
        room.turn_started_at = now + PAUSE_MAX_S
    else:
        _resume(room, now)
    return r


def set_speed(room, deck: Deck, player_id: str, value: str, now: float | None = None):
    """[A369] The host changes the room's speed. Every auction room's host, Pro or not:
    like pause and skip it changes nothing a player is worth. Only the NEXT clock reads it
    (`lot_seconds`, `bid_window`), so the lot on the block keeps the deadline it has and
    nobody's bid is hammered early. A repeat is a no-op, so a resent request records
    nothing."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can change the speed")
    if value not in SPEEDS:
        raise AuctionRoomError(f"speed must be one of {', '.join(SPEEDS)}")
    if in_pre_auction(room):
        raise AuctionRoomError("nothing is timed before the bidding")       # [A363]
    r = replay(room, deck)
    if value == speed(room):
        return r
    now = time.time() if now is None else now
    room.moves = room.moves + [{"k": SPEED_KIND, "seat": player_id, "v": value,
                                "at": round(now, 3)}]
    return r


# --- [A370] the accelerated auction by nomination -------------------------------------------


def accel_errors(room, deck: Deck, set_code: str | None) -> list[str]:
    """Why the host may not set this cutoff now, or [] if they may. Only while every lot
    played so far sits at or before the new cutoff, which is what lets `accel_after` read
    the latest cutoff for the whole log."""
    if room.game not in ACCEL_GAMES:
        return ["the accelerated auction by nomination is the 2027 mini auction's"]
    if set_code is not None and set_code not in set_codes(_catalogue(room, deck)):
        return [f"no set {set_code}"]
    if room.status == "lobby" or in_pre_auction(room):
        return []
    r = replay(room, deck)
    if not (r.phase == "bid" and r.round_no == 0):
        return ["the accelerated auction has already been decided"]
    if set_code is not None:
        order = set_codes(r.auction.lots)
        if order.index(set_code) < order.index(r.lot.set_code):
            return ["that set has already been called"]
    return []


def _catalogue(room, deck: Deck) -> list[au.Lot]:
    """The mini auction's official calling order, without replaying anything."""
    p = mini_preset()
    return au.mini_catalogue(p.lots, room.seed, p.sets)


def set_accel(room, deck: Deck, player_id: str, set_code: str | None) -> RoomAuctionReplay | None:
    """The host sets (or clears) the cutoff: in the lobby, and while the auction is still
    short of it. A repeat records nothing."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can set the accelerated auction")
    errors = accel_errors(room, deck, set_code)
    if errors:
        raise AuctionRoomError("; ".join(errors))
    if set_code == accel_after(room) and any(m.get("k") == ACCEL_AT for m in room.moves):
        return None
    room.moves = room.moves + [{"k": ACCEL_AT, "seat": player_id, "set": set_code}]
    return None


def accel_open(room, deck: Deck, player_id: str, window: int, secs: int) -> RoomAuctionReplay:
    """The host opens window `window` of names with a time limit. Sent again after it
    opened, it is not a second window."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can ask for names")
    if secs not in NOMINATE_SECONDS:
        raise AuctionRoomError("choose one of the time limits offered")
    r = replay(room, deck)
    if r.accel_window >= window and r.phase != "accel_gate":
        return r                                  # already open: a resent request
    if r.phase != "accel_gate" or window != r.accel_window + 1:
        raise AuctionRoomError("the room is not waiting for names")
    return record(room, deck, {"k": ACCEL_OPEN, "seat": player_id, "w": window, "secs": secs})


def accel_finish(room, deck: Deck, player_id: str) -> RoomAuctionReplay:
    """The host ends the auction: no more names, on to the fill round."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can finish the auction")
    r = replay(room, deck)
    if r.phase != "accel_gate":
        raise AuctionRoomError("the room is not waiting for the host's call")
    return record(room, deck, {"k": ACCEL_FINISH, "seat": player_id})


def nominate(room, deck: Deck, player_id: str, window: int, names: list[str],
             done: bool) -> RoomAuctionReplay:
    """A person's list for window `window`: the whole list each time, so the latest counts
    and a list saved as you go is the list that counts when time runs out."""
    r = replay(room, deck)
    team = _seat(r, player_id)
    _not_finished(r, team)                                              # [A377]
    if r.phase != "nominate" or r.accel_window != window:
        raise AuctionRoomError("the nominations have closed")
    names = list(dict.fromkeys(names))
    if len(names) > NOMINATE_MAX:
        raise AuctionRoomError(f"at most {NOMINATE_MAX} names")
    ids = {x.card.person_id for x in r.nominable}
    if any(n not in ids for n in names):
        raise AuctionRoomError("that player cannot be named")
    if r.nominations.get(team.index) == names and (team.index in r.nom_done) == bool(done):
        return r                                  # nothing changed: a resent request
    return record(room, deck, {"k": NOMINATE, "seat": player_id, "w": window,
                               "names": names, "done": bool(done)})


def fill(room, deck: Deck, player_id: str, index: int) -> RoomAuctionReplay:
    r = replay(room, deck)
    team = _seat(r, player_id)
    if r.phase != "fill" or r.fill_team != team.index:
        raise AuctionRoomError("it is not your fill-round choice")
    return record(room, deck, {"k": "fill", "seat": player_id, "i": index})


def twelve(room, deck: Deck, player_id: str, order: list[int], impact: int) -> RoomAuctionReplay:
    r = replay(room, deck)
    _seat(r, player_id)
    if r.phase != "twelve":
        raise AuctionRoomError("the auction is not over")
    if player_id in r.twelves:
        raise AuctionRoomError("your twelve is already in")
    return record(room, deck, {"k": "twelve", "seat": player_id, "order": list(order),
                               "impact": impact})


def retain(room, deck: Deck, player_id: str, picks: list[int]) -> RoomAuctionReplay:
    r = replay(room, deck)
    team = _seat(r, player_id)
    editable = in_pre_auction(room) and r.phase in ("retain", "gate") and r.pools
    if r.phase != "retain" and not editable:
        raise AuctionRoomError("retentions are chosen before the auction opens")
    if team.index in r.retained and not editable:
        raise AuctionRoomError("your retentions are already in")
    pool = r.pools[team.index]
    if any(not 0 <= i < len(pool) for i in picks) or len(set(picks)) != len(picks):
        raise AuctionRoomError("no such player to retain")
    chosen = [pool[i] for i in picks]
    # No clash check here any more [A141]: retentions are sealed, and a legend two people
    # both claim is settled by his better season once everyone is in.
    errors = au.retention_errors(team, chosen, r.max_retentions)   # None: the standard
    if errors:
        raise AuctionRoomError("; ".join(errors))
    if editable and team.index in r.retained and \
            [c.person_id for c in r.retained[team.index]] == [c.person_id for c in chosen]:
        return r                              # a retried request, or nothing changed
    return record(room, deck, {"k": "retain", "seat": player_id, "fr": team.short,
                               "picks": list(picks)})


def rtm(room, deck: Deck, player_id: str, yes: bool, price: int | None = None,
        lot: int | None = None, round_name: str | None = None, kind: str | None = None
        ) -> RoomAuctionReplay:
    """Answer whichever Right to Match question is being asked of this seat.

    [A241] The page names the question it is answering -- the lot, the round and which of
    the three questions -- so an answer can be sent twice safely. Without that, a repeat
    of "yes, play the card" that arrived after the first had landed would answer the SAME
    seat's next question on that lot ("match the raise?") or its next lot's card, neither
    of which was ever shown. Room C7IC7U lost every RTM a player tried because the answer
    could not be resent on a fresh connection while the page's own one was frozen (A231),
    and the 15-second clock then answered "no". An old client that names nothing is
    checked as before."""
    r = replay(room, deck)
    team = _seat(r, player_id)
    if not r.phase.startswith("rtm") or r.rtm_team != team.index:
        raise AuctionRoomError("that Right to Match question has already been answered")
    if lot is not None and (lot != r.lot.index
                            or (round_name is not None and round_name != round_label(r.round_no))
                            or (kind is not None and kind != r.phase)):
        raise AuctionRoomError("that Right to Match question has already been answered")
    if r.phase == "rtm_use":
        move = {"k": "rtm_use", "seat": player_id, "use": bool(yes)}
    elif r.phase == "rtm_match":
        move = {"k": "rtm_match", "seat": player_id, "yes": bool(yes)}
    else:
        raised = r.rtm_price if (not yes or price is None) else price
        if raised < r.rtm_price:
            raise AuctionRoomError("a raise cannot be lower than the hammer price")
        move = {"k": "rtm_raise", "seat": player_id, "price": raised}
    return record(room, deck, move)


def _trade_seat(room, deck: Deck, player_id: str) -> tuple[RoomAuctionReplay, int]:
    r = replay(room, deck)
    team = _seat(r, player_id)
    if r.phase not in ("trade", "pretrade"):
        raise AuctionRoomError("the trade window is closed")
    return r, team.index


def offer(room, deck: Deck, player_id: str, to: str, give: str,
          get: str | None) -> RoomAuctionReplay:
    """[A174] Offer `give` (one of yours, by person id) for `get` (one of theirs). [A350]
    Before a mini auction `get` may be None: `to` buys him for his salary."""
    r, h = _trade_seat(room, deck, player_id)
    from web.rooms import resolve_member
    to = resolve_member(room, to) or to                        # [A364] a handle
    get = get or None
    if get is None and r.phase != "pretrade":
        raise AuctionRoomError("ask for one of their players in return")
    b = r.team_of.get(to)
    if b is None:
        raise AuctionRoomError("trades are between the people in the room, "
                               "not the computer franchises")
    for o in r.offers:
        if (o.state == "open" and o.a == h and o.b == b and o.give.person_id == give
                and (o.get.person_id if o.get is not None else None) == get):
            return r                          # already on the table: a retried request
    if sum(o.state == "open" and o.a == h for o in r.offers) >= MAX_OPEN_OFFERS:
        raise AuctionRoomError(f"you have {MAX_OPEN_OFFERS} offers open already; "
                               f"withdraw one first")
    teams = r.auction.teams
    give_c = _person(teams[h].squad, give)
    get_c = _person(teams[b].squad, get) if get is not None else None
    errors = (r.pre_offer_errors(h, b, give_c, get_c) if r.phase == "pretrade"
              else r.offer_errors(h, b, give_c, get_c))
    if errors:
        raise AuctionRoomError("; ".join(errors))
    return record(room, deck, {"k": "offer", "seat": player_id, "to": to, "give": give,
                               "get": get})


def answer(room, deck: Deck, player_id: str, n: int, yes: bool) -> RoomAuctionReplay:
    r, h = _trade_seat(room, deck, player_id)
    if not 0 <= n < len(r.offers):
        raise AuctionRoomError("no such offer")
    o = r.offers[n]
    if o.b != h:
        raise AuctionRoomError("that offer was not made to you")
    if o.state == ("accepted" if yes else "declined"):
        return r                              # a retried request
    if o.state != "open":
        raise AuctionRoomError("that offer is no longer on the table")
    return record(room, deck, {"k": "answer", "seat": player_id, "offer": n, "yes": bool(yes)})


def withdraw(room, deck: Deck, player_id: str, n: int) -> RoomAuctionReplay:
    r, h = _trade_seat(room, deck, player_id)
    if not 0 <= n < len(r.offers) or r.offers[n].a != h:
        raise AuctionRoomError("that is not your offer")
    if r.offers[n].state == "withdrawn":
        return r
    if r.offers[n].state != "open":
        raise AuctionRoomError("that offer is no longer on the table")
    return record(room, deck, {"k": "withdraw", "seat": player_id, "offer": n})


def trade_ready(room, deck: Deck, player_id: str, on: bool) -> RoomAuctionReplay:
    r, h = _trade_seat(room, deck, player_id)
    if (h in r.trade_ready) == bool(on):
        return r
    return record(room, deck, {"k": "ready", "seat": player_id, "on": bool(on)})


def end_trades(room, deck: Deck, player_id: str) -> RoomAuctionReplay:
    """The host closes the window for everyone, like a skip [A171]."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can close the trade window")
    r = replay(room, deck)
    if r.phase not in ("trade", "pretrade"):
        raise AuctionRoomError("the trade window is closed")
    return record(room, deck, {"k": "trade_end", "seat": player_id})


def pre_retain(room, deck: Deck, player_id: str, release: list[str],
               resign: list[str]) -> RoomAuctionReplay:
    """[A350] A person's retention before a mini auction: who of his squad goes into the
    auction, and who of his franchise's released players he re-signs. Sealed: it touches
    only his own squad and purse. Made once; a repeat of the same choice is a retry."""
    from game import premoves as pm
    r = replay(room, deck)
    team = _seat(r, player_id)
    editable = in_pre_auction(room) and r.phase in ("preretain", "gate") and r.preset is not None
    if r.phase != "preretain" and not editable:
        raise AuctionRoomError("retentions are not open")
    choice = pm.Retention(team.short, tuple(release or ()), tuple(resign or ()))
    if team.index in r.pre_retained:
        if r.pre_retained[team.index] == choice:
            return r                          # a retried request
        if not editable:
            raise AuctionRoomError("you have made your retentions")
    errors = pm.retention_errors(r.preset, choice)
    if errors:
        raise AuctionRoomError("; ".join(errors))
    return record(room, deck, {"k": "pre_retain", "seat": player_id,
                               "release": list(choice.release), "resign": list(choice.resign)})


def trade_check(r: RoomAuctionReplay, player_id: str, to: str, give: str, get: str) -> dict:
    """[A174] What an offer would do, before it is made: the reasons it would be refused,
    and the change to both sides' best twelve, per player. Read-only."""
    if r.phase not in ("trade", "pretrade"):
        return {"errors": ["the trade window is closed"]}
    h, b = r.team_of.get(player_id), r.team_of.get(to)
    if h is None or b is None:
        return {"errors": ["trades are between the people in the room"]}
    teams = r.auction.teams
    get = get or None
    try:
        g = _person(teams[h].squad, give)
        t = _person(teams[b].squad, get) if get is not None else None
    except AuctionRoomError as exc:
        return {"errors": [str(exc)]}
    if r.phase == "pretrade":
        # [A350] what the deal does to both purses -- never a rating, which a mini auction
        # does not show (A298)
        errors = r.pre_offer_errors(h, b, g, t)
        if errors:
            return {"errors": errors}
        pay = r.preset.salary
        moved = pay[g.person_id] - (pay[t.person_id] if t is not None else 0)
        return {"errors": [], "purse_you": r.preset.purse[teams[h].short] + moved,
                "purse_them": r.preset.purse[teams[b].short] - moved}
    if t is None:
        return {"errors": ["ask for one of their players in return"]}
    errors = r.offer_errors(h, b, g, t)
    if errors:
        return {"errors": errors}
    return {"errors": [], **swap_deltas(teams[h], teams[b], g, t)}


def swap_deltas(a: au.Team, b: au.Team, give: Card, get: Card) -> dict:
    """Both sides' best-twelve change, in rating points per player, if `a` gives `give`."""
    before_a, before_b = au.twelve_value(a.squad), au.twelve_value(b.squad)
    after_a = au.twelve_value([c for c in a.squad if c is not give] + [get])
    after_b = au.twelve_value([c for c in b.squad if c is not get] + [give])
    return {"you": round(after_a - before_a, 2), "them": round(after_b - before_b, 2)}


def retention_suggestion(r: RoomAuctionReplay, team_index: int) -> list[int]:
    """What a computer team would keep for this franchise: the timeout's answer."""
    team = r.auction.teams[team_index]
    pool = r.pools[team_index]
    chosen = au.cpu_retain(team, pool, set(), r.max_retentions)   # sealed: nobody else's picks are known
    while chosen and legend_errors(team, chosen):  # [A215] leave room for a legend
        chosen.pop()
    return [pool.index(c) for c in chosen]


# --- [A373] seats nobody is at --------------------------------------------------------------
#
# A lot closes early once every person is done with it (A139), so one seat whose owner has
# gone held EVERY lot to its full clock, and a fill round went one team at a time at the
# full 20 seconds for every absent owner: 295TUN's ran 45 minutes with people waiting and
# never reached its matches. A seat not seen for ONLINE_WINDOW_S (A361) is therefore done
# with the lot on the block, and its own fill pick is the best option, straight away.
#
# Only while somebody seated IS here: with nobody at all, the clocks keep the room as it
# was, so a room everyone stepped away from does not race to its end the moment a watcher
# looks in. Presence is not in the move log, so what it decides is RECORDED -- the same
# `close` and `fill` moves the clock records -- and every replay stays a function of the log.

def absent_move(room, r: RoomAuctionReplay) -> dict | None:
    """The move to record because the only seats the room is waiting on are offline."""
    if not any(rooms.is_online(room, pid) for pid in r.team_of):
        return None
    if r.phase == "bid":
        waiting = [pid for pid, i in r.team_of.items() if not r.human_done(i, r.flags)]
        if waiting and not any(rooms.is_online(room, pid) for pid in waiting):
            return {"k": "close", "lot": r.lot.index, "r": r.round_no}
    elif r.phase == "fill":
        pid = r.pid_of.get(r.fill_team)
        if pid is not None and not rooms.is_online(room, pid):
            return {"k": "fill", "seat": pid, "i": 0}
    return None


def stalled_on_absent(room, deck: Deck) -> bool:
    """Whether a poll should take the lock and record an `absent_move`."""
    if room.status != "auctioning" or in_pre_auction(room) or pause_state(room) is not None:
        return False
    return absent_move(room, replay(room, deck)) is not None


def _resolve_absent(room, deck: Deck, now: float) -> bool:
    changed = False
    for _ in range(1000):                 # each step ends a lot or a pick, so this ends
        if room.status != "auctioning" or in_pre_auction(room) or pause_state(room) is not None:
            break
        r = replay(room, deck)
        mv = absent_move(room, r)
        if mv is None:
            break
        after = record(room, deck, mv, now)
        changed = True
        if after.stage() == r.stage():    # the move changed nothing: never loop on it
            break
    return changed


def resolve(room, deck: Deck, now: float | None = None) -> bool:
    """Catch the room up with the clock: close a lot whose time ran out, make an absent
    player's fill choice (the best option), submit an absent player's suggested twelve.
    One step per call that has work to do, looped here until nothing is overdue. Returns
    whether anything changed."""
    now = time.time() if now is None else now
    changed = False
    # [A146] Closed only once the grace is also gone, so a bid made in the lot's last
    # second still lands on it rather than finding the next lot open.
    while room.status == "auctioning" and now > room.turn_started_at + CLOCK_GRACE_S:
        if in_pre_auction(room):
            break                         # [A363] no clock until the host starts the bidding
        paused = pause_state(room)
        if paused is not None:
            # [A249] The pause ran out: resume as of the moment it should have, then carry
            # on, so time the room was paused is never charged to a lot.
            _resume(room, paused["at"] + PAUSE_MAX_S)
            changed = True
            continue
        r = replay(room, deck)
        if r.phase == "failed":
            _fail(room, r)
            changed = True
            break
        if r.phase == "bid":
            record(room, deck, {"k": "close", "lot": r.lot.index, "r": r.round_no}, now)
        elif r.phase == "fill":
            record(room, deck, {"k": "fill", "seat": r.pid_of[r.fill_team], "i": 0}, now)
        elif r.phase in ("retain", "preretain"):
            _default_retentions(room, deck, r, now)
        elif r.phase == "rtm_use":
            record(room, deck, {"k": "rtm_use", "seat": r.pid_of[r.rtm_team], "use": False}, now)
        elif r.phase == "rtm_raise":
            record(room, deck, {"k": "rtm_raise", "seat": r.pid_of[r.rtm_team],
                                "price": r.rtm_price}, now)
        elif r.phase == "rtm_match":
            record(room, deck, {"k": "rtm_match", "seat": r.pid_of[r.rtm_team], "yes": False},
                   now)
        elif r.phase in ("trade", "pretrade"):
            record(room, deck, {"k": "trade_close"}, now)
        elif r.phase == "nominate":                                   # [A370]
            record(room, deck, {"k": NOM_CLOSE, "w": r.accel_window}, now)
        elif r.phase == "accel_gate":
            # [A370] the host stepped away: names the first time, finish after that
            if r.accel_window == 0:
                record(room, deck, {"k": ACCEL_OPEN, "w": 1, "secs": NOMINATE_DEFAULT}, now)
            else:
                record(room, deck, {"k": ACCEL_FINISH}, now)
        elif r.phase == "twelve":
            for pid in r.waiting_on():
                order, impact = suggestion(r.auction, r.team_of[pid])
                record(room, deck, {"k": "twelve", "seat": pid, "order": order,
                                    "impact": impact}, now)
        else:
            break
        changed = True
    # [A373] then anything held up only by seats nobody is at
    if _resolve_absent(room, deck, now):
        changed = True
    return changed


def _default_retentions(room, deck: Deck, r: RoomAuctionReplay, now: float) -> None:
    """Retentions for everyone the room is waiting on: a mega seat keeps what a computer
    team would keep for its franchise (A140), and a mini seat keeps its whole squad and
    re-signs nobody (A350). Used when the clock runs out, and [A363] when the host locks
    retentions or starts the bidding before the pre-auction stage is done."""
    for pid in r.waiting_on():
        if r.phase == "retain":
            rr = replay(room, deck)
            h = rr.team_of[pid]
            record(room, deck, {"k": "retain", "seat": pid, "fr": rr.auction.teams[h].short,
                                "picks": retention_suggestion(rr, h)}, now)
        else:
            record(room, deck, {"k": "pre_retain", "seat": pid, "release": [], "resign": []},
                   now)


def lock_stage(room, deck: Deck, player_id: str, stage: str | None = None) -> RoomAuctionReplay:
    """[A363] The host moves the pre-auction stage on: closes the trade window, or locks
    retentions, giving anyone who has not chosen the default above. `stage` names the stage
    being locked, so a resent lock can never lock the NEXT stage as well."""
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can lock this stage")
    if not in_pre_auction(room):
        raise AuctionRoomError("the bidding has already started")
    r = replay(room, deck)
    if stage is not None and r.phase != stage:
        raise AuctionRoomError("that stage is already locked")
    if r.phase == "pretrade":
        return record(room, deck, {"k": "trade_end", "seat": player_id})
    if r.phase in ("retain", "preretain"):
        _default_retentions(room, deck, r, time.time())
        return replay(room, deck)
    raise AuctionRoomError("there is nothing to lock: start the bidding when you are ready")


def start_bidding(room, deck: Deck, player_id: str, now: float | None = None):
    """[A363] The host opens the first lot. Anything before it still open is closed the
    way the host's lock closes it, so one press always starts the bidding."""
    now = time.time() if now is None else now
    if player_id != room.host_id:
        raise AuctionRoomError("only the host can start the bidding")
    if not in_pre_auction(room):
        raise AuctionRoomError("the bidding has already started")
    for _ in range(len(room.players) * 3 + 5):          # bounded, never a hang
        r = replay(room, deck)
        if r.phase == "pretrade":
            record(room, deck, {"k": "trade_end", "seat": player_id}, now)
        elif r.phase in ("retain", "preretain"):
            _default_retentions(room, deck, r, now)
        elif r.phase == "gate":
            return record(room, deck, {"k": BID_START}, now)
        else:
            break
    raise AuctionRoomError("the room could not be moved to the bidding")


def submit(conn, code: str, deck: Deck, action, player_id: str, *args):
    """One human move, under the room's row lock: catch the room up with the clock first
    (so a bid lands on the lot that is REALLY open, not one whose time already ran out),
    then apply the move and save.

    A move the room refuses raises `rooms.StaleMove` carrying the caught-up room [A146],
    and that catch-up is SAVED first if it changed anything: a late bid is exactly the
    moment the lot's close most needs recording, and the page is handed the room as it
    really is so it can redraw at once rather than on its next poll."""
    from web import rooms
    room = rooms._load_room(conn, code)
    if not is_auction(room):
        raise AuctionRoomError("this is not an auction room")
    before = rooms._mutable_state(room)
    first = replay(room, deck)                     # [A365] what the chat's event lines start from
    pace = speed(room)                             # [A369]
    rooms._here(room, player_id)                   # [A373] whoever acts is here
    resolve(room, deck)
    # `record` appends to the log BEFORE validating it, so a refused move leaves itself on
    # the object; put the caught-up state back before anything is saved.
    caught_up = (room.moves, room.status, room.turn_started_at)
    try:
        if room.status != "auctioning":
            raise AuctionRoomError("the auction is over")
        # [A369] the speed can change while paused: a host may pause, then speed up
        if action not in (set_paused, set_speed) and pause_state(room) is not None:
            raise AuctionRoomError("the auction is paused")      # [A249]
        action(room, deck, player_id, *args)
        _resolve_absent(room, deck, time.time())   # [A373] e.g. the last person here passed
    except AuctionRoomError as exc:
        room.moves, room.status, room.turn_started_at = caught_up
        if rooms._mutable_state(room) != before:
            rooms._save_room(conn, room)
            note_chat(conn, room, deck, first)
        raise StaleAuctionMove(str(exc), room) from exc
    rooms._save_room(conn, room)
    note_chat(conn, room, deck, first)
    if speed(room) != pace:
        note_speed(conn, room)
    return room


# --- who plays, once the bidding has started [A374] -----------------------------------------
#
# Ratified by the user 2026-12-12. The host of an auction room may:
#   * hand a person's seat to someone who has arrived (watching, or waiting for a seat) --
#     free in every auction room, because its first use is giving a player who lost their
#     seat (another browser, a cleared phone) their franchise back (A373 could not);
#   * remove a person, whose franchise a computer team then runs -- a Pro room's;
#   * give a franchise a computer team runs to someone who has arrived -- a Pro room's.
# Before the bidding the existing pre-auction moves do this (A363); after the twelves the
# matches are keyed to the seats, so it stops there.

SEAT_CHANGE_PHASES = ("bid", "accel_gate", "nominate", "fill", "trade", "twelve")
PRO_SEAT_OPS = ("cpu", "seat")


def seat_change_errors(room, r: RoomAuctionReplay, op: str) -> list[str]:
    """Why the host may not change who plays right now, in words; empty if they may."""
    if op not in SEAT_OPS:
        return ["not a seat change"]
    if op in PRO_SEAT_OPS and not room.pro:
        return ["removing and adding players during the auction comes with a Pro room"]
    if room.status != "auctioning" or in_pre_auction(room):
        return ["players change this way once the bidding has started"]
    if r.phase.startswith("rtm"):
        if op != "hand":
            return ["wait for the Right to Match question to be answered"]
    elif r.phase not in SEAT_CHANGE_PHASES:
        return ["players can't be changed at this stage"]
    return []


def seat_ops(room) -> list[str]:
    """[A374] The seat changes this room's host may make while the bidding runs."""
    if not rooms.arrival_open(room):
        return []
    return ["hand", *PRO_SEAT_OPS] if room.pro else ["hand"]


def _arrival(room, member: str | None) -> str:
    """Someone in the room without a seat: watching, or waiting to be given one."""
    if not member or member not in room.spectators or member in room.players:
        raise AuctionRoomError("pick someone who is in the room without a seat")
    return member


def change_seat(conn, code: str, deck: Deck, host_id: str, op: str, seat: str | None = None,
                newcomer: str | None = None, franchise: str | None = None,
                now: float | None = None):
    """[A374] One seat change, under the room's row lock. `seat` and `newcomer` may be
    handles (A364). Recorded as a SEAT_CTL move and checked by replaying it before anything
    is written, so a change the replay refuses changes nothing."""
    now = time.time() if now is None else now
    room = rooms._load_room(conn, code)
    if not is_auction(room):
        raise AuctionRoomError("this is not an auction room")
    if host_id != room.host_id:
        raise AuctionRoomError("only the host can change who plays")
    rooms._here(room, host_id)
    first = replay(room, deck)
    resolve(room, deck, now)
    before = replay(room, deck)
    errors = seat_change_errors(room, before, op)
    if errors:
        raise AuctionRoomError(errors[0])
    seat = rooms.resolve_member(room, seat) if seat else None
    newcomer = rooms.resolve_member(room, newcomer) if newcomer else None
    players = dict(room.players)
    gone: list[str] = []
    if op in ("cpu", "hand"):
        p = players.get(seat)
        if p is None or p.is_cpu or seat not in before.team_of:
            raise AuctionRoomError("that person is not playing in this room")
        if seat == room.host_id:
            raise AuctionRoomError("make someone else the host first" if op == "hand"
                                   else "the host can't be removed")
        short = p.franchise
    if op == "cpu":
        if len(before.team_of) <= 1:
            raise AuctionRoomError("the last person playing can't be removed")
        cpu_id = f"__cpu_{short}__"
        players = {(cpu_id if k == seat else k):
                   (rooms.RoomPlayer(cpu_id, dict(au.FRANCHISES)[short], is_cpu=True,
                                     franchise=short) if k == seat else v)
                   for k, v in players.items()}
        gone.append(seat)
        move = {"k": SEAT_CTL, "op": "cpu", "seat": seat, "fr": short}
        words = f"{p.name} has left the auction; a computer team runs {short} from here."
    elif op == "hand":
        newcomer = _arrival(room, newcomer)
        name = room.spectators[newcomer] or "Player"
        players = {(newcomer if k == seat else k):
                   (rooms.RoomPlayer(newcomer, name, is_cpu=False, franchise=short)
                    if k == seat else v) for k, v in players.items()}
        gone.append(seat)
        move = {"k": SEAT_CTL, "op": "hand", "seat": seat, "to": newcomer, "fr": short}
        words = f"The host handed {short} from {p.name} to {name}."
    else:
        newcomer = _arrival(room, newcomer)
        name = room.spectators[newcomer] or "Player"
        cpu_id = next((k for k, v in players.items() if v.is_cpu and v.franchise == franchise),
                      None)
        if cpu_id is None:
            raise AuctionRoomError("that franchise is not run by a computer team")
        short = franchise
        players = {(newcomer if k == cpu_id else k):
                   (rooms.RoomPlayer(newcomer, name, is_cpu=False, franchise=short)
                    if k == cpu_id else v) for k, v in players.items()}
        gone.append(cpu_id)
        move = {"k": SEAT_CTL, "op": "seat", "seat": newcomer, "fr": short}
        words = f"{name} takes over {short}."
    kept = (room.players, room.moves)
    room.players = players
    room.moves = room.moves + [move]
    try:
        after = replay(room, deck)            # raises if the change does not replay
    except AuctionRoomError:
        room.players, room.moves = kept
        raise
    if after.phase == "failed":
        _fail(room, after)
    elif after.phase == "complete":
        room.status = "complete"
    elif after.stage() != before.stage():
        room.turn_started_at = now + _stage_seconds(after, room)
    elif op != "cpu":
        # someone new is at the keyboard: they get the time a bid leaves, or the whole
        # stage's time for a choice that needs reading (a fill pick, a twelve, names)
        extra = bid_window(room) if after.phase == "bid" else _stage_seconds(after, room)
        room.turn_started_at = max(room.turn_started_at, now + extra)
    for pid in gone:
        conn.execute("delete from room_players where room_code = %s and player_id = %s",
                     (room.code, pid))
    if newcomer is not None:
        conn.execute("update rooms set spectators = spectators - %s::text where code = %s",
                     (newcomer, room.code))
        room.spectators = {k: v for k, v in room.spectators.items() if k != newcomer}
    _resolve_absent(room, deck, now)
    rooms._save_room(conn, room)
    from web import room_chat
    room_chat._system(conn, room.code, words, room_chat.EVENT_NAME)
    note_chat(conn, room, deck, first)
    return room, gone


def speed_words(room) -> str:
    """[A369] The room's speed as every seat reads it."""
    return {"quick": "Quick", "relaxed": "Relaxed"}.get(speed(room), "Standard") + \
        f" clock: {lot_seconds(room)}s a lot, a bid leaves {bid_window(room)}s, " \
        f"a fill pick {fill_seconds(room)}s"


def note_speed(conn, room) -> None:
    """[A369] Tell the room the host changed the speed, as an Auction line in its chat."""
    from web import room_chat
    room_chat._system(conn, room.code, f"⏱ The host set a {speed_words(room)[0].lower()}"
                      f"{speed_words(room)[1:]}, from the next lot or pick.", room_chat.EVENT_NAME)


def note_chat(conn, room, deck: Deck, first: RoomAuctionReplay) -> None:
    """[A365] Sales, trades and stage changes since `first`, as event lines in the chat.
    Never a reason for a move or a poll to fail."""
    from web import room_chat
    try:
        after = replay(room, deck) if room.status != "failed" else None
        room_chat.note_auction(conn, room, first, after)
    except AuctionRoomError:
        pass


def start(room, deck: Deck, now: float | None = None) -> None:
    """The auction opens: the clock starts on whatever the room first waits for."""
    now = time.time() if now is None else now
    # [A363] A room with something to do before the bidding (a mega room's retentions, a Pro
    # mini room's trades and retentions) opens into the untimed pre-auction stage.
    # [A370] a cutoff the host chose in the lobby is already in the log, and stays after it
    lobby = [m for m in room.moves if m.get("k") != ACCEL_AT]
    if PRE_AUCTION_ON and not lobby and (room.game == "mega" or premoves_on(room)):
        room.moves = [{"k": PRE_MARK}] + room.moves
    r = replay(room, deck)
    room.status = "complete" if r.phase == "complete" else "auctioning"
    room.turn_started_at = now + _stage_seconds(r, room)
    if r.phase == "failed":
        _fail(room, r)


def room_sides(room, deck: Deck):
    """(player_id, RoomPlayer, order, impact) for every seat -- what the match phase needs,
    exactly the shape `web.rooms.room_sides` returns for a draft room."""
    from web.rooms import RoomPlayer
    r = replay(room, deck)
    out = []
    for pid, p in room.players.items():
        team = next(t for t in r.auction.teams if t.short == p.franchise)
        if pid in r.twelves:
            order, impact = r.twelves[pid]
            name = f"{p.name} ({team.short})"
        else:
            order, impact = best_twelve_for(r, team)
            name = team.franchise
        out.append((pid, RoomPlayer(p.player_id, name, p.is_cpu, p.franchise),
                    list(order), impact))
    return out
