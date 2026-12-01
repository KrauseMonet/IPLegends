"""The daily challenge: today's scenario, today's shared deck, and one attempt each.

Nothing here reimplements the draft. A day is expressed as (a restricted `Deck`, a seed, a
reroll budget of zero, a fallback pool) and handed to `web.session.replay`, which hands it
to `run_draft` -- so the overseas cap, the forward check, the deal-time guarantee and the
reposition rules are the same code the solo draft and the rooms already run. A second copy
of any of that would be a second place for it to drift (the standing argument this module
inherits from `web/rooms.py`'s own refusal to reimplement the loop).

Three things ARE specific to a day and live here:

* **The deck is restricted to the day's sixteen squads.** `Deck.cards_by_fs` still carries
  the whole archive -- only `fs_ids`, the ids actually drawn from, is narrowed -- because
  the fallback pool has to be able to reach squads outside the day when it fires.

* **A per-player seed.** Everyone gets the same sixteen squads and their own order through
  them, which is what makes the challenge comparable without being identical.

* **No rerolls.** `rerolls_allowed=0`, so a `Reroll` in a submitted state is refused rather
  than silently tolerated. Repositions are untouched: the batting order stays rearrangeable,
  exactly as in the solo draft.
"""

from __future__ import annotations

import datetime
import functools
import gzip
import json
import random
from dataclasses import dataclass, field, replace
from pathlib import Path

from etl.feasibility import Deck
from game.scenarios import (
    BALLS_PER_INNINGS, DAILY_DECK_SIZE, RULES_FULL_MATCH, RULES_LEGACY, Outcome, Scenario,
    bonuses_on_offer,
    choose_deck, daily_seed, evaluate, generate, overs_words, rank_key,
)
from game.season import Side
from game.site import SITE_NAME, SITE_ORIGIN
from game.simulator import Innings, Model, Player, play_innings
from web import session as sess

# Rerolls are the one solo affordance a daily challenge withholds: everybody is answering
# the same question off the same squads, so being able to wave a squad away would make two
# scores incomparable. Repositions are NOT withheld -- rearranging a batting order is skill
# applied to what you were dealt, not an escape from it.
DAILY_REROLLS = 0


# [A244] The first day on which a wicketkeeper by trade can fill the keeper place. A day
# before it was drafted, and marked, with only IPL keepers eligible, and widening the
# rule changes which cards the forward check offers -- so an old day's stored state would
# replay to a different twelve. It keeps the old rule. Set to the day after the change
# ships; move it if it ships later.
KEEPER_TRADE_FROM = datetime.date(2026, 11, 3)

_IPL_KEEPER_DECKS: dict[int, Deck] = {}

# [A323] The first day on which a finisher may bat at 8 (BATTING_ROLE_SLOTS["finisher"]
# went from 5-7 to 5-8), and on which a side batting first may rescue a collapse with its
# Impact Player. A day before it keeps both old rules: a wider band changes which cards the
# forward check offers, and a rescue changes the match, so either would replay a stored day
# to something other than what was scored. Set to the day after the change ships; move it
# if it ships later.
BANDS_FROM = datetime.date(2026, 11, 28)
RESCUE_FROM = BANDS_FROM
OLD_FINISHER_SLOTS = frozenset({5, 6, 7})
_OLD_BAND_DECKS: dict[int, Deck] = {}


def old_band_deck(full: Deck) -> Deck:
    """`full` with every finisher's places as they were before A323: 5-7, not 5-8."""
    from etl.feasibility import BATTING_ROLE_SLOTS
    wide = BATTING_ROLE_SLOTS["finisher"]
    deck = _OLD_BAND_DECKS.get(id(full))
    if deck is None or deck.fs_ids != full.fs_ids:
        deck = Deck(
            cards_by_fs={fs: [replace(c, positions=OLD_FINISHER_SLOTS)
                              if frozenset(c.positions) == wide else c for c in cards]
                         for fs, cards in full.cards_by_fs.items()},
            fs_ids=list(full.fs_ids))
        _OLD_BAND_DECKS[id(full)] = deck
    return deck


def ipl_keeper_deck(full: Deck) -> Deck:
    """`full` with each card's keeper eligibility as it was before A244 (`keeper_ipl`).

    Cached per deck object: the deck is loaded once at boot and never changed, and a copy
    costs about 3,300 `replace` calls."""
    deck = _IPL_KEEPER_DECKS.get(id(full))
    if deck is None or deck.fs_ids != full.fs_ids:
        deck = Deck(
            cards_by_fs={fs: [c if c.keeper_ipl is None
                              else replace(c, keeper_eligible=c.keeper_ipl)
                              for c in cards]
                         for fs, cards in full.cards_by_fs.items()},
            fs_ids=list(full.fs_ids))
        _IPL_KEEPER_DECKS.clear()
        _IPL_KEEPER_DECKS[id(full)] = deck
    return deck


# [A262] Nationality corrections made after days were played: person_id -> (the first day
# on which the correction applies, the `overseas` value his cards carried before it). A
# player's overseas flag decides which cards the overseas cap offers, so an old day's stored
# state would replay to a different twelve -- or not at all: measured for Kevon Cooper, 6
# of the 51 results on days that dealt his Rajasthan squads changed, 5 of them to a state
# that no longer replays. A day before the date keeps the old value. Set to the day after
# the change ships; move it if it ships later.
NATIONALITY_FIXES: dict[str, tuple[datetime.date, bool]] = {
    "557153ca": (datetime.date(2026, 11, 6), False),   # KK Cooper: India -> West Indies
}

_OLD_NATIONALITY_DECKS: dict[tuple, Deck] = {}


def nationality_deck(full: Deck, challenge_date) -> Deck:
    """`full` with every nationality correction not yet in force on `challenge_date`
    undone. Returns `full` itself when every correction applies, which is every day from
    the newest correction's date on."""
    old = {pid: was for pid, (since, was) in NATIONALITY_FIXES.items()
           if challenge_date < since}
    if not old:
        return full
    key = (id(full), frozenset(old.items()))
    deck = _OLD_NATIONALITY_DECKS.get(key)
    if deck is None or deck.fs_ids != full.fs_ids:
        deck = Deck(
            cards_by_fs={fs: [replace(c, overseas=old[c.person_id])
                              if c.person_id in old else c for c in cards]
                         for fs, cards in full.cards_by_fs.items()},
            fs_ids=list(full.fs_ids))
        _OLD_NATIONALITY_DECKS[key] = deck
    return deck


