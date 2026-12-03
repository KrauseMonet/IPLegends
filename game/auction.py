"""The auction: ten franchises, a ₹120 crore purse each, eighteen players bought, twelve
played. [A136]

Everything here is a pure function of (deck, seed, what the human decided). Nothing is
stored and nothing touches the database, so an auction replays exactly from a seed and a
list of numbers -- A62's shape, carried over from the draft.

Money is held in LAKH throughout (100 lakh = ₹1 crore) so every price is an int and no
rounding decision is ever made twice.

**One number per lot is the whole human decision, in either bidding style.** The computer
teams' willingness to pay is fixed BEFORE a lot opens (it depends on their squads and
purses, never on what the human does to this lot), and every tie-break inside a lot is a
pure hash of (seed, lot, price, leader). So a human clicking "bid" step by step and a
human who sets "I'll go to ₹X" up front produce the same bid log, up to the moment the
clicker stops -- and the clicker's last bid IS their X. `tests/test_auction.py` pins that
equivalence, because both UIs are built on it.

**The rule that stops a team getting stuck.** A bid is legal only if afterwards the team
can still (1) afford every empty place at the minimum price and (2) still form a legal
twelve out of its squad plus the best possible future buys. (2) is `twelve_feasible`, the
auction's version of `could_still_complete` -- but with eighteen bought and twelve played
the squad is no longer the twelve, so position MATCHING is back (A73 could delete it; this
cannot). It stays cheap because A76 gives every card one of only four batting bands.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

from etl.feasibility import (
    BATTING_ROLE_SLOTS,
    BOWLERS_IN_TWELVE, IMPACT_SLOT, OVERSEAS_CAP, TWELVE_SIZE, XI_SIZE, Card, Deck,
    reads_as_keeper,
)
from etl.franchise_map import canonical

# --- the rules --------------------------------------------------------------------------

PURSE = 12_000                  # ₹120 crore, in lakh. Ratified by the user; not tuned.
SQUAD_SIZE = 18                 # bought; TWELVE_SIZE of them play
SQUAD_OVERSEAS_CAP = 6          # the real rule is 8 in 25; 6 in 18 keeps the proportion
MIN_PRICE = 30                  # the lowest base price, and what the fill round charges

# Base price by card rating (A58's 70-99 face value). A declared game-design table, in the
# same category as REPUTATION -- the real auction's own tiers, mapped onto our scale.
BASE_PRICE_TIERS = (            # (minimum display, base price in lakh)
    (94, 200), (90, 150), (87, 125), (84, 100), (81, 75), (78, 50), (75, 40), (0, 30),
)

TEAMS = 10
FRANCHISES = (                  # the ten current franchises: (short, canonical name)
    ("CSK", "Chennai Super Kings"), ("MI", "Mumbai Indians"),
    ("RCB", "Royal Challengers Bengaluru"), ("KKR", "Kolkata Knight Riders"),
    ("RR", "Rajasthan Royals"), ("DC", "Delhi Capitals"),
    ("SRH", "Sunrisers Hyderabad"), ("PBKS", "Punjab Kings"),
    ("GT", "Gujarat Titans"), ("LSG", "Lucknow Super Giants"),
)

# Lots offered; 180 must sell. Split by nationality in the proportion squads can absorb:
# an eighteen holds at most six overseas players, so a third of what sells is overseas.
# Ranking one pool by rating alone gave a catalogue 60% overseas (the strongest seasons
# skew that way), every squad filled its six by mid-auction, and 95 overseas lots went
# unsold while two teams were left with nobody domestic to buy at all.
# [A291] 170/90 was still too many overseas: ten squads hold exactly 60 overseas players
# and all ten always filled their six, so 25-45 overseas lots an auction went unsold (a
# tail-ender sold 49% of the time, 26% in a mega auction) while Indians sold 77-99%. 68
# leaves a real auction's margin of unsold overseas players and gives the rest to Indians.
DOMESTIC_LOTS = 192
OVERSEAS_LOTS = 68

# [A291] Each passport's lots are shared out by BATTING BAND (top / middle / finisher /
# tail, A76) rather than taken strongest-first. Strongest-first listed ~29 middle-order
# batters for ten teams that each set out to buy three, and 132 tail-enders for 50 places:
# finisher and middle-order seasons rate lower across the archive, so a rating cut-off
# starves exactly the places only they can fill. Declared game design: each batting band
# is listed at 1.4x the places the computer teams aim to buy in it (BAND_TARGET: 40/30/40),
# and the tail takes the rest, since it carries the bowling every twelve needs five of.
BAND_SHARES = (0.215, 0.16, 0.215, 0.41)
MARQUEE_SIZE = 12
SET_SIZE = 12

# --- retentions and Right to Match [A138] -------------------------------------------------
#
# The real 2025 mega-auction rules, adapted where the archive cannot support them. A team
# may keep players from its OWN franchise's nineteen seasons before the auction -- one
# season per person, chosen by the team -- at the real capped-player slabs, in order. Every
# retention place not used becomes a Right to Match card. The real rules also allow two
# uncapped players at ₹4 cr; the archive holds no international-cap data to say who is
# uncapped, and a ₹4 cr slot open to anybody would retain a 99 for a sixth of his price, so
# that slot is left out rather than approximated.
RETENTION_SLABS = (1800, 1400, 1100, 1800, 1400)
MAX_RETENTIONS = len(RETENTION_SLABS)


@dataclass(frozen=True)
class Economy:
    """[A334] The money and the squads one auction is played with: a Pro room's house rules
    may change them (stage B). STANDARD is the auction everybody has always played, and every
    rule below reduces to exactly the old arithmetic when given it."""
    purse: int = 0                   # lakh; 0 reads as PURSE (bound when built, see `of`)
    squad_size: int = 0
    overseas_cap: int = 0
    # [A335] stage C. Each default is the standard auction's, and a default means the rule
    # is not in play at all, so a room with none of them builds exactly the old auction.
    era: tuple[int, int] | None = None   # (first, last season) players are drawn from
    rival: float = 1.0                   # every computer team's view of a player, x this
    marquee: int | None = None           # players in the marquee sets; None is MARQUEE_SIZE

    @staticmethod
    def of(purse: int | None = None, squad_size: int | None = None,
           overseas_cap: int | None = None, *, era: tuple[int, int] | None = None,
           rival: float = 1.0, marquee: int | None = None) -> "Economy":
        return Economy(purse or PURSE, squad_size or SQUAD_SIZE,
                       overseas_cap or SQUAD_OVERSEAS_CAP, era, rival, marquee)


def standard_economy() -> "Economy":
    """Read when called, never frozen at import (a test may move a constant)."""
    return Economy.of()


def retention_slabs(budget: int) -> tuple[int, ...]:
    """[A334] The slabs, scaled with the purse and rounded to the bidding ladder's 25 lakh,
    so ₹80 cr buys the same share of a squad's money as ₹120 cr does. The real slabs at
    the standard purse."""
    if budget == PURSE:
        return RETENTION_SLABS
    return tuple(max(MIN_PRICE, round(s * budget / PURSE / 25) * 25) for s in RETENTION_SLABS)
RTM_PLACES = 6                  # retentions + RTM cards <= 6, as in 2025

# [A335] The eras a Pro room may draw its players from, by first season. Measured by
# `tools.auction_calibration --economy --eras` before each was offered; 2014-2019 was not,
# since it has fewer Indian players (177) than a standard auction lists.
ERAS = {2008: (2008, 2015), 2016: (2016, 2026), 2020: (2020, 2026)}
# An era has about half the players the whole archive has, so listing the standard 192 and
# 68 would put nearly all of them in the catalogue and leave the fill round nobody. Each
# passport lists at most this share of the era's players instead; at the standard rules it
# never binds (192 of ~440, 68 of ~355).
ERA_LIST_SHARE = 0.8

_ERA_DECKS: dict = {}


def era_deck(deck: Deck, era: tuple[int, int] | None) -> Deck:
    """[A335] The deck with only the seasons inside `era`; the deck itself for None. Cached
    per deck and era, because a room replays its auction on every uncached poll."""
    if era is None:
        return deck
    key = (id(deck), era)
    if key not in _ERA_DECKS:
        if len(_ERA_DECKS) > 16:
            _ERA_DECKS.clear()
        lo, hi = era
        by_fs = {fs: cards for fs, cards in deck.cards_by_fs.items()
                 if cards and lo <= (cards[0].season_year or 0) <= hi}
        _ERA_DECKS[key] = (deck, Deck(by_fs, [fs for fs in deck.fs_ids if fs in by_fs]))
    return _ERA_DECKS[key][1]

# --- money helpers ----------------------------------------------------------------------


def base_price(card: Card) -> int:
    d = card.display or 0
    return next(price for floor, price in BASE_PRICE_TIERS if d >= floor)


def increment(price: int) -> int:
    """The official ladder: ₹5L steps below ₹1 cr, ₹10L to ₹2 cr, ₹20L to ₹3 cr, ₹25L
    above. Keyed on the CURRENT price, as the auctioneer calls it."""
    if price < 100:
        return 5
    if price < 200:
        return 10
    if price < 300:
        return 20
    return 25


def next_price(price: int) -> int:
    return price + increment(price)


def crore(lakh: int) -> str:
    return f"₹{lakh / 100:.2f} cr" if lakh >= 100 else f"₹{lakh}L"


# --- deterministic hashing --------------------------------------------------------------
#
# A `random.Random` per bid step would work and costs ~20µs to construct; a calibration run
# makes millions of these draws. splitmix64 is the standard cheap, well-mixed integer hash.

_MASK = (1 << 64) - 1


def _mix(*parts: int) -> int:
    h = 0x9E3779B97F4A7C15
    for p in parts:
        h = (h ^ (p & _MASK)) & _MASK
        h = (h + 0x9E3779B97F4A7C15) & _MASK
        z = h
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
        h = z ^ (z >> 31)
    return h


def _unit(*parts: int) -> float:
    """A uniform draw in [0, 1) that is a pure function of its arguments."""
    return _mix(*parts) / 2 ** 64


def _pid(person_id: str) -> int:
    """A stable integer for a person id. Never `hash()`: CPython salts str hashes per
    process, which is exactly A125's bug."""
    return int.from_bytes(person_id.encode()[:8].ljust(8, b"\0"), "big") ^ len(person_id)


