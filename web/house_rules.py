"""House rules for Pro auction rooms, stage A [A331].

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
    )


def rules() -> tuple[Rule, ...]:
    return _rules()


def by_key() -> dict[str, Rule]:
    return {r.key: r for r in _rules()}


class HouseRuleError(ValueError):
    """Refused with a reason a host can act on."""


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


def changed(room) -> dict:
    """The rules this room plays that differ from the standard ones -- what every seat sees."""
    return {r.key: value(room, r.key) for r in _rules() if value(room, r.key) != r.default}


def options(game: str) -> list[dict]:
    """The rules a host of this game may change, for the lobby."""
    return [{"key": r.key, "label": r.label, "choices": list(r.choices), "default": r.default,
             "unit": r.unit} for r in _rules() if game in r.games]