# [A259] The first day played with the two-level engine numbers. A day before it was scored
# with A160's numbers, and its page rebuilds the match from them, so it keeps them -- read from
# the frozen pin `tools.pin_engine_a160` wrote before the change, never from the database,
# which no longer knows them. Set to the day after the change ships; move it if it ships later.
ENGINE_TWO_LEVEL_FROM = datetime.date(2026, 11, 7)
ENGINE_A160_PIN = Path(__file__).resolve().parent.parent / "data" / "engine_a160.json.gz"


def _read_pin(path: Path) -> dict:
    """A frozen engine pin. Missing or unreadable is an ERROR, not an empty pin: an old day
    replayed on the new engine would quietly disagree with its stored score."""
    with gzip.open(path, "rt") as fh:
        doc = json.load(fh)
    if doc.get("format") != 1:
        raise RuntimeError(f"{path.name}: unknown format")
    return doc


@functools.lru_cache(maxsize=1)
def engine_a160() -> dict:
    """The frozen pre-A259 numbers."""
    return _read_pin(ENGINE_A160_PIN)


# [A267] The engine replays each season again (A160's rule), so a day played on A259's
# two-level numbers -- from ENGINE_TWO_LEVEL_FROM until A267 ships -- keeps them, from the
# pin `tools.pin_engine_a259` wrote before the change. Set to the day after A267 ships;
# move it if it ships later.
REPLAY_ENGINE_FROM = datetime.date(2026, 11, 8)
ENGINE_A259_PIN = Path(__file__).resolve().parent.parent / "data" / "engine_a259.json.gz"


@functools.lru_cache(maxsize=1)
def engine_a259() -> dict:
    """The frozen A259 numbers."""
    return _read_pin(ENGINE_A259_PIN)


_PINNED_DECKS: dict[tuple, Deck] = {}


def _pinned_deck(full: Deck, pin: dict, tag: str) -> Deck:
    """`full` with every card's four engine numbers read from `pin`. Cached per deck object
    and pin, as `ipl_keeper_deck` is."""
    key = (tag, id(full))
    deck = _PINNED_DECKS.get(key)
    if deck is None or deck.fs_ids != full.fs_ids:
        names = pin["fields"]

        def old(c):
            vals = pin["cards"].get(str(c.fs_id), {}).get(c.person_id)
            if vals is None:
                return c
            # a lean is a list in JSON and a tuple on the card, which is frozen and hashed
            return replace(c, **{n: tuple(v) if isinstance(v, list) else v
                                 for n, v in zip(names, vals)})

        deck = Deck(cards_by_fs={fs: [old(c) for c in cards]
                                 for fs, cards in full.cards_by_fs.items()},
                    fs_ids=list(full.fs_ids))
        for k in [k for k in _PINNED_DECKS if k[0] == tag]:
            del _PINNED_DECKS[k]
        _PINNED_DECKS[key] = deck
    return deck


def _pinned_model(model: Model, pin: dict) -> Model:
    old = {(d, int(y)): float(m) for d, y, m in pin["season_mean_scoring"]}
    return replace(model, season_mean_scoring=old)


def a160_deck(full: Deck) -> Deck:
    """`full` with every card's four engine numbers as they were before A259."""
    return _pinned_deck(full, engine_a160(), "a160")


def a160_model(model: Model) -> Model:
    """`model` with the pre-A259 season average an unrated batter is centred on."""
    return _pinned_model(model, engine_a160())


def a259_deck(full: Deck) -> Deck:
    """`full` with every card's four engine numbers as A259 had them (A267)."""
    return _pinned_deck(full, engine_a259(), "a259")


def a259_model(model: Model) -> Model:
    return _pinned_model(model, engine_a259())


# [A260, A261] The first day played with situations: the settling-in curve, every card's
# measured leans, and chasing intent. A day before it keeps the engine without them. Separate from A259's date
# so the two can ship on different days; set to the day after this ships.
SITUATIONS_FROM = datetime.date(2026, 11, 7)
SITUATION_FIELDS = ("phase_bat", "phase_bowl", "style_bat", "burn", "settle_offset",
                    "phase_wkt")
_PLAIN_DECKS: dict[int, Deck] = {}


def plain_deck(full: Deck) -> Deck:
    """`full` with no card carrying a situation lean (A260)."""
    deck = _PLAIN_DECKS.get(id(full))
    if deck is None or deck.fs_ids != full.fs_ids:
        none = dict.fromkeys(SITUATION_FIELDS)
        deck = Deck(cards_by_fs={fs: [replace(c, **none) for c in cards]
                                 for fs, cards in full.cards_by_fs.items()},
                    fs_ids=list(full.fs_ids))
        _PLAIN_DECKS.clear()
        _PLAIN_DECKS[id(full)] = deck
    return deck


# [A268] Batting leans re-centred on the balls faced at the card's own positions. A day played
# on A260's centring (from SITUATIONS_FROM until A268 ships) keeps it, from the pin
# `tools.pin_leans_a260` wrote before the change. Set to the day after A268 ships; move it
# if it ships later. Equal to SITUATIONS_FROM, so no day was played on A260's centring.
LEANS_CENTRED_FROM = datetime.date(2026, 11, 7)
LEANS_A260_PIN = Path(__file__).resolve().parent.parent / "data" / "leans_a260.json.gz"


@functools.lru_cache(maxsize=1)
def leans_a260() -> dict:
    """The frozen A260 batting leans."""
    return _read_pin(LEANS_A260_PIN)


def a260_leans_deck(full: Deck) -> Deck:
    """`full` with every card's batting leans as A260 centred them (A268)."""
    return _pinned_deck(full, leans_a260(), "leans_a260")


def plain_model(model: Model) -> Model:
    """`model` with no settling-in curve (A260) and no chasing intent (A261)."""
    return replace(model, settle={}, intent={})