# --- the legality algebra ---------------------------------------------------------------

# A76 gives every card exactly one of four bands; the Impact slot takes anybody. Read from
# the one table rather than copied (A323 widened the finisher's to 5-8, sharing 8 with the
# tail, and a copy here would have silently kept 5-7).
_BAND_NAMES = ("top", "middle", "finisher", "tail")
_BAND_OF_MIN = {min(BATTING_ROLE_SLOTS[n]): i for i, n in enumerate(_BAND_NAMES)}
_BAND_SLOTS = tuple(BATTING_ROLE_SLOTS[n] | {IMPACT_SLOT} for n in _BAND_NAMES)
_BAND_CAP = tuple(len(s) for s in _BAND_SLOTS)

# Hall's theorem: real cards can be given distinct slots iff, for every set of bands, the
# cards in them number no more than the slots those bands can reach. Sixteen subsets.
_HALL = tuple(
    (mask, len(frozenset().union(*(_BAND_SLOTS[b] for b in range(4) if mask >> b & 1))))
    for mask in range(1, 16)
)


def band(card: Card) -> int:
    return _BAND_OF_MIN[min(card.positions)]


def _matchable(counts: tuple[int, int, int, int]) -> bool:
    return all(sum(counts[b] for b in range(4) if mask >> b & 1) <= cap
               for mask, cap in _HALL)


def _type_code(card: Card) -> int:
    return (band(card) << 3) | (card.has_bowl << 2) | (card.keeper_eligible << 1) \
        | (card.overseas is True)


def _signature(squad: list[Card]) -> tuple[int, ...]:
    counts = [0] * 32
    for c in squad:
        counts[_type_code(c)] += 1
    return tuple(counts)


def twelve_feasible(squad: list[Card], wildcards: int) -> bool:
    """Can a legal twelve be formed from `squad` plus `wildcards` future buys, each assumed
    the best possible (bats anywhere, bowls, keeps, domestic)?

    A wildcard dominates a real card in every respect, so the best case uses as many as
    there are and exactly `12 - wildcards` real cards. The optimism is the same one A73
    already lives with and is measured, not assumed: the fill round reports every time a
    future buy turns out not to exist.
    """
    return _feasible(_signature(squad), max(0, wildcards))


@lru_cache(maxsize=200_000)
def _feasible(counts32: tuple[int, ...], wildcards: int) -> bool:
    real = max(0, TWELVE_SIZE - wildcards)
    wild = TWELVE_SIZE - real
    # state: (top, middle, finisher, tail, overseas, bowlers capped at 5, keeper)
    states = {(0, 0, 0, 0, 0, 0, False)}
    for code, count in enumerate(counts32):
        if not count:
            continue
        b, bowls, keeps, ov = code >> 3, code >> 2 & 1, code >> 1 & 1, code & 1
        grown = set()
        for st in states:
            n = st[0] + st[1] + st[2] + st[3]
            for k in range(count + 1):
                if n + k > real or st[b] + k > _BAND_CAP[b] or st[4] + k * ov > OVERSEAS_CAP:
                    break
                bands = list(st[:4])
                bands[b] += k
                grown.add((*bands, st[4] + k * ov, min(BOWLERS_IN_TWELVE, st[5] + k * bowls),
                           st[6] or (k > 0 and bool(keeps))))
        states = grown
    return any(
        sum(st[:4]) == real and _matchable(st[:4])
        and st[5] + wild >= BOWLERS_IN_TWELVE and (st[6] or wild >= 1)
        for st in states
    )


def _card_value(c: Card) -> float:
    """What auto-pick maximises: the card's face value, tie-broken by the engine's own
    rating so the choice is deterministic."""
    return (c.display or 0) + 0.01 * c.rating


def best_twelve(squad: list[Card]) -> list[Card] | None:
    """The legal twelve with the highest total face value, found exactly. None if the squad
    cannot field one. The same (band, overseas, bowlers, keeper) state as `_feasible`, but
    over individual cards because two cards of one type can differ in value."""
    best: dict[tuple, tuple[float, tuple[int, ...]]] = {(0, 0, 0, 0, 0, 0, False): (0.0, ())}
    for i, c in enumerate(squad):
        b, ov = band(c), int(c.overseas is True)
        for st, (val, chosen) in list(best.items()):
            if sum(st[:4]) >= TWELVE_SIZE or st[b] >= _BAND_CAP[b] or st[4] + ov > OVERSEAS_CAP:
                continue
            bands = list(st[:4])
            bands[b] += 1
            key = (*bands, st[4] + ov, min(BOWLERS_IN_TWELVE, st[5] + c.has_bowl),
                   st[6] or c.keeper_eligible)
            cand = (val + _card_value(c), chosen + (i,))
            if key not in best or cand[0] > best[key][0]:
                best[key] = cand
    finals = [(val, chosen) for st, (val, chosen) in best.items()
              if sum(st[:4]) == TWELVE_SIZE and _matchable(st[:4])
              and st[5] >= BOWLERS_IN_TWELVE and st[6]]
    if not finals:
        return None
    _, chosen = max(finals)
    return [squad[i] for i in chosen]


def _perfect_order(xi: list[Card]) -> list[Card] | None:
    """Eleven cards into positions 1-11, one each, or None. Plain augmenting paths."""
    owner: dict[int, int] = {}

    def place(i: int, seen: set[int]) -> bool:
        for slot in sorted(xi[i].positions):
            if slot in seen:
                continue
            seen.add(slot)
            if slot not in owner or place(owner[slot], seen):
                owner[slot] = i
                return True
        return False

    for i in range(len(xi)):
        if not place(i, set()):
            return None
    order = [xi[owner[s]] for s in range(1, XI_SIZE + 1)]
    # Better batters higher, wherever both players may bat in each other's place.
    changed = True
    while changed:
        changed = False
        for i in range(XI_SIZE):
            for j in range(i + 1, XI_SIZE):
                a, b = order[i], order[j]
                if (_bat(b) > _bat(a) and (i + 1) in b.positions
                        and (j + 1) in a.positions):
                    order[i], order[j] = b, a
                    changed = True
    return order


def _bat(c: Card) -> float:
    return c.bat if c.has_bat else -9.9


