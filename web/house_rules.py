"""House rules for Pro auction rooms, stage A [A331] and stage B [A334].

The host of a Pro room may change a few rules in the lobby, each from a fixed list, so
every combination offered is one that has been thought through. Stage A changes nothing a
player is worth -- clocks, trades, and in a mega auction how many players a team keeps and
how many Right to Match cards it holds -- so the computer teams need no recalibration.

**Stored are only the rules the host changed** (`rooms.rules`, migration 063). Every other
rule is the standard one, so a room with no house rules plays exactly as before, and
`value` is the ONE place a room's rule is read: the replay, the clocks and the routes all ask
it, never the constants directly.

Locked when the auction starts. Not offered in a mini auction beyond its clocks: the mini
auction is the real retained squads and purses, and trades and retentions do not exist there.

**Stage B [A334] changes the money and the squads -- purse, squad size, overseas places --
and only in the combinations `tools.auction_calibration --economy` measured to work:** no
team ever left stuck or without a legal twelve under any of four simulated humans, and in a
mega auction a fill round of about two players or fewer. `economy_refusal` is that list.
"""

from __future__ import annotations

from dataclasses import dataclass

from game import auction as au

AUCTION_GAMES = ("auction", "mega", "mini")


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    choices: tuple[int, ...]
    default: int
    games: tuple[str, ...]          # the auction games it applies to
    unit: str = ""


# The standard value of each rule is the constant it stands in for (web/room_auction.py,
# game/auction.py), so changing a constant there changes the default here too.
def _rules() -> tuple[Rule, ...]:
    from web import room_auction as ra
    return (
        Rule("lot_seconds", "Lot clock", (10, 15, 20, 30), ra.LOT_SECONDS, AUCTION_GAMES, "s"),
        # Never under 8: a bid from India takes a round trip plus the grace before it lands
        # (A146, A158), so a shorter window hammers lots on bids already sent.
        Rule("bid_window", "Time to answer a bid", (8, 10, 15), ra.BID_WINDOW, AUCTION_GAMES, "s"),
        Rule("fill_seconds", "Fill-round pick", (10, 20, 30), ra.FILL_SECONDS, AUCTION_GAMES, "s"),
        Rule("twelve_seconds", "Choosing your twelve", (90, 150, 240), ra.TWELVE_SECONDS,
             AUCTION_GAMES, "s"),
        # House rules are a Pro room's, and a Pro room already gives three trades (A311).
        Rule("trades", "Trades per team", (1, 2, 3, 5), ra.TRADES_PRO, ("auction", "mega")),
        Rule("retentions", "Retentions", (0, 1, 2, 3, 4, 5), au.MAX_RETENTIONS, ("mega",)),
        Rule("rtm_cards", "Right to Match cards", (0, 1, 2, 3, 4, 5, 6), au.RTM_PLACES, ("mega",)),
        # [A334] stage B: the money and the squads, in measured combinations only
        Rule("purse", "Purse", (8000, 10000, 12000, 15000), au.PURSE, ("auction", "mega"), "lakh"),
        Rule("squad_size", "Squad size", (18, 21), au.SQUAD_SIZE, ("auction", "mega")),
        Rule("overseas_cap", "Overseas places", (4, 5, 6, 7, 8), au.SQUAD_OVERSEAS_CAP,
             ("auction", "mega")),
    )


ECONOMY_KEYS = ("purse", "squad_size", "overseas_cap")

# [A334] Measured (`tools.auction_calibration --economy`, 30 auctions a cell under four
# simulated humans, then 200 in the borderline cells). Squads of 15 and 25 are NOT offered:
# at 200 auctions a cell an open squad of 25 left a person without a legal twelve 2-4 times
# in 2,000 at every purse (a hard-bidding human too), and a squad of 15 about once in 2,000
# in five of thirteen cells, against none for the standard rules. The engine still plays
# both; the lobby does not offer them. A mega auction needs enough money for its squad,
# because computer teams spend on retentions first: below these the fill round hands out a
# fifth to a third of every squad at ₹30 lakh, so ₹80 and ₹100 crore are not offered there.
MEGA_OFFERED = {(12000, 18), (15000, 18), (15000, 21)}