def deck_for_day(full: Deck, fs_ids) -> Deck:
    """The day's deck: the given squads only, over the whole archive's cards.

    `cards_by_fs` is the FULL mapping deliberately. `run_draft` draws ids from `fs_ids` and
    then looks the squad up in `cards_by_fs`, so the fallback pool -- which names ids from
    outside the day -- would find nothing if this were narrowed too."""
    return Deck(cards_by_fs=full.cards_by_fs, fs_ids=list(fs_ids))


def player_seed(challenge_date, player: int | str) -> int:
    """This player's own sequence through the shared deck.

    Derived from the date and the player so it is reproducible: a reload deals the same
    order, and a stored result can be re-verified later from nothing but the row. Built
    through `random.Random(str)` rather than `hash()` for the reason `daily_seed` documents
    -- a salted hash would make two servers disagree about the same player's deal.

    `player` is an account id, or an `anon_key` for somebody playing signed out. The
    format string is unchanged from when it only ever took an account id, so every stored
    account state still decodes to the seed it was dealt under."""
    return random.Random(f"daily:{challenge_date}:{player}").getrandbits(31)


ANON_PREFIX = "anon:"
_ANON_ID_LEN = 32


def anon_key(device_id: str | None) -> str:
    """The player key for somebody playing signed out, from the random id their browser
    keeps. Refused unless it is exactly 32 lowercase hex characters.

    The prefix is what keeps the two kinds of player apart: an account id formats as
    digits only, so no anonymous key can ever produce an account's seed, and the other
    way round.

    Nothing about an anonymous player is stored until an account claims an attempt (A194),
    so this key protects no leaderboard on its own -- clearing the browser deals a new
    hand, which is why an unclaimed anonymous result is never ranked. The format check exists so an arbitrary header cannot become part of a
    seed string."""
    if (not device_id or len(device_id) != _ANON_ID_LEN
            or any(c not in "0123456789abcdef" for c in device_id)):
        raise DailyError("a signed-out daily needs a valid device id")
    return ANON_PREFIX + device_id


def is_anonymous(player: int | str) -> bool:
    return isinstance(player, str) and player.startswith(ANON_PREFIX)


def replay_day(full: Deck, challenge_date, player: int | str, deck_fs_ids,
               moves, unique_deals: bool = False) -> sess.Session:
    """One player's draft for one day, rebuilt from scratch (SPEC 11.3).

    The fallback pool is the whole archive, and it is what stops a one-shot challenge being
    lost to a dead end: measured on the real deck through `run_draft`, a restricted sixteen
    strands a careless drafter 3.2% of the time against 0% on the full deck, and the
    top-up takes that back to ~0% while firing on about 15 picks in 6,000. `Result.widened`
    counts it, so a day whose deck cannot serve its own drafters is visible rather than
    quietly papered over."""
    if challenge_date < KEEPER_TRADE_FROM:
        full = ipl_keeper_deck(full)
    full = nationality_deck(full, challenge_date)
    if challenge_date < BANDS_FROM:
        full = old_band_deck(full)
    return sess.replay(
        deck_for_day(full, deck_fs_ids),
        player_seed(challenge_date, player),
        moves,
        rerolls_allowed=DAILY_REROLLS,
        fallback_fs_ids=tuple(full.fs_ids),
        unique_deals=unique_deals,
        # [A157] The finished twelve may be rearranged before it is played: the order is
        # skill applied to what was dealt, exactly as repositioning mid-draft already is.
        allow_arrange=True,
    )


def build_day(full: Deck, challenge_date) -> list[int]:
    """The sixteen squads everybody plays today, from the date alone."""
    return choose_deck(random.Random(daily_seed(challenge_date)), full.fs_ids,
                       DAILY_DECK_SIZE)


# --- playing a day ------------------------------------------------------------------------

def _average_attack(model: Model) -> list[Player]:
    """Five league-average bowlers -- every delta zero, the same synthetic side
    `game --validate` uses to show the tilt is the identity.

    A chase's target has to be player-independent or it is not the same target for
    everybody, which is the entire basis on which two chases are compared. So the
    opposition bats against this rather than against anyone's real attack."""
    return [Player(f"bowler {i}", 0.0, 0.0) for i in range(5)]


def side_for_fs(deck: Deck, fs_id: int) -> Side | None:
    """The best legal eleven a franchise-season could field, or None if it cannot field one
    -- a property of the squad, exactly as `historical_sides` treats it, and the reason day
    generation has to be able to reject a squad and draw another."""
    from game.__main__ import opposition_twelve, viable
    from game.season import _abbrev

    squad = list(deck.cards_by_fs.get(fs_id, ()))
    if len(squad) < 11 or not viable(squad):
        return None
    xi, impact = opposition_twelve(squad)
    if len(xi) != 11:
        return None
    card = squad[0]
    return Side(name=f"{card.franchise} {card.season_year}",
                short=_abbrev(card.franchise, card.season_year), xi=xi, impact=impact,
                franchise=card.franchise, year=card.season_year)


def opposition_total(model: Model, side: Side, rng: random.Random) -> Innings:
    """What this side posts against a league-average attack. Played ONCE, when the day is
    created; only the total survives into the stored scenario."""
    from game.__main__ import lineup
    return play_innings(model, lineup(list(side.xi), model), _average_attack(model), rng)


def with_bowling_depth(side: Side) -> Side:
    """The side that actually takes the field, with the Impact Player locked in where the
    eleven alone cannot field five bowlers.

    Only used on the pre-A134 path now: a day whose Impact Player really plays gets the
    same floor from `game.season.play` itself, applied at the right MOMENT rather than
    permanently -- forced before innings 1 for whoever bowls it, and at the break for the
    other side. Substituting him in up front, as this does, would also rewrite the batting
    order for an innings that has not been bowled in yet.

    A twelve is legal with five bowling options across all TWELVE (`order_errors` counts
    them there, not over the eleven), so a perfectly legal eleven can hold four and rely on
    the Impact Player for the fifth. `attack()` then returns four, five bowlers' worth of
    overs runs out around the seventeenth, and `choose_bowler` raises on an empty sequence
    -- a 500 on somebody's single attempt of the day, and one this only became likely
    enough to hit because every kind generated today makes the player bowl. It was
    reachable on a defence before that and simply never came up.

    `game.season` settled this already (A78): where the eleven falls short the Impact
    Player bowls, full stop -- not a situational call. Reused rather than reimplemented,
    because a second copy of a legality floor is a second place for it to drift."""
    from game.season import _apply_bowling_impact, _bowling_depth_shortfall

    forced = _bowling_depth_shortfall(side)
    if forced is None:
        return side
    return replace(side, xi=_apply_bowling_impact(list(side.xi), forced, side.impact))