def arrange(twelve: list[Card]) -> tuple[list[Card], Card] | None:
    """A batting order and an Impact Player for a legal twelve.

    The Impact Player is a SPECIALIST where one can be spared: he comes on at the innings
    break for one discipline only (A78), so a pure batter or bowler loses nothing by it
    while an all-rounder or keeper loses half his value. The keeper stays in the eleven,
    and an eleven that still holds five bowlers is preferred, though a legal twelve may
    lean on the Impact Player for the fifth (A133's `with_bowling_depth`).

    [A170] The WEAKEST specialist who can be spared, not the strongest. This used to sort
    on `-value`, so it benched the best one it could: room KF3LLG's default twelves sat
    Suryakumar Yadav (94) and Matthew Hayden (99) out while 79-rated bowlers started.
    """
    ranked = sorted(twelve, key=lambda c: (c.role not in ("batter", "bowler"),
                                           _card_value(c)))
    for need_five in (True, False):
        for impact in ranked:
            xi = [c for c in twelve if c is not impact]
            if not any(c.keeper_eligible for c in xi):
                continue
            if need_five and sum(c.has_bowl for c in xi) < BOWLERS_IN_TWELVE:
                continue
            order = _perfect_order(xi)
            if order is not None:
                return order, impact
    return None


# --- the catalogue ----------------------------------------------------------------------


@dataclass(frozen=True)
class Lot:
    index: int
    card: Card
    set_code: str
    base: int


def _category(c: Card) -> str:
    # [A244] A batter who can keep is sold with the keepers, not the batters.
    if reads_as_keeper(c):
        return "WK"
    if c.role == "allrounder":
        return "AL"
    if c.role == "bowler":
        # Unknown style gets its own set rather than joining pace (A23).
        return {"pace": "FA", "spin": "SP"}.get(c.bowling_style, "BO")
    return "BA"


_CATEGORY_ORDER = ("BA", "AL", "WK", "FA", "SP", "BO")


def draw_seasons(deck: Deck, seed: int) -> list[Card]:
    """One season of every player, chosen at random per auction, strongest first. The
    catalogue is the top of this list; the rest is the register the fill round draws on."""
    by_person: dict[str, list[Card]] = {}
    for fs_id in sorted(deck.cards_by_fs):
        for c in deck.cards_by_fs[fs_id]:
            by_person.setdefault(c.person_id, []).append(c)
    drawn = []
    for pid in sorted(by_person):
        seasons = by_person[pid]
        drawn.append(seasons[_mix(seed, _pid(pid), 1) % len(seasons)])
    drawn.sort(key=lambda c: (-(c.display or 0), -c.rating, c.person_id))
    return drawn


def band_quotas(lots: int) -> list[int]:
    """`lots` shared over the four bands by BAND_SHARES, largest remainder, so the four
    always add up to `lots` exactly."""
    raw = [share * lots for share in BAND_SHARES]
    out = [int(x) for x in raw]
    for b in sorted(range(4), key=lambda b: (out[b] - raw[b], b))[:lots - sum(out)]:
        out[b] += 1
    return out


def _listed(drawn: list[Card], lots: int) -> list[Card]:
    """One passport's lots: the strongest of each band up to its quota, then -- where a band
    ran short (a mega auction's retentions can thin one) -- the strongest of the rest."""
    chosen: list[Card] = []
    for b, n in enumerate(band_quotas(lots)):
        chosen += [c for c in drawn if band(c) == b][:n]
    if len(chosen) < lots:
        ids = {c.person_id for c in chosen}
        chosen += [c for c in drawn if c.person_id not in ids][:lots - len(chosen)]
    return chosen


def catalogue_sizes(economy: Economy | None = None) -> tuple[int, int]:
    """[A334] Domestic and overseas lots, in proportion to the places of each the ten teams
    have to fill: DOMESTIC_LOTS and OVERSEAS_LOTS at the standard squad of 18 with 6 overseas."""
    e = economy or standard_economy()
    std = standard_economy()
    dom = round(DOMESTIC_LOTS * (e.squad_size - e.overseas_cap) / (std.squad_size - std.overseas_cap))
    ovs = round(OVERSEAS_LOTS * e.overseas_cap / std.overseas_cap)
    return dom, ovs


def build_catalogue(deck: Deck, seed: int, exclude: frozenset[str] = frozenset(),
                    economy: Economy | None = None) -> list[Lot]:
    """DOMESTIC_LOTS domestic and OVERSEAS_LOTS overseas draws, each shared out by batting
    band [A291], in sets run the way the real auction runs them: marquee first, then a set
    of each category in turn, then the second set of each... `exclude` is everyone already
    retained. [A334] With a Pro room's squad rules the counts follow the places."""
    dom_lots, ovs_lots = catalogue_sizes(economy)
    drawn = [c for c in draw_seasons(deck, seed) if c.person_id not in exclude]
    dom = [c for c in drawn if c.overseas is not True]
    ovs = [c for c in drawn if c.overseas is True]
    if economy is not None and economy.era is not None:       # [A335] see ERA_LIST_SHARE
        dom_lots = min(dom_lots, int(ERA_LIST_SHARE * len(dom)))
        ovs_lots = min(ovs_lots, int(ERA_LIST_SHARE * len(ovs)))
    pool = _listed(dom, dom_lots) + _listed(ovs, ovs_lots)
    pool.sort(key=lambda c: (-(c.display or 0), -c.rating, c.person_id))

    # [A335] A Pro room's marquee may be 0, 12 or 24 players, in sets of SET_SIZE.
    size = MARQUEE_SIZE if economy is None or economy.marquee is None else economy.marquee
    marquee, rest = pool[:size], pool[size:]
    sets: list[tuple[str, list[Card]]] = [
        (f"M{i // SET_SIZE + 1}", marquee[i:i + SET_SIZE]) for i in range(0, len(marquee), SET_SIZE)]
    grouped = {cat: [c for c in rest if _category(c) == cat] for cat in _CATEGORY_ORDER}
    round_no = 1
    while any(grouped.values()):
        for cat in _CATEGORY_ORDER:
            chunk, grouped[cat] = grouped[cat][:SET_SIZE], grouped[cat][SET_SIZE:]
            if chunk:
                sets.append((f"{cat}{round_no}", chunk))
        round_no += 1

    lots: list[Lot] = []
    for code, cards in sets:
        # Within a set the order is drawn, as the real auctioneer's is.
        for c in sorted(cards, key=lambda c: _mix(seed, _pid(c.person_id), 2)):
            lots.append(Lot(len(lots), c, code, base_price(c)))
    return lots


# --- teams ------------------------------------------------------------------------------

PERSONALITIES = ("aggressive", "balanced", "value")


@dataclass
class Team:
    index: int
    short: str
    franchise: str
    human: bool = False
    personality: str = "balanced"
    purse: int = PURSE
    squad: list[Card] = field(default_factory=list)
    paid: list[int] = field(default_factory=list)
    retained: int = 0               # how many of `squad` were kept before the auction
    rtm: int = 0                    # Right to Match cards left
    # [A215] a room seat's career legends, free in its squad: one, or more in a Pro room or
    # with pass perks (A311, A312)
    legends: list[Card] = field(default_factory=list)
    # [A297] A mini auction's real limits, per team: its retained squad plus the places it
    # has left (25 at most), its overseas places (8 at most), and the 18 it must reach.
    # The defaults are an open or mega auction's, where all three are the same for everyone.
    squad_size: int = SQUAD_SIZE
    overseas_cap: int = SQUAD_OVERSEAS_CAP
    squad_min: int | None = None
    # [A334] the purse this team began with, before retentions: what its money is measured
    # against. PURSE in every auction but a Pro room's with a different purse.
    budget: int = PURSE
    # [A335] a Pro room's rival bidding: a computer team's every view of a player, times this
    rival: float = 1.0

    @property
    def open_places(self) -> int:
        return self.squad_size - len(self.squad)

    @property
    def required_places(self) -> int:
        """Places that MUST still be filled: up to `squad_min`, or every open place."""
        floor = self.squad_size if self.squad_min is None else self.squad_min
        return max(0, floor - len(self.squad))

    @property
    def overseas(self) -> int:
        return sum(c.overseas is True for c in self.squad)

    def max_bid(self) -> int:
        """The most this team may pay for the next player and still afford every place
        left after it at the minimum price."""
        return self.purse - MIN_PRICE * max(0, self.required_places - 1)

    def may_buy(self, card: Card) -> bool:
        """Every rule except price: room in the squad, room under the overseas cap, and a
        legal twelve still reachable with the card added."""
        if self.open_places <= 0:
            return False
        if card.overseas is True and self.overseas >= self.overseas_cap:
            return False
        if any(c.person_id == card.person_id for c in self.squad):
            return False
        # [A351] A team that only HAS to reach a squad minimum (a mini auction) may count on
        # only the places it must still fill: it can stop at 18 with its money gone, and a
        # wildcard for a place it will never fill is how a team rebuilt from nothing reached
        # 18 with no legal twelve. A legal squad stays legal, so this binds only before then.
        wildcards = self.open_places - 1
        if self.squad_min is not None:
            wildcards = min(wildcards, max(0, self.required_places - 1))
        return twelve_feasible(self.squad + [card], wildcards)