def rules() -> tuple[Rule, ...]:
    return _rules()


def by_key() -> dict[str, Rule]:
    return {r.key: r for r in _rules()}


class HouseRuleError(ValueError):
    """Refused with a reason a host can act on."""


def economy_refusal(game: str, purse: int, squad: int, overseas: int) -> str | None:
    """Why this money-and-squad combination is not offered, or None if it is."""
    if overseas > squad - 7:
        return "a squad needs room for at least seven Indian players"
    if game == "mega" and (purse, squad) not in MEGA_OFFERED:
        return (f"in a mega auction ₹{purse // 100} crore is not enough for a squad of {squad}: "
                "the computer teams spend it on retentions and fill the rest at ₹30 lakh")
    return None


def parse(raw: dict, game: str) -> dict | None:
    """The rules a host asked for, checked: every key a rule of this game, every value one of
    its choices. A value equal to the standard one is dropped, so the stored object holds only
    what differs; nothing left is None (the standard rules)."""
    if game not in AUCTION_GAMES:
        raise HouseRuleError("house rules are for auction rooms")
    if not isinstance(raw, dict):
        raise HouseRuleError("house rules must be a set of rules")
    known = by_key()
    out = {}
    for key, val in raw.items():
        rule = known.get(key)
        if rule is None:
            raise HouseRuleError(f"no house rule {key!r}")
        if game not in rule.games:
            raise HouseRuleError(f"{rule.label.lower()} cannot change in this auction")
        if isinstance(val, bool) or not isinstance(val, int) or val not in rule.choices:
            raise HouseRuleError(f"{rule.label.lower()} must be one of "
                                 f"{', '.join(str(c) for c in rule.choices)}")
        if val != rule.default:
            out[key] = val
    if game in ("auction", "mega"):
        d = by_key()
        purse, squad, overseas = (out.get(k, d[k].default) for k in ECONOMY_KEYS)
        why = economy_refusal(game, purse, squad, overseas)
        if why:
            raise HouseRuleError(why)
    return out or None


def stored(room) -> dict:
    return dict(getattr(room, "rules", None) or {})


def value(room, key: str) -> int:
    """This room's rule. A house rule counts only in a Pro room of a game it applies to."""
    rule = by_key()[key]
    if getattr(room, "pro", False) and getattr(room, "game", None) in rule.games:
        v = stored(room).get(key)
        if v in rule.choices:
            return v
    return rule.default


def economy(room) -> "au.Economy | None":
    """[A334] The room's purse and squad rules, or None for the standard auction."""
    vals = [value(room, k) for k in ECONOMY_KEYS]
    if vals == [by_key()[k].default for k in ECONOMY_KEYS]:
        return None
    return au.Economy.of(*vals)


def changed(room) -> dict:
    """The rules this room plays that differ from the standard ones -- what every seat sees."""
    return {r.key: value(room, r.key) for r in _rules() if value(room, r.key) != r.default}


def options(game: str) -> list[dict]:
    """The rules a host of this game may change, for the lobby."""
    return [{"key": r.key, "label": r.label, "choices": list(r.choices), "default": r.default,
             "unit": r.unit} for r in _rules() if game in r.games]


def offered_economies(game: str) -> list[list[int]]:
    """Every (purse, squad, overseas) the lobby may pick, so the page can grey out the rest
    without a second copy of the list."""
    if game not in ("auction", "mega"):
        return []
    d = by_key()
    return [[p, s, o] for p in d["purse"].choices for s in d["squad_size"].choices
            for o in d["overseas_cap"].choices if economy_refusal(game, p, s, o) is None]