def play_day(model: Model, scenario: Scenario, mine: Side, opposition: Side | None,
             rng: random.Random) -> tuple[Innings, Innings | None, list]:
    """The player's own innings, the opposition's where one is really played, and any
    super overs a level finish went to.

    The super overs are for SHOWING and never for scoring, which is the same separation
    `DayPlay` exists to keep. A day's objective is a margin -- win by more than N, chase
    with N in hand -- and a match that finished level has a margin of zero however the
    super over went, so nothing here can change what a stored day was marked. They are
    carried out of this function only so a scorecard can show what actually happened.

    Every kind generated today is a FULL MATCH: the opposition bats against the player's
    own five bowlers and the player bats against the opposition's real attack, so both
    halves of a drafted twelve are on the field. Which innings comes first is the kind's
    (`player_bats_first`), and nothing here branches on a kind name.

    A LEGACY chase returns `(mine, None)`: its target was fixed when the day was created,
    so the opposition is not replayed per player and nobody bowls at them. That path is
    left byte-for-byte as it was -- including the order in which it draws from `rng` --
    because a stored day has to replay exactly as it was scored."""
    from game.__main__ import attack, lineup
    from game.season import play

    if scenario.impact_plays:
        if opposition is None:
            raise ValueError("a full match is decided by both sides; it needs the opposition")
        # `game.season.play` IS this match: two real elevens, the side batting first as
        # `home`, the Impact Player decided at the break for both sides off the real first
        # innings, and the bowling-depth floor forced for whoever bowls innings 1. Called
        # rather than copied -- a second implementation of the Impact rule would be a
        # second place for A78 to drift, which is the argument A123 already made about
        # the step ladder.
        home, away = ((mine, opposition) if scenario.player_bats_first
                      else (opposition, mine))
        result = play(model, home, away, rng)
        first, second = result.home_innings, result.away_innings
        mine_inn, theirs = ((first, second) if scenario.player_bats_first
                            else (second, first))
        return mine_inn, theirs, list(result.super_overs)

    # Everything below is the pre-A134 path, kept because a day generated under it must go
    # on replaying under it. The Impact Player is a scorecard TAG here and is never
    # substituted in -- `lineup`'s own docstring says it "changes no arithmetic" -- so the
    # only thing that can put him on the field is the bowling-depth floor.
    mine = with_bowling_depth(mine)
    my_batting = lineup(list(mine.xi), model, mine.impact)
    if scenario.spec.fixed_target:
        return play_innings(model, my_batting, _average_attack(model), rng,
                            target=scenario.target), None, []

    if opposition is None:
        raise ValueError("a full match is decided by both sides; it needs the opposition")
    opposition = with_bowling_depth(opposition)
    their_batting = lineup(list(opposition.xi), model, opposition.impact)
    my_attack = attack(list(mine.xi), model, mine.impact)
    # The one thing a legacy DEFEND_BY still does differently: its own first innings faced
    # the synthetic five. Reading that off the scenario rather than the kind keeps the old
    # day scoring as it always did without a special case here.
    their_attack = (attack(list(opposition.xi), model, opposition.impact)
                    if scenario.opposition_bowls else _average_attack(model))

    if scenario.player_bats_first:
        first = play_innings(model, my_batting, their_attack, rng)
        reply = play_innings(model, their_batting, my_attack, rng, target=first.runs)
        return first, reply, []

    theirs = play_innings(model, their_batting, my_attack, rng)
    return (play_innings(model, my_batting, their_attack, rng, target=theirs.runs),
            theirs, [])


@dataclass
class DayPlay:
    """A finished daily, in the two shapes it is needed in: SCORED, and SHOWN.

    They are not the same thing and keeping them apart is the point of this class. A chase
    is scored with no opposition innings at all (`evaluate(theirs=None)`) because nobody
    bowled at them -- the target was fixed when the day was created. But the same match
    still has to be WATCHED and read as a scorecard, which needs two innings. So the
    opposition's is derived here for display and never handed to the evaluator: doing that
    would award a four-wicket haul for balls the player never bowled, which is A101's
    mistake in a place where it would look entirely reasonable."""

    outcome: Outcome
    first: Innings
    second: Innings
    first_label: str
    second_label: str
    # Whether each innings was bowled by REAL, named players. Decided HERE, where the two
    # innings are actually constructed and which attack bowled each is known for certain,
    # rather than re-derived from the kind by whoever renders a scorecard -- a synthetic
    # league-average five has no people in it, and putting "bowler 3" on a card credits a
    # wicket to somebody who does not exist.
    first_real_bowling: bool = True
    second_real_bowling: bool = True
    # Carried so a caller never has to ask the kind again which side is the player's.
    player_bats_first: bool = False
    # Empty unless the match finished level. Shown, never scored -- `outcome` above was
    # marked on the two match innings alone (see `score_day`).
    super_overs: list = field(default_factory=list)


# [A203] The first day played with the engine's new bowling order. A day before it was
# scored under the old order, and its page rebuilds the match to show it -- so it keeps the
# old order, and its scorecard stays the one its recorded result came from. Today's day
# (when A203 shipped) stays old too, so one day's leaderboard is never two engines.
BOWLING_ORDER_FROM = datetime.date(2026, 10, 22)
# [A208] Likewise for who bats and where. Set to the day after the change ships.
BATTING_ORDER_FROM = datetime.date(2026, 10, 23)
# [A239] Likewise for the sixth bowler. Set to the day after the change ships.
SIXTH_BOWLER_FROM = datetime.date(2026, 10, 30)
# [A267] The first day played with match conditions shared by both innings. A day before it
# draws none -- the draw would shift every random number after it -- so it replays exactly.
# Set to the day after A267 ships; move it if it ships later.
CONDITIONS_FROM = datetime.date(2026, 11, 8)
# [A276] The first day whose bowlers are rotated by phase and style (spin through the
# middle, pace at either end). A day before it rotates by workload alone, drawing nothing,
# so it replays exactly. Set to the day after A276 ships; move it if it ships later.
ROTATION_FROM = datetime.date(2026, 11, 12)