def make_teams(seed: int, human_short: str | None = None,
               humans: frozenset[str] = frozenset(),
               economy: Economy | None = None) -> list[Team]:
    """The ten franchises. `human_short` is the single player's; `humans` is a room's,
    where several franchises are people. A computer team's personality depends only on
    the seed and its index, never on who else is human. [A334] `economy` is a Pro room's
    purse and squad rules; None is the standard auction."""
    e = economy or standard_economy()
    teams = []
    for i, (short, name) in enumerate(FRANCHISES):
        personality = PERSONALITIES[_mix(seed, i, 3) % len(PERSONALITIES)]
        teams.append(Team(i, short, name, human=(short == human_short or short in humans),
                          personality=personality, purse=e.purse, budget=e.purse,
                          squad_size=e.squad_size, overseas_cap=e.overseas_cap,
                          rival=e.rival))
    return teams


# --- how a computer team values a player ------------------------------------------------
#
# Declared game-design constants, tuned by `tools.auction_calibration` against measured
# targets (every team legal, purses spent, prices ordered by quality) -- not by feel.

# How a computer team values a player: V(rating) = A * exp(K * (rating - 70)), in lakh.
# ONE CURVE PER FORMAT [A142], because the two economies differ: an open auction puts a
# full ₹120 cr in every team's hand with no stars retained, a mega auction arrives with
# retentions already paid. Both measured against the real 2025 mega auction (182 sold for
# ₹639 cr; ₹27 cr top; 2 sold above ₹25 cr, 3 above ₹20 cr; mean ₹3.51 cr):
#   open (120, 0.08) -- was (180, 0.08) for both: six ₹25 cr+ buys an auction and four or
#       five teams taking two ₹15 cr+ stars. Now ~0.6 above ₹25 cr, ~3.5 above ₹20 cr,
#       top ~₹24.5 cr -- at the honest cost that computer teams leave ~25% of a full purse
#       unspent, since only the money habits of a real auction ever produced real prices.
#   mega (80, 0.13) -- steeper, because retentions already took the money and legends out:
#       the old shared curve topped out at ~₹17.9 cr. Now ~1.2 above ₹25 cr, ~2.8 above
#       ₹20 cr, top ~₹27 cr, mean ~₹3.70 cr, Right to Match used ~9.8 (2025: 8).
OPEN_VALUE = (120.0, 0.08)
MEGA_VALUE = (80.0, 0.13)
NOISE = 0.20                    # each team's view of a player varies by +/- this
PURSE_PRESSURE = 0.8            # how strongly money left per place moves the ceiling
LOYALTY = 1.15                  # a franchise pays more for its own former players

# No single player takes more than this share of a purse. Without it the only way the
# sweep could get purses spent was an exponential curve steep enough to send stars to
# ₹65-106 cr -- over half a purse on one man, where the real auction's record is under
# ₹30 cr -- after which the teams that paid it limped through the fill round. A declared
# ceiling on the market, like the real auction's own purse arithmetic imposes in practice.
# COMPUTER TEAMS ONLY, ratified by the user: a human may pay whatever they like, and the
# reserve rule is the only thing that limits them.
MAX_SHARE = 0.25

BAND_TARGET = (4, 3, 4, 5)      # top / middle / finisher / tail wanted in a squad of 18
KEEPERS_WANTED = 2
BOWLERS_WANTED = 7


def value_curve(display: int | None, mega: bool = False, mini: bool = False) -> float:
    a, k = MINI_VALUE if mini else MEGA_VALUE if mega else OPEN_VALUE
    return a * math.exp(k * ((display or 70) - 70))


def need(team: Team, card: Card) -> float:
    # [A297] The targets are for a squad of eighteen; a mini auction's squads run to 25,
    # so they scale with the squad (and are exactly the old ones at eighteen).
    scale = team.squad_size / SQUAD_SIZE
    m = 1.0
    b = band(card)
    target = round(BAND_TARGET[b] * scale)
    have = sum(band(c) == b for c in team.squad)
    if have < target:
        m *= min(1.3, 1.0 + 0.1 * (target - have))
    elif have >= target + 2:
        m *= 0.55
    keepers = sum(c.keeper_eligible for c in team.squad)
    if card.keeper_eligible:
        if keepers == 0:
            m *= 1.4
        elif keepers >= round(KEEPERS_WANTED * scale) and reads_as_keeper(card):
            m *= 0.8
    if card.has_bowl:
        bowlers = sum(c.has_bowl for c in team.squad)
        wanted = round(BOWLERS_WANTED * scale)
        if bowlers < wanted:
            m *= 1.0 + 0.05 * (wanted - bowlers)
    if card.overseas is True and team.overseas >= OVERSEAS_CAP:
        m *= 0.7
    return m


def _personality(team: Team, card: Card) -> float:
    d = card.display or 70
    if team.personality == "aggressive":
        return 1.2 if d >= 88 else 1.0
    if team.personality == "value":
        return 0.85 if d >= 88 else (1.1 if d < 82 else 1.0)
    return 1.0


def _loyal(team: Team, card: Card) -> float:
    try:
        return LOYALTY if card.franchise and canonical(card.franchise) == team.franchise else 1.0
    except RuntimeError:
        return 1.0


# [A334] How a computer team's view of a player moves with a Pro room's money and squads,
# both 1 at the standard rules. Money per place is already in `pressure`, so these are the
# part `pressure` cannot see. Exponents MEASURED by `tools.auction_calibration --economy`.
ECONOMY_PURSE_EXP = 0.0
ECONOMY_SQUAD_EXP = 0.0


def economy_scale(team: Team) -> float:
    if team.budget == PURSE and team.squad_size == SQUAD_SIZE:
        return 1.0
    return ((team.budget / PURSE) ** ECONOMY_PURSE_EXP
            * (SQUAD_SIZE / team.squad_size) ** ECONOMY_SQUAD_EXP)


def cpu_ceiling(team: Team, lot: Lot, seed: int, round_no: int, mega: bool = False) -> int:
    """The most a computer team will pay for this lot, fixed before the lot opens.

    Deliberately blind to anything the human does to THIS lot, which is what makes the two
    bidding styles the same game (module docstring)."""
    card = lot.card
    if not team.may_buy(card):
        return 0
    per_place = (team.purse - MIN_PRICE * team.open_places) / max(1, team.open_places)
    pressure = max(0.3, min(2.5, per_place / (PURSE / SQUAD_SIZE))) ** PURSE_PRESSURE
    noise = 1.0 + NOISE * (2 * _unit(seed, team.index, lot.index, round_no, 4) - 1)
    value = (value_curve(card.display, mega) * need(team, card) * pressure
             * _personality(team, card) * _loyal(team, card) * noise
             * economy_scale(team) * team.rival)
    ceiling = min(int(value), team.max_bid(), int(MAX_SHARE * team.budget))
    return ceiling if ceiling >= lot.base else 0


# --- retentions ---------------------------------------------------------------------------

RETAIN_MIN = 90                 # a computer team keeps its own legends rated at least this
RETAIN_COUNT = {"aggressive": 5, "balanced": 4, "value": 3}
RTM_PREMIUM = 1.05              # how far past its own ceiling a team goes for its old player


def franchise_of(card: Card) -> str | None:
    try:
        return canonical(card.franchise) if card.franchise else None
    except RuntimeError:
        return None


def retention_pool(deck: Deck, franchise: str) -> list[Card]:
    """Every season a franchise ever had, strongest first. A team keeps at most one season
    of any one person, and chooses which."""
    pool = [c for cards in deck.cards_by_fs.values() for c in cards
            if franchise_of(c) == franchise]
    pool.sort(key=lambda c: (-(c.display or 0), -c.rating, c.person_id, c.season_year or 0))
    return pool


def retention_errors(team: Team, chosen: list[Card],
                     max_retentions: int | None = None) -> list[str]:
    """Why a set of retentions is not allowed, or nothing. Checked for the computer teams
    as well as the human -- a rule enforced for one side only is half a rule.
    [A331] `max_retentions` is a room's house rule; the default is the real one."""
    if max_retentions is None:          # read when called, never frozen at import
        max_retentions = MAX_RETENTIONS
    errors = []
    if len(chosen) > max_retentions:
        errors.append(f"at most {max_retentions} retention{'s' if max_retentions != 1 else ''}")
    if len({c.person_id for c in chosen}) != len(chosen):
        errors.append("one season per player")
    if any(franchise_of(c) != team.franchise for c in chosen):
        errors.append("only your own franchise's players")
    if sum(c.overseas is True for c in chosen) > team.overseas_cap:
        errors.append("too many overseas players")
    if not twelve_feasible(chosen, team.squad_size - len(chosen)):
        errors.append("no legal twelve could be built around them")
    return errors


def retain(team: Team, chosen: list[Card], rtm_cards: int | None = None) -> None:
    """[A331] `rtm_cards` is a room's house rule: never more cards than that, and never more
    retentions and cards together than the real six."""
    if rtm_cards is None:
        rtm_cards = RTM_PLACES
    for card, price in zip(chosen, retention_slabs(team.budget)):
        team.squad.append(card)
        team.paid.append(price)
        team.purse -= price
    team.retained = len(chosen)
    team.rtm = min(rtm_cards, RTM_PLACES - len(chosen))


def cpu_retain(team: Team, pool: list[Card], taken: set[str],
               max_retentions: int | None = None) -> list[Card]:
    """Keep the best season of each of the franchise's own legends, up to what the team's
    personality allows. A declared rule, measured by the calibration like the rest.
    [A331] Never more than a room's house rule allows."""
    if max_retentions is None:
        max_retentions = MAX_RETENTIONS
    best: dict[str, Card] = {}
    for c in pool:                   # pool is strongest first, so the first seen is best
        if c.person_id not in taken:
            best.setdefault(c.person_id, c)
    chosen: list[Card] = []
    for c in best.values():
        if (len(chosen) >= min(RETAIN_COUNT[team.personality], max_retentions)
                or (c.display or 0) < RETAIN_MIN):
            break
        if not retention_errors(team, chosen + [c], max_retentions):
            chosen.append(c)
    return chosen


# --- Right to Match -----------------------------------------------------------------------


def rtm_holder(auction: "Auction", lot: Lot, winner: int) -> Team | None:
    """The franchise this season was played for, if it still holds a card and could take
    the player. A season played for Deccan or Kochi has nobody to come back for it."""
    home = franchise_of(lot.card)
    for team in auction.teams:
        if (team.franchise == home and team.index != winner and team.rtm > 0
                and team.may_buy(lot.card)):
            return team
    return None


def _ladder_at_most(price: int, floor: int) -> int:
    """The highest price on the bidding ladder that is at most `price`, from `floor` up."""
    p = floor
    while next_price(p) <= price:
        p = next_price(p)
    return p


def cpu_rtm_limit(team: Team, lot: Lot, ceiling: int) -> int:
    """How far a computer team will go to take back its own player with a card."""
    return min(int(ceiling * RTM_PREMIUM), team.max_bid())


# --- a lot ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Bid:
    team: int
    price: int


@dataclass
class Sale:
    lot: Lot
    round: str                  # "main" | "accelerated" | "fill"
    winner: int | None          # team index, None if unsold
    price: int
    bids: list[Bid]
    rtm: "RtmEvent | None" = None


@dataclass(frozen=True)
class RtmEvent:
    """A Right to Match, as it happened: `holder` played the card after the hammer at
    `hammer`, the winner made a final raise to `raised_to` (equal to `hammer` if none),
    and the holder matched it or did not."""
    holder: int
    hammer: int
    raised_to: int
    matched: bool


def bid_log(lot: Lot, ceilings: dict[int, int], seed: int, round_no: int,
            human: int | None = None) -> list[Bid]:
    """The ascending auction for one lot, given every team's ceiling.

    The lot opens at its base price. At each step whoever is willing to go to the next
    price and is not already leading may bid; the human, if willing, goes first (they are
    the one clicking), otherwise the next bidder is a pure hash of where the lot stands.
    Ends when nobody but the leader is willing."""
    return continue_bidding(lot, [], ceilings, seed, round_no, human)


def continue_bidding(lot: Lot, bids: list[Bid], ceilings: dict[int, int], seed: int,
                     round_no: int, human: int | None = None) -> list[Bid]:
    """`bid_log`, resumed from wherever `bids` left the lot. A room needs this: several
    humans bid by hand, so a lot is not one call but a series of them, each human bid
    followed by whatever the automatic bidders (`ceilings`) do in reply. The tie-break is
    the same hash of (lot, price, leader), so resuming never changes what would have
    happened -- `bid_log` is exactly this from an empty log."""
    bids = list(bids)
    leader: int | None = bids[-1].team if bids else None
    price = bids[-1].price if bids else lot.base
    while True:
        target = lot.base if leader is None else next_price(price)
        willing = sorted(t for t, cap in ceilings.items() if t != leader and cap >= target)
        if not willing:
            return bids
        if human is not None and human in willing:
            chosen = human
        else:
            chosen = willing[_mix(seed, lot.index, round_no, target, -1 if leader is None
                                  else leader, 5) % len(willing)]
        bids.append(Bid(chosen, target))
        leader, price = chosen, target


# --- the auction ------------------------------------------------------------------------


class Human:
    """What a human has decided, asked for one lot at a time. The web layer replays
    recorded numbers and pauses when it runs out; the calibration supplies a strategy."""

    def ceiling(self, auction: "Auction", team: Team, lot: Lot, round_no: int) -> int:
        return 0

    def fill_choice(self, auction: "Auction", team: Team, options: list[Card]) -> Card:
        return max(options, key=_card_value)

    def retain(self, auction: "Auction", team: Team, pool: list[Card]) -> list[Card]:
        return []

    def rtm_use(self, auction: "Auction", team: Team, lot: Lot, price: int,
                winner: Team) -> bool:
        """Your old player just sold to `winner` for `price`. Play a card?"""
        return False

    def rtm_raise(self, auction: "Auction", team: Team, lot: Lot, price: int,
                  holder: Team) -> int:
        """You won, and `holder` played a card. Your one final raise (price = none)."""
        return price

    def rtm_match(self, auction: "Auction", team: Team, lot: Lot, price: int,
                  winner: Team) -> bool:
        """`winner` raised to `price` after your card. Match it?"""
        return False


ROUNDS = ("main", "accelerated")


@dataclass
class Auction:
    seed: int
    lots: list[Lot]
    teams: list[Team]
    mega: bool = False              # retentions and Right to Match [A138]
    sales: list[Sale] = field(default_factory=list)
    register: list[Card] = field(default_factory=list)  # drawn, never catalogued
    # [A150] Every season in the deck: the fill round's last resort, used only for a team
    # the unsold lots and the register can no longer complete. See `fill_options`.
    reserve: list[Card] = field(default_factory=list)
    # [A335] In an era auction `reserve` is the era's seasons and this is the whole deck:
    # the last resort after the last resort, so a team is never stranded by an era alone.
    # `outside_fills` counts every player it hands out, which the calibration reports.
    outside: list[Card] = field(default_factory=list)
    outside_fills: int = 0
    stranded: list[int] = field(default_factory=list)   # teams the fill round could not finish
    fills: int = 0                                      # players the fill round handed out
    # The lot being decided, while a Right to Match is asked about it -- so a paused
    # auction can still show the bidding that led to the question.
    current_bids: list[Bid] = field(default_factory=list)
    # [A141] Auction rooms only: legends a human claimed and lost to a better season,
    # {team index: [(card, winning team index)]}. Empty everywhere else.
    retention_lost: dict = field(default_factory=dict)
    # [A297] A mini auction's market: ages, debutants and money a place. None otherwise.
    market: "Market | None" = None

    @property
    def unsold(self) -> list[Lot]:
        sold = {s.lot.index for s in self.sales if s.winner is not None}
        return [lot for lot in self.lots if lot.index not in sold]

    def twelve(self, team: Team) -> tuple[list[Card], Card] | None:
        chosen = best_twelve(team.squad)
        return arrange(chosen) if chosen else None