def play_and_score(full: Deck, model: Model, day: "Day", player: int | str,
                   state: str) -> DayPlay:
    """Rebuild one player's finished daily from what is stored -- the day, the player and
    their state -- and both play it and mark it.

    Nothing about the result is persisted beyond the state and the numbers the leaderboard
    ranks on (A19): the match is a pure function of those three, so a page reload re-derives
    exactly the same innings rather than reading a stored copy that could drift from the
    scoring beside it -- which is why a day keeps the engine it was scored with (A203)."""
    from game.__main__ import five_man_attack, old_batting_order, old_bowling_order
    from game.season import no_rescue
    from game.simulator import no_conditions, phase_blind_rotation

    # [A262] Before `side_for_fs` reads it: an opposition eleven obeys the overseas cap too.
    full = nationality_deck(full, day.challenge_date)
    if day.challenge_date < SITUATIONS_FROM:
        full, model = plain_deck(full), plain_model(model)
    elif day.challenge_date < LEANS_CENTRED_FROM:
        full = a260_leans_deck(full)
    if day.challenge_date < ENGINE_TWO_LEVEL_FROM:
        full, model = a160_deck(full), a160_model(model)
    elif day.challenge_date < REPLAY_ENGINE_FROM:
        full, model = a259_deck(full), a259_model(model)
    with (old_bowling_order(day.challenge_date < BOWLING_ORDER_FROM),
          old_batting_order(day.challenge_date < BATTING_ORDER_FROM),
          five_man_attack(day.challenge_date < SIXTH_BOWLER_FROM),
          no_conditions(day.challenge_date < CONDITIONS_FROM),
          phase_blind_rotation(day.challenge_date < ROTATION_FROM),
          no_rescue(day.challenge_date < RESCUE_FROM)):
        return _play_and_score(full, model, day, player, state)


def _play_and_score(full: Deck, model: Model, day: "Day", player: int | str,
                    state: str) -> DayPlay:
    seed, moves = decode_own_state(state, day.challenge_date, player)
    # Through `replay_day`, the one place a day's replay rules live, so a finished
    # arrangement is honoured identically when the draft is shown, marked and played.
    session = replay_day(full, day.challenge_date, player, day.deck_fs_ids, moves,
                         unique_deals=day.scenario.deal_unique)
    if session.deal is not None:
        raise DailyError("this draft is not finished")

    mine = Side(name="You", short="YOU", xi=list(session.order),
                impact=session.impact, you=True)
    opposition = side_for_fs(full, day.scenario.opposition_fs_id)
    rng = match_rng(day, player, session.order, session.impact)

    sc = day.scenario
    if sc.spec.fixed_target:
        # A LEGACY chase. The opposition's innings is re-derived from the DAY's own seed --
        # the same call `_generate_day` made to fix the target -- so every player watches
        # the identical first innings and the total on screen is the one they are chasing.
        # It is shown and never scored: handing it to the evaluator would award a bowling
        # bonus for balls the player never bowled.
        their_innings = opposition_total(
            model, opposition, random.Random(daily_seed(day.challenge_date)))
        outcome, my_innings, _none, _sos = score_day(model, sc, mine, None, rng)
        return DayPlay(outcome, their_innings, my_innings, opposition.name, "You",
                       first_real_bowling=False, second_real_bowling=False)

    outcome, my_innings, their_innings, super_overs = score_day(
        model, sc, mine, opposition, rng)
    if sc.player_bats_first:
        return DayPlay(outcome, my_innings, their_innings, "You", opposition.name,
                       first_real_bowling=sc.opposition_bowls, second_real_bowling=True,
                       player_bats_first=True, super_overs=super_overs)
    return DayPlay(outcome, their_innings, my_innings, opposition.name, "You",
                   first_real_bowling=True, second_real_bowling=sc.opposition_bowls,
                   super_overs=super_overs)


def team_key(order, impact) -> str:
    """A stable identity for a drafted twelve: who, in what order, and who is the Impact
    Player. Keyed on `person_id` and never on a name, per this project's standing rule --
    two drafted seasons can legitimately share a registry name.

    The ORDER is part of it because the order is a choice. Two players who arrange the same
    eleven differently have made different decisions and should get different matches."""
    return "|".join(c.person_id for c in order) + "||" + (impact.person_id if impact else "-")


def match_rng(day: "Day", player: int | str, order, impact) -> random.Random:
    """The dice for one attempt.

    From version 2 the seed is the DAY and the TWELVE, so the result is a function of the
    choices somebody made rather than of which account they happen to hold -- and two
    players who draft the same twelve get the same match, which is what makes a shared
    daily comparable at all.

    **Measured, because the old rule looked harmless and was not.** Seeding from the date
    and account id meant the draft fed nothing into the dice: one identical twelve, one
    day, forty different account seeds returned margins from -5 to +96 and met the
    objective 17 times in 40. Who you signed up as moved the result more than which
    players you picked, and re-drafting could not escape a bad stream -- across fifteen
    completely different twelves on one real account's seed, every margin landed between
    -6 and +3.

    Older days keep the old seed, because their stored result was scored under it and a
    stored day must go on replaying the way it was played."""
    if day.scenario.team_seeded_match:
        return random.Random(f"daily-match:{day.challenge_date}:{team_key(order, impact)}")
    return random.Random(f"daily-match:{day.challenge_date}:{player}")


def score_day(model: Model, scenario: Scenario, mine: Side, opposition: Side | None,
              rng: random.Random) -> tuple[Outcome, Innings, Innings | None, list]:
    """Play it and mark it in one call, so the two can never end up done against different
    innings -- the shape A116 had to repair once already, where a card and the scorecard
    beside it were computed from different bases.

    `evaluate` is handed the two match innings and NOT the super overs, deliberately: the
    objective is a margin, and a super over does not move one."""
    my_innings, their_innings, super_overs = play_day(model, scenario, mine, opposition, rng)
    return (evaluate(scenario, my_innings, their_innings),
            my_innings, their_innings, super_overs)