def lot_ceilings(auction: Auction, lot: Lot, round_name: str,
                 human_ceiling: int = 0) -> dict[int, int]:
    """Every team's ceiling for this lot. The human's is whatever they asked for, clipped
    to what the reserve rule lets them pay -- and never to the computer teams' cap."""
    round_no = ROUNDS.index(round_name)
    ceilings: dict[int, int] = {}
    for team in auction.teams:
        if team.human:
            cap = min(human_ceiling, team.max_bid()) if team.may_buy(lot.card) else 0
            ceilings[team.index] = cap if cap >= lot.base else 0
        elif auction.market is not None:
            ceilings[team.index] = mini_ceiling(team, lot, auction.seed, round_no, auction.market)
        else:
            ceilings[team.index] = cpu_ceiling(team, lot, auction.seed, round_no, auction.mega)
    return ceilings


def human_index(auction: Auction) -> int | None:
    return next((t.index for t in auction.teams if t.human), None)


def preview(auction: Auction, lot: Lot, round_name: str, human_ceiling: int) -> list[Bid]:
    """The bid log this lot WOULD produce at `human_ceiling`, changing nothing. What a
    human who has bid, and may bid again, is shown."""
    return bid_log(lot, lot_ceilings(auction, lot, round_name, human_ceiling), auction.seed,
                   ROUNDS.index(round_name), human_index(auction))


def _offer(auction: Auction, lot: Lot, round_name: str, human: Human | None) -> Sale:
    round_no = ROUNDS.index(round_name)
    wanted = 0
    hi = human_index(auction)
    if hi is not None and human is not None and auction.teams[hi].may_buy(lot.card):
        wanted = human.ceiling(auction, auction.teams[hi], lot, round_no)
    ceilings = lot_ceilings(auction, lot, round_name, wanted)
    bids = bid_log(lot, ceilings, auction.seed, round_no, hi)
    if not bids:
        return Sale(lot, round_name, None, 0, bids)
    buyer, price = bids[-1].team, bids[-1].price
    event = None
    auction.current_bids = bids
    if auction.mega:
        buyer, price, event = _right_to_match(auction, lot, buyer, price, ceilings, human)
    team = auction.teams[buyer]
    team.squad.append(lot.card)
    team.paid.append(price)
    team.purse -= price
    return Sale(lot, round_name, buyer, price, bids, event)


def _right_to_match(auction: Auction, lot: Lot, winner_idx: int, hammer: int,
                    ceilings: dict[int, int], human: Human | None):
    """The 2025 rule. The player's old franchise may play a card; the winner then makes ONE
    final raise; the old franchise matches it and takes the player, or the winner has him
    at the raised price. A card is spent only when it is matched."""
    winner = auction.teams[winner_idx]
    holder = rtm_holder(auction, lot, winner_idx)
    if holder is None or holder.max_bid() < hammer:
        return winner_idx, hammer, None

    def asks(team: Team) -> bool:
        return team.human and human is not None

    limit = 0 if asks(holder) else cpu_rtm_limit(holder, lot, ceilings[holder.index])
    use = (human.rtm_use(auction, holder, lot, hammer, winner) if asks(holder)
           else limit >= hammer)
    if not use:
        return winner_idx, hammer, None

    if asks(winner):
        wanted = human.rtm_raise(auction, winner, lot, hammer, holder)
    else:
        # Halfway to what the winner would have paid: enough to make the card cost
        # something, not so much that a declined match leaves the winner badly overpaid.
        wanted = hammer + (max(hammer, ceilings[winner_idx]) - hammer) // 2
    raised = _ladder_at_most(min(max(wanted, hammer), winner.max_bid()), hammer)

    if raised > holder.max_bid():
        matched = False
    elif raised == hammer:
        matched = True
    elif asks(holder):
        matched = human.rtm_match(auction, holder, lot, raised, winner)
    else:
        matched = limit >= raised
    event = RtmEvent(holder.index, hammer, raised, matched)
    if matched:
        holder.rtm -= 1
        return holder.index, raised, event
    return winner_idx, raised, event


class RetentionError(ValueError):
    pass


def _retentions(deck: Deck, seed: int, teams: list[Team], human: Human | None) -> set[str]:
    """Every team keeps its players before the auction opens, the human first so a legend
    two franchises share is never taken out from under them. Returns who was kept."""
    taken: set[str] = set()
    order = sorted(teams, key=lambda t: (not t.human, t.index))
    for team in order:
        pool = [c for c in retention_pool(deck, team.franchise) if c.person_id not in taken]
        if team.human and human is not None:
            chosen = human.retain(None, team, pool)
            errors = retention_errors(team, chosen)
            if errors or any(c.person_id in taken for c in chosen):
                raise RetentionError("; ".join(errors) or "already retained elsewhere")
        else:
            chosen = cpu_retain(team, pool, taken)
        retain(team, chosen)
        taken |= {c.person_id for c in chosen}
    return taken


def run_auction(deck: Deck, seed: int, human_short: str | None = None,
                human: Human | None = None,
                on_sale: Callable[[Sale], None] | None = None,
                mega: bool = False, economy: Economy | None = None) -> Auction:
    teams = make_teams(seed, human_short, economy=economy)
    whole = deck
    deck = era_deck(deck, economy.era if economy is not None else None)     # [A335]
    kept: set[str] = set()
    if mega:
        kept = _retentions(deck, seed, teams, human)
    lots = build_catalogue(deck, seed, frozenset(kept), economy)
    listed = {lot.card.person_id for lot in lots} | kept
    register = [c for c in draw_seasons(deck, seed) if c.person_id not in listed]
    auction = Auction(seed, lots, teams, mega=mega, register=register, reserve=reserve_of(deck),
                      outside=reserve_of(whole) if deck is not whole else [])
    for round_name in ROUNDS:
        lots = auction.lots if round_name == "main" else auction.unsold
        for lot in lots:
            if all(t.open_places == 0 for t in auction.teams):
                break
            sale = _offer(auction, lot, round_name, human)
            auction.sales.append(sale)
            if on_sale:
                on_sale(sale)
    _fill(auction, human)
    return auction


# [A291] What the floor shows as "still available", by batting band. A lot not in anybody's
# squad can still be had -- in its own turn, in the accelerated round, or for ₹30L in the
# fill round -- so availability is read off the squads, not off the sale log.
QUALITY_MARK = 85


def band_supply(auction: Auction) -> list[tuple[int, int]]:
    """(available, of which rated QUALITY_MARK or more) per band, top order first."""
    taken = {c.person_id for t in auction.teams for c in t.squad}
    out = [[0, 0] for _ in range(4)]
    for lot in auction.lots:
        if lot.card.person_id in taken:
            continue
        b = out[band(lot.card)]
        b[0] += 1
        b[1] += (lot.card.display or 0) >= QUALITY_MARK
    return [tuple(x) for x in out]


def reserve_of(deck: Deck) -> list[Card]:
    """Every card in the deck, in a fixed order -- the fill round's last resort [A150]."""
    return [c for fs_id in sorted(deck.cards_by_fs) for c in deck.cards_by_fs[fs_id]]


def _fill_key(c: Card):
    return (-(c.display or 0), -c.rating, c.person_id, c.season_year or 0)