# `bonuses_on_offer` is re-exported from `game.scenarios` rather than reimplemented here.
# It used to be a hand-written `if kind == DEFEND_BY` branch, which was right for three
# kinds and would have gone quietly stale on the fourth -- availability is now derived
# from which innings each bonus reads, beside the bonuses themselves.


# --- streaks ------------------------------------------------------------------------------

def streaks(played: list, today) -> tuple[int, int]:
    """(current, longest) run of consecutive days played, from the dates alone.

    Computed in Python rather than as a gaps-and-islands query, for the usual reason: this
    is a rule about evidence, and a rule is worth being able to test without a database.
    The data is tiny — one row per day per account — so there is nothing to gain by pushing
    it into SQL.

    **A streak is not broken until a day has actually been MISSED, which is the rule the
    whole feature turns on.** Playing yesterday and not yet today leaves it alive: nothing
    has been lost, it simply has not been extended, and today is still there to be played.
    Counting only runs that reach today would report a broken streak to somebody at
    breakfast and then an intact one after they played, which is both wrong and the exact
    moment the streak is supposed to be doing its work.

    So the current run is counted back from TODAY if today has been played, and from
    YESTERDAY otherwise. Anything older than that is a genuinely missed day and ends it.
    """
    import datetime

    days = sorted(set(played))
    if not days:
        return 0, 0

    longest = run = 1
    for prev, day in zip(days, days[1:]):
        run = run + 1 if (day - prev).days == 1 else 1
        longest = max(longest, run)

    one_day = datetime.timedelta(days=1)
    last = days[-1]
    if last != today and last != today - one_day:
        return 0, longest          # the most recent play is older than yesterday

    current = 1
    for prev, day in zip(reversed(days[:-1]), reversed(days[1:])):
        if (day - prev).days != 1:
            break
        current += 1
    return current, longest


def played_dates(conn, account_id: int) -> list:
    """Every day this account has finished, oldest first. One small column -- the whole
    point of computing the streak in Python is that this is all it needs."""
    return [r[0] for r in conn.execute(
        "select challenge_date from daily_results where account_id = %s "
        "order by challenge_date", (account_id,)).fetchall()]


# --- the shareable result ------------------------------------------------------------------

# Where a shared line points people. Not derived from the request's own Host header: a
# result pasted into a chat has to work for whoever reads it, and a link built from
# whatever host the submitter happened to use would carry a preview deployment's URL into
# other people's messages.
SHARE_URL = f"{SITE_ORIGIN}/daily"


def share_text(day: "Day", result: dict, rank: int | None = None,
               players: int | None = None, streak: int = 0) -> str:
    """The one-tap line a player posts somewhere, and the rule that shapes it is that it
    must be SPOILER-FREE.

    It carries the challenge, whether they beat it and by how much -- and never a single
    player they picked. Naming the twelve would ruin the day for whoever reads it, which
    is the opposite of what sharing is for: everybody gets the same deal, so a reader can
    go and answer the same question rather than being told the answer. Wordle's grid is
    the same trick -- the pattern, never the word.

    Built here rather than in the page for the reason `Scenario.describe` is: this is
    wording that has to agree with the scoring, and a second copy in JavaScript would be a
    second place for "7 wickets in hand" and "14 short" to drift from what actually
    happened."""
    from game.scenarios import BONUS_LABELS

    sc = day.scenario
    lines = [f"{SITE_NAME} · Daily · {day.challenge_date.day} {day.challenge_date:%b}"]

    stage = sc.stage if sc.stage.startswith("Qualifier") else f"the {sc.stage}"
    lines.append(f"{sc.short()} · {sc.opposition_name} · {stage}")

    lines.append(("✅ " if result["objective_met"] else "❌ ")
                 + outcome_words(sc, result["objective_met"], result["margin"]))
    for b in result.get("bonuses") or []:
        lines.append(f"⭐ {BONUS_LABELS.get(b, b)}")
    if rank is not None and players:
        lines.append(f"#{rank} of {players} today")
    # Only from two days up: "1 day streak" says nothing a reader cannot already see from
    # the line above it, and every first-time player would post one.
    if streak >= 2:
        lines.append(f"🔥 {streak}-day streak")
    lines.append(SHARE_URL)
    return "\n".join(lines)


def outcome_words(scenario: Scenario, met: bool, margin: int) -> str:
    """How an attempt went, in words, measured against what the day ASKED. One copy, used
    by the share line, the result screen and every leaderboard row, because this is
    wording that has to agree with the scoring.

    The requirement matters as much as the margin. On two of the three units a missed
    objective can carry a perfectly good margin -- a chase completed with too few wickets
    in hand, or too slowly -- and the margin alone then reads as success: this used to say
    "chased with 1.0 overs to spare" for a chase that took 19 overs on a day that allowed
    17. So a miss of that kind names the requirement it missed.

    A failed chase reports how close it came: its margin is negative for exactly that
    reason (game/scenarios.py has the why)."""
    unit = scenario.margin_unit
    if unit == "runs":
        if margin == 0:
            return "tied"
        if margin < 0:
            return f"lost by {-margin} runs"
        if met or scenario.runs_required is None:
            return f"won by {margin} runs"
        return f"won by {margin} runs, not the {scenario.runs_required + 1}+ needed"
    if margin < 0:
        return f"fell {-margin} short"
    if unit == "balls":
        used = overs_words(BALLS_PER_INNINGS - margin)
        if met or scenario.overs_required is None:
            return f"chased in {used} overs"
        return f"chased in {used} overs, over the {scenario.overs_required} allowed"
    hand = f"{margin} wicket{'' if margin == 1 else 's'} in hand"
    if met or scenario.wickets_required is None:
        return f"chased, {hand}"
    return f"chased, but only {hand} of the {scenario.wickets_required} needed"


# --- the day, in the database ---------------------------------------------------------------

class DailyError(ValueError):
    """A daily request that cannot be honoured -- refused with a 4xx, never a 500."""


@dataclass
class Day:
    challenge_date: object
    seed: int
    scenario: Scenario
    deck_fs_ids: list[int]
    opposition_wickets: int = 0


def _scenario_row(sc: Scenario, opposition_wickets: int) -> str:
    return json.dumps({
        "opposition_fs_id": sc.opposition_fs_id, "opposition_name": sc.opposition_name,
        "stage": sc.stage, "target": sc.target,
        "wickets_required": sc.wickets_required, "runs_required": sc.runs_required,
        "overs_required": sc.overs_required, "bonus": sc.bonus,
        "rules": sc.rules,
        "opposition_wickets": opposition_wickets,
    })


def _rules_of(row: dict) -> int:
    """Which rules a stored day was generated under.

    Reads the recorded version, and falls back to the pair of booleans that recorded the
    same thing before there was a version. Those rows are real -- four days were stored
    that way -- so this is a live migration path rather than a defensive branch, and it
    needs no data migration: the booleans already say exactly what version 1 means."""
    if row.get("rules") is not None:
        return int(row["rules"])
    if row.get("deal_unique") and row.get("impact_plays"):
        return RULES_FULL_MATCH
    return RULES_LEGACY


def _scenario_from_row(kind: str, row: dict) -> Scenario:
    return Scenario(kind, row["opposition_fs_id"], row["opposition_name"], row["stage"],
                    target=row.get("target"),
                    wickets_required=row.get("wickets_required"),
                    runs_required=row.get("runs_required"),
                    overs_required=row.get("overs_required"),
                    bonus=row.get("bonus"), rules=_rules_of(row))


def _generate_day(full: Deck, model: Model, challenge_date):
    """Today's scenario and deck, from the date alone.

    The opposition is drawn from the day's own deck rather than the whole archive, so the
    squads you are dealt and the side you are up against come from one coherent pool -- and
    it is redrawn until one can actually field a legal eleven, which `side_for_fs` decides
    and which is a property of the squad rather than a failure here.

    Nothing is simulated here any more. A live kind has no target to fix in advance -- the
    opposition makes whatever the player's own bowlers allow them -- so the day is decided
    from the date alone. `model` is kept in the signature because `ensure_day` has it and
    a future kind may want it, and because the legacy path below still reads one."""
    rng = random.Random(daily_seed(challenge_date))
    deck_fs_ids = choose_deck(rng, full.fs_ids, DAILY_DECK_SIZE)
    for fs_id in rng.sample(deck_fs_ids, len(deck_fs_ids)):
        side = side_for_fs(full, fs_id)
        if side is None:
            continue
        sc = generate(rng, fs_id, side.name, challenge_date)
        return Day(challenge_date, daily_seed(challenge_date), sc, deck_fs_ids)
    raise DailyError("no squad in today's deck can field a legal eleven")


def ensure_day(conn, challenge_date, full: Deck, model: Model) -> Day:
    """Today's challenge, created on first sight and read from then on.

    `on conflict do nothing` then re-select, rather than a check-then-insert: two players
    arriving in the same second would otherwise both generate a day and one would overwrite
    the other's -- and since a leaderboard is keyed to the stored scenario, the loser's
    result would be marked against a challenge nobody else played."""
    row = conn.execute(
        "select seed, scenario_kind, scenario, deck_fs_ids from daily_challenges "
        "where challenge_date = %s", (challenge_date,)).fetchone()
    if row is None:
        day = _generate_day(full, model, challenge_date)
        conn.execute(
            """
            insert into daily_challenges
                   (challenge_date, seed, scenario_kind, scenario, deck_fs_ids)
            values (%s, %s, %s, %s, %s)
            on conflict (challenge_date) do nothing
            """,
            (challenge_date, day.seed, day.scenario.kind,
             _scenario_row(day.scenario, day.opposition_wickets),
             json.dumps(day.deck_fs_ids)))
        row = conn.execute(
            "select seed, scenario_kind, scenario, deck_fs_ids from daily_challenges "
            "where challenge_date = %s", (challenge_date,)).fetchone()
    seed, kind, scenario, deck_fs_ids = row
    return Day(challenge_date, seed, _scenario_from_row(kind, scenario),
               list(deck_fs_ids), scenario.get("opposition_wickets", 0))


# --- submitting a result, and the board -------------------------------------------------

def decode_own_state(state: str, challenge_date, player: int | str):
    """Decode a submitted state, refusing one whose seed this player was never dealt.

    Lifted out of `submit` so it can be tested without a database, because it is the one
    integrity rule specific to a daily: elsewhere the seed IS the player's (they asked for
    a draft and got one), but here it is derived from the date and the player. A state
    carrying any other seed describes a deal nobody offered -- without this check a player
    could shop for a favourable draw by editing a single number, and every other check in
    `submit` would happily pass, because the resulting draft is perfectly legal. It is just
    not theirs."""
    seed, moves = sess.decode(state)
    if seed != player_seed(challenge_date, player):
        raise DailyError("this is not today's deal for this player")
    return seed, moves


def mark(full: Deck, model: Model, day: "Day", player: int | str,
         state: str) -> Outcome:
    """Verify a finished attempt and score it, writing nothing.

    What `submit` records, and all an anonymous player ever gets: the same three checks
    (their own deal, a finished draft, a legal twelve) and the same scoring, so an unranked
    result can never be computed differently from a ranked one."""
    seed, moves = decode_own_state(state, day.challenge_date, player)
    # Through `replay_day`, the one place a day's replay rules live, so a finished
    # arrangement is honoured identically when the draft is shown, marked and played.
    session = replay_day(full, day.challenge_date, player, day.deck_fs_ids, moves,
                         unique_deals=day.scenario.deal_unique)
    if session.deal is not None:
        raise DailyError("this draft is not finished")
    if session.errors:
        raise DailyError(f"this twelve is not legal: {'; '.join(session.errors)}")
    return play_and_score(full, model, day, player, state).outcome