def fill_options(auction: Auction, team: Team) -> list[Card]:
    """The players a team short of eighteen may take at the minimum price, best first --
    the ONE definition both the single-player auction and an auction room use.

    From the unsold lots and then the register, as the real auction's long list works.
    **[A150] If those can no longer complete the team, from every season in the deck.**
    `may_buy`'s legality test is optimistic -- it assumes the places still open can be
    filled by anyone at all -- so a team can reach its last place needing, say, a
    wicketkeeper when every keeper in the register has gone. It was then left short, with
    no legal twelve, and an auction room froze on it: the twelve step raised on every poll.
    Widening only when nothing else fits keeps an ordinary fill round exactly as it was,
    and since the deck holds every season of every player, a legal completion that exists
    anywhere is found. One season per person is offered, the strongest.
    """
    taken = {c.person_id for t in auction.teams for c in t.squad}

    def usable(pool):
        seen: set[str] = set()
        out = []
        for c in sorted(pool, key=_fill_key):
            if c.person_id in taken or c.person_id in seen:
                continue
            if team.may_buy(c) and team.purse >= MIN_PRICE:
                seen.add(c.person_id)
                out.append(c)
        return out

    options = usable([lot.card for lot in auction.unsold] + auction.register)
    if not options and auction.reserve:
        options = usable(auction.reserve)
    if not options and auction.outside:
        options = usable(auction.outside)
    return options


def _fill(auction: Auction, human: Human | None) -> None:
    """Every team still short takes a player at the minimum price, fewest-players first --
    from the unsold lots, and then from the rest of the register, as the real auction's
    long list does. A net, not a round anyone should rely on: `fills` counts every player
    it hands out, and a team it cannot finish is recorded in `stranded` rather than
    papered over."""
    while True:
        short = [t for t in auction.teams if t.required_places > 0 and t.index not in auction.stranded]
        if not short:
            return
        team = min(short, key=lambda t: (len(t.squad), t.index))
        options = fill_options(auction, team)
        if not options:
            auction.stranded.append(team.index)
            continue
        if team.human and human is not None:
            card = human.fill_choice(auction, team, options)
        else:
            card = max(options, key=lambda c: need(team, c) * value_curve(c.display, auction.mega,
                                                                           auction.market is not None))
        lot = next((lot for lot in auction.unsold if lot.card is card),
                   Lot(-1, card, "REG", MIN_PRICE))
        team.squad.append(card)
        team.paid.append(MIN_PRICE)
        team.purse -= MIN_PRICE
        auction.fills += 1
        if auction.outside and not any(c is card for c in auction.reserve):
            auction.outside_fills += 1
        auction.sales.append(Sale(lot, "fill", team.index, MIN_PRICE,
                                  [Bid(team.index, MIN_PRICE)]))


# --- how each player came to a squad [A353] ---------------------------------------------

ACQUIRED = ("retained", "legend", "bought", "rtm", "fill", "traded")


def acquisitions(auction: "Auction", team: Team) -> list[str]:
    """How each player in `team.squad` got there, in squad order, read from what the
    auction already recorded: kept before it (`retained`), a career legend brought free
    (`legend`), won under the hammer (`bought`) or through a Right to Match card (`rtm`),
    taken in the fill round (`fill`), or arrived in a trade (`traded`, A174) -- a player
    this team holds with no sale to it behind him. The squad sheet shows it [A353]."""
    out = []
    for i, card in enumerate(team.squad):
        if any(card is lg for lg in team.legends):
            out.append("legend")
            continue
        if i < team.retained:
            out.append("retained")
            continue
        sale = next((s for s in reversed(auction.sales)
                     if s.winner == team.index and s.lot.card is card), None)
        if sale is None:
            out.append("traded")
        elif sale.round == "fill":
            out.append("fill")
        elif sale.rtm is not None and sale.rtm.matched:     # matched: the holder is this buyer
            out.append("rtm")
        else:
            out.append("bought")
    return out


# --- trades [A174] -----------------------------------------------------------------------
#
# After the fill round an auction ROOM may open a trade window between its people: one
# player for one player, no money, never with a computer franchise (ratified by the user).
# These two functions are the squad-level half -- what a swap does to two squads and
# whether both can still play. The window itself (who may offer what, how many, for how
# long) is `web/room_auction.py`'s.

def trade_errors(a: Team, b: Team, give: Card, get: Card) -> list[str]:
    """Why `a` giving `give` to `b` for `get` is not allowed, as seen from `a`; empty when
    it is. Both squads must stay legal afterwards: no one person twice, no more than
    SQUAD_OVERSEAS_CAP overseas players, and a legal twelve still there to be picked --
    `twelve_feasible(squad, 0)`, the exact test with nothing left to buy [A150]."""
    errors = []
    if not any(c is give for c in a.squad):
        errors.append(f"{give.name} is not in your squad")
    if not any(c is get for c in b.squad):
        errors.append(f"{get.name} is not in {b.short}'s squad")
    if errors:
        return errors
    after_a = [c for c in a.squad if c is not give] + [get]
    after_b = [c for c in b.squad if c is not get] + [give]
    for who, whose, squad in (("you", "your", after_a), (b.short, f"{b.short}'s", after_b)):
        ids = [c.person_id for c in squad]
        if len(set(ids)) != len(ids):
            errors.append(f"{who} would hold the same player twice")
        overseas = sum(c.overseas is True for c in squad)
        cap = (a if who == "you" else b).overseas_cap     # [A334] a room's own limit
        if overseas > cap:
            errors.append(f"{who} would have {overseas} overseas players "
                          f"(at most {cap})")
        elif not twelve_feasible(squad, 0):
            errors.append(f"{whose} squad could no longer field a legal twelve")
    return errors


def apply_trade(a: Team, b: Team, give: Card, get: Card) -> tuple[int, int]:
    """Swap the two players, each keeping the price his old team paid for him. Returns
    (what `a` had paid for `give`, what `b` had paid for `get`).

    A retained player who leaves stops being retained: the squad's first `retained` places
    are the retentions (`AuctionSquadOut.retained` reads them that way), so he is removed
    from his place and the count drops, and whoever arrives joins at the end."""
    def out(team: Team, card: Card) -> int:
        i = next(i for i, c in enumerate(team.squad) if c is card)
        team.squad.pop(i)
        paid = team.paid.pop(i)
        if i < team.retained:
            team.retained -= 1
        return paid

    paid_give, paid_get = out(a, give), out(b, get)
    a.squad.append(get)
    a.paid.append(paid_get)
    b.squad.append(give)
    b.paid.append(paid_give)
    return paid_give, paid_get


_TWELVE_VALUE: dict[tuple, float | None] = {}


def twelve_value(squad: list[Card]) -> float | None:
    """The face value of a squad's best twelve, averaged per player: what a trade does to
    a side, as one number. Cached on the squad's membership, since the trade window asks
    the same question of the same squads on every poll."""
    key = tuple(sorted((c.person_id, c.fs_id) for c in squad))
    if key not in _TWELVE_VALUE:
        if len(_TWELVE_VALUE) > 4096:
            _TWELVE_VALUE.clear()
        chosen = best_twelve(squad)
        _TWELVE_VALUE[key] = (None if chosen is None
                              else sum(_card_value(c) for c in chosen) / TWELVE_SIZE)
    return _TWELVE_VALUE[key]


# --- the 2027 mini auction [A297] ---------------------------------------------------------
#
# The real auction's starting point (`game.mini2027.Preset`): ten retained squads, what each
# has left to spend, its places and overseas places, and the list. No retentions to make and
# no Right to Match (none in a mini auction). Computer teams bid as in any auction, with three
# things only a mini auction has, each measured on the real 2024 and 2026 mini auctions:
#
# * AGE. Of everyone shortlisted, each year past 30 cut the odds of being BOUGHT about a
#   quarter (x0.77 a year, 95% x0.64-0.91); among those bought the price barely moved.
#   Modelled as each team's view of a player falling AGE_FACTOR a year past AGE_FROM.
# * DEBUTANTS. Only 11-17% of shortlisted players with no IPL record were bought, but those
#   who were went for about twice a mega auction's debutant prices. Modelled as a scouting
#   draw: SCOUTED of debutants are known to the computer teams, each team keen on one with
#   chance KEEN, and a keen team values an UNCAPPED one at DEBUT_PREMIUM. A CAPPED debutant
#   is an international with no IPL record, and real minis paid those about half what an
#   overseas player with a record fetched (Rs 3.9 / 2.4 cr against 7.4 / 5.7 cr in 2024 /
#   2026), so he is valued at CAPPED_DEBUT, not at the premium [A300]. The rest draw no bid.
# * GAPS. Spending followed what a squad lacked (+Rs 1.73 cr spent a player short in a role),
#   which `need` already carries, scaled to a squad of 25.
# * PASSPORT [A300]. Overseas and Indian cards sit in the same rating range, but real minis
#   spent 58-63% of their money on the overseas players who filled 38% of the places: a side
#   fields only four, so an overseas place is worth more. OVERSEAS_PREMIUM is declared, set
#   to reproduce that split. Without it a 78-rated Indian journeyman fetched Rs 6-7 cr in
#   nearly every auction.
#
# Declared game design, tuned by `tools.mini_calibration` against those targets.