def submit(conn, challenge_date, account_id: int, state: str,
           full: Deck, model: Model, dealt_as: str | None = None) -> tuple[Outcome, bool]:
    """Mark one player's attempt and record it. Returns (outcome, was_new).

    The client sends only a STATE -- never a score. Everything below is recomputed here, so
    a fabricated submission either fails to replay or replays into a real, played result
    (A102's own argument for why the save routes need no signature).

    Three things are verified rather than trusted, and the first is specific to a daily:
    the state's SEED is not the player's to choose. It is derived from the date and the
    account, so a state carrying any other seed is a deal this player was never offered --
    without this check somebody could shop for a favourable draw by editing one number.

    Accounts only: an anonymous key would reach the insert below with a string where an
    account id belongs, and an anonymous result is never recorded.

    `dealt_as` is the CLAIM path: somebody played today signed out and then signed in, and
    their attempt is recorded against the account instead of being played again. The state
    is then checked against the anonymous key it was drafted under, not the account's seed,
    and that key is stored so the row can be replayed. One browser's attempt can be claimed
    by one account only (migration 047's unique index).
    """
    if is_anonymous(account_id):
        raise DailyError("a signed-out attempt is never recorded")
    if dealt_as is not None and not is_anonymous(dealt_as):
        raise DailyError("only a signed-out attempt can be claimed")
    day = ensure_day(conn, challenge_date, full, model)
    outcome = mark(full, model, day, dealt_as or account_id, state)

    written = conn.execute(
        """
        insert into daily_results (challenge_date, account_id, state, objective_met,
                                   margin, bonus_points, bonuses, dealt_as)
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        on conflict do nothing
        returning 1
        """,
        (challenge_date, account_id, state, outcome.objective_met, outcome.margin,
         outcome.bonus_points, json.dumps(list(outcome.bonuses_met)), dealt_as)).fetchone()
    # `on conflict do nothing` without a target also swallows the claim index. Telling the
    # two apart: an account that already has its row simply played first; one that does
    # not was refused because another account already took this browser's attempt.
    if written is None and dealt_as is not None and result_for(
            conn, challenge_date, account_id) is None:
        raise DailyError("this attempt has already been claimed by another account")
    return outcome, written is not None


def reset_attempt(conn, challenge_date, account_id: int) -> bool:
    """Discard ONE account's own attempt at one day. Returns whether there was one.

    The deletion is self-scoped BY CONSTRUCTION: `account_id` is the caller's own, taken
    from their session and never from anything they send, so this statement cannot reach
    another player's row whatever the route above it gets wrong. Who is allowed to call it
    at all is a separate question, answered in `web/app.py` -- and keeping the two apart is
    the point, because it means a mistake in the privilege check costs somebody their own
    attempt rather than costing everybody theirs.

    The CHALLENGE is deliberately untouched. Deleting that would cascade into every other
    player's result for the day, and there is nothing to regenerate: the scenario records
    the rules it was made under, so replaying the same day is replaying the same question.
    """
    return conn.execute(
        "delete from daily_results where challenge_date = %s and account_id = %s "
        "returning 1", (challenge_date, account_id)).fetchone() is not None


# The board's order, written once. `game.scenarios.rank_key` is the same rule in Python,
# and the two must not drift -- a leaderboard that disagrees with the score it showed you
# is worse than no leaderboard, so the SQL is kept adjacent to the function it mirrors and
# a test asserts they agree on real rows.
_BOARD_ORDER = "objective_met desc, margin desc, bonus_points desc, completed_at asc"


def leaderboard(conn, challenge_date, limit: int = 50, only: set[int] | None = None) -> list[dict]:
    """Today's board, best first. `completed_at` breaks a full tie so the order is total
    and stable -- without it two identical scores could swap places between requests, which
    reads as the board being wrong. `only` [A344] keeps just those accounts (a Following
    board); the order is the same, so their ranks are among themselves."""
    rows = conn.execute(
        f"""
        select a.username, r.objective_met, r.margin, r.bonus_points, r.bonuses,
               a.kit_name, a.kit_monogram, a.kit_colour
          from daily_results r join accounts a using (account_id)
         where r.challenge_date = %s
           and (%s::int[] is null or r.account_id = any(%s::int[]))
         order by {_BOARD_ORDER}
         limit %s
        """, (challenge_date, sorted(only) if only is not None else None,
              sorted(only) if only is not None else None, limit)).fetchall()
    return [{"username": u, "objective_met": met, "margin": m,
             "bonus_points": bp, "bonuses": list(bs or []),
             "kit": {"name": kn, "monogram": km, "colour": kc} if kn is not None else None}
            for u, met, m, bp, bs, kn, km, kc in rows]


def rank_of(conn, challenge_date, account_id: int) -> int | None:
    """Where this player stands today, or None if they have not played.

    Counted with the same ordering the board uses rather than by scanning it, so a player
    outside the top `limit` still gets a true position."""
    row = conn.execute(
        f"""
        select pos from (
            select account_id, row_number() over (order by {_BOARD_ORDER}) as pos
              from daily_results where challenge_date = %s
        ) ranked where account_id = %s
        """, (challenge_date, account_id)).fetchone()
    return row[0] if row else None


def would_rank(conn, challenge_date, outcome: Outcome) -> int:
    """Where an UNRECORDED result would stand on today's board -- what an anonymous player
    is shown in place of a real rank.

    It counts every recorded row that ranks at or above this one, plus one. "At or above"
    because a tie on all three scoring columns falls to `completed_at`, and a result that
    was never recorded is, by definition, later than every result that was. The row
    comparison is `_BOARD_ORDER` over the same three columns, and a test checks it against
    `rank_key` on real rows."""
    return conn.execute(
        """
        select count(*) from daily_results
         where challenge_date = %s
           and (objective_met, margin, bonus_points) >= (%s, %s, %s)
        """,
        (challenge_date, outcome.objective_met, outcome.margin,
         outcome.bonus_points)).fetchone()[0] + 1


def players_today(conn, challenge_date) -> int:
    """How many have finished today -- the denominator in "#3 of 12", which is what makes
    a rank mean anything to somebody reading it in a chat."""
    return conn.execute(
        "select count(*) from daily_results where challenge_date = %s",
        (challenge_date,)).fetchone()[0]


def result_for(conn, challenge_date, account_id: int) -> dict | None:
    """This player's own recorded attempt, if they have made one -- what the page shows
    instead of a draft once the day is spent."""
    row = conn.execute(
        "select state, objective_met, margin, bonus_points, bonuses, dealt_as "
        "from daily_results where challenge_date = %s and account_id = %s",
        (challenge_date, account_id)).fetchone()
    if row is None:
        return None
    state, met, margin, bonus, bonuses, dealt_as = row
    return {"state": state, "objective_met": met, "margin": margin,
            "bonus_points": bonus, "bonuses": list(bonuses or []), "dealt_as": dealt_as}