# Measured by `tools.mini_calibration` (20 auctions, no human) against the real minis [A300]:
# spent 85% of the purses (2024 ~87%); top Rs 25.0 cr, the MINI_TOP cap (real 24.75-25.2); 3.5
# sold for Rs 10 cr+ and 16.1 for Rs 5 cr+ (real 5-6 and 13-19, with about a third less money);
# Indians took 42% of the money (real 42% / 37%), 6.8 of them at Rs 5 cr+ (real 7 / 6); average
# prices overseas with a record Rs 7.9 cr (real 7.4 / 5.7), overseas debutants 4.3 (3.9 / 2.4),
# Indians with a record 3.0 (real 2.0-4.9), Indian debutants 2.5 (2.2 / 1.7); 10% of
# debutants bought (real 11-17%); bought by age 25% / 32% / 33% / 18% / 18% under 26 / 26-30 /
# 30-33 / 33-36 / 36+ (real 47 / 31 / 35 / 29 / 19). The curve is steep on purpose: a shallow
# one paid depth too well. AGE_FACTOR went 0.8 -> 0.68 with it, keeping a year's discount at
# about the same number of rating points. NOT matched: Indians bought are 46% players with an
# IPL record against a real 18-29%, because our list's Indian unknowns carry the weaker half
# of debut seasons (A297); that is the list's cards, left for the real register.
MINI_VALUE = (13.0, 0.45)
AGE_FROM = 30
AGE_FACTOR = 0.68
SCOUTED = 0.6
KEEN = 0.5
DEBUT_PREMIUM = 2.5
CAPPED_DEBUT = 0.35     # [A300] a capped debutant's view, against a known player's
MINI_TOP = 2520         # [A300] the highest price paid in a real mini auction (Green, 2026)
OVERSEAS_PREMIUM = 2.3  # [A300] an overseas player's value against an Indian's of the same card


@dataclass(frozen=True)
class Market:
    ages: dict
    debutants: frozenset
    per_place: float                    # money left a place across the league, in lakh
    # [A300] capped players on the list: a capped debutant is an international, priced as
    # a known player, never with the debut premium
    capped: frozenset = frozenset()


def mini_ceiling(team: Team, lot: Lot, seed: int, round_no: int, market: Market) -> int:
    card = lot.card
    if not team.may_buy(card):
        return 0
    pid = _pid(card.person_id)
    premium = 1.0
    if card.person_id in market.debutants:
        if _unit(seed, pid, 7) >= SCOUTED or _unit(seed, team.index, pid, 8) >= KEEN:
            return 0
        premium = CAPPED_DEBUT if card.person_id in market.capped else DEBUT_PREMIUM
    per_place = (team.purse - MIN_PRICE * team.open_places) / max(1, team.open_places)
    pressure = max(0.3, min(2.5, per_place / market.per_place)) ** PURSE_PRESSURE
    age = market.ages.get(card.person_id)
    old = AGE_FACTOR ** max(0.0, age - AGE_FROM) if age is not None else 1.0
    noise = 1.0 + NOISE * (2 * _unit(seed, team.index, lot.index, round_no, 4) - 1)
    passport = OVERSEAS_PREMIUM if card.overseas is True else 1.0
    value = (value_curve(card.display, mini=True) * need(team, card) * pressure
             * _personality(team, card) * old * premium * passport * noise)
    ceiling = min(int(value), team.max_bid(), MINI_TOP)
    return ceiling if ceiling >= lot.base else 0


def mini_catalogue(entries: list[tuple[Card, int, bool]], seed: int,
                   official: dict[str, str] | None = None) -> list[Lot]:
    """The list in sets, as a mini auction runs it: capped players first, a set of each
    category in turn, the strongest first; then the uncapped the same way. Within a set the
    order is drawn.

    [A356] With `official` (person -> set code, from the BCCI's list) the sets are the
    official ones, called in the list's order. A player with no official set -- one a Pro
    room's pre-auction moves released into the auction (A350) -- joins the first official
    set of his own kind (capped or not, and `_category`), or a set of his own at the end
    if the list has none of that kind."""
    if official:
        return _official_catalogue(entries, seed, official)
    sets: list[tuple[str, list[tuple[Card, int]]]] = []
    for prefix, capped in (("", True), ("U", False)):
        group = sorted([(c, b) for c, b, cap in entries if cap == capped],
                       key=lambda cb: (-(cb[0].display or 0), cb[0].person_id))
        grouped = {cat: [cb for cb in group if _category(cb[0]) == cat] for cat in _CATEGORY_ORDER}
        round_no = 1
        while any(grouped.values()):
            for cat in _CATEGORY_ORDER:
                chunk, grouped[cat] = grouped[cat][:SET_SIZE], grouped[cat][SET_SIZE:]
                if chunk:
                    sets.append((f"{prefix}{cat}{round_no}", chunk))
            round_no += 1
    lots: list[Lot] = []
    for code, chunk in sets:
        for c, base in sorted(chunk, key=lambda cb: _mix(seed, _pid(cb[0].person_id), 2)):
            lots.append(Lot(len(lots), c, code, base))
    return lots


def _official_catalogue(entries: list[tuple[Card, int, bool]], seed: int,
                        official: dict[str, str]) -> list[Lot]:
    order: list[str] = []
    members: dict[str, list[tuple[Card, int]]] = {}
    extra: list[tuple[Card, int, bool]] = []
    for c, base, capped in entries:
        code = official.get(c.person_id)
        if code is None:
            extra.append((c, base, capped))
            continue
        if code not in members:
            order.append(code)
            members[code] = []
        members[code].append((c, base))
    for c, base, capped in extra:
        kind = ("" if capped else "U") + _category(c)
        home = next((code for code in order if code.rstrip("0123456789") == kind), None)
        if home is None:
            home = f"{kind}+"
            order.append(home)
            members[home] = []
        members[home].append((c, base))
    lots: list[Lot] = []
    for code in order:
        for c, base in sorted(members[code], key=lambda cb: _mix(seed, _pid(cb[0].person_id), 2)):
            lots.append(Lot(len(lots), c, code, base))
    return lots


def make_mini_teams(preset, seed: int, human_short: str | None = None,
                    humans: frozenset[str] = frozenset()) -> list[Team]:
    teams = make_teams(seed, human_short, humans)
    for t in teams:
        squad = list(preset.squads.get(t.short, []))
        t.squad, t.paid, t.retained = squad, [0] * len(squad), len(squad)
        t.purse = preset.purse[t.short]
        t.squad_size = preset.squad_size[t.short]
        t.overseas_cap = preset.overseas_cap[t.short]
        t.squad_min = MINI_SQUAD_MIN
    return teams


MINI_SQUAD_MIN = 18


def mini_market(preset) -> Market:
    places = sum(preset.squad_size[s] - len(preset.squads.get(s, [])) for s in preset.purse)
    return Market(dict(preset.ages), frozenset(preset.debutants),
                  sum(preset.purse.values()) / max(1, places),
                  frozenset(c.person_id for c, _, capped in preset.lots if capped))


def run_mini_auction(preset, seed: int, human_short: str | None = None,
                     human: Human | None = None,
                     on_sale: Callable[[Sale], None] | None = None) -> Auction:
    teams = make_mini_teams(preset, seed, human_short)
    lots = mini_catalogue(preset.lots, seed, preset.sets)
    auction = Auction(seed, lots, teams, register=[], reserve=[lot.card for lot in lots],
                      market=mini_market(preset))
    for round_name in ROUNDS:
        lots = auction.lots if round_name == "main" else auction.unsold
        for lot in lots:
            if all(t.open_places == 0 for t in auction.teams):
                break
            sale = _offer(auction, lot, round_name, human)
            auction.sales.append(sale)
            if on_sale:
                on_sale(sale)
    _fill(auction, human)
    return auction
