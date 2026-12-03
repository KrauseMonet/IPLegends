"""[A348] Pre-auction moves in a Pro mini room: trades between people, then retentions.

Pure. Everything is a function of the 2027 mini preset and the moves, and the result is
an ADJUSTED PRESET -- different squads, purses and list -- which the mini auction runs on
exactly as it runs on the real one (`make_mini_teams`, `mini_catalogue`, `mini_market`).
So the auction engine has nothing new in it to get wrong, and a room with no moves plays
the very auction it always did.

The rules, ratified by the user 2026-12-03 (A346):

* **A trade** is one player for one player, or one player sold for his salary. Each player
  keeps his salary, so purses move by the difference. A player who arrived in a trade
  cannot be traded on (A174's rule, for the same reason: a chain of swaps is a way round
  the squad limits one swap at a time could not get past).
* **A retention** releases any player in the squad -- his salary goes back to the purse
  and he goes into the auction -- and may re-sign any player the franchise really
  released after 2026, at his 2026 salary.
* After every move each squad must still hold at most its squad size and its overseas
  cap, and keep enough money to reach a squad of 18 at the minimum price: the reserve
  rule the auction itself bids under (`Team.max_bid`).

Who may make which move (people only, their own team, the clock) is the room's business;
this module only says whether a move is allowed and what it does.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from etl.feasibility import Card
from game.auction import MIN_PRICE, MINI_SQUAD_MIN, base_price
from game.mini2027 import Preset


class PreMoveError(ValueError):
    """A move the rules refuse; `.errors` lists why, each a sentence a player can read."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Trade:
    a: str                 # the team giving `give`
    b: str                 # the team giving `get`, or paying for `give` when `get` is None
    give: str              # a person in a's squad
    get: str | None = None  # a person in b's squad; None is a cash trade at give's salary


@dataclass(frozen=True)
class Retention:
    team: str
    release: tuple[str, ...] = ()   # people in the squad, going into the auction
    resign: tuple[str, ...] = ()    # people from the team's released list


def crore(lakh: int) -> str:
    return f"₹{lakh / 100:g} cr" if lakh >= 100 else f"₹{lakh} lakh"


def reserve(players: int) -> int:
    """What a squad of `players` must keep to reach 18 at the minimum price."""
    return MIN_PRICE * max(0, MINI_SQUAD_MIN - players)


def squad_errors(preset: Preset, short: str, squad: list[Card], purse: int, who: str) -> list[str]:
    """Why a squad and purse would break the rules after a move; `who` names the side."""
    errors = []
    size, cap = preset.squad_size[short], preset.overseas_cap[short]
    if len(squad) > size:
        errors.append(f"{who} would have {len(squad)} players (at most {size})")
    overseas = sum(c.overseas is True for c in squad)
    if overseas > cap:
        errors.append(f"{who} would have {overseas} overseas players (at most {cap})")
    ids = [c.person_id for c in squad]
    if len(set(ids)) != len(ids):
        errors.append(f"{who} would hold the same player twice")
    need = reserve(len(squad))
    if purse < need:
        errors.append(f"{who} would have {crore(max(purse, 0))} left, short of the {crore(need)} "
                      f"needed to reach {MINI_SQUAD_MIN} players")
    return errors


def _card(squad: list[Card], pid: str | None) -> Card | None:
    return next((c for c in squad if c.person_id == pid), None)


def trade_errors(preset: Preset, t: Trade, arrived: frozenset[str] = frozenset()) -> list[str]:
    """Why `t` is not allowed, as seen from team a; empty when it is."""
    if t.a == t.b:
        return ["a team cannot trade with itself"]
    if t.a not in preset.squads or t.b not in preset.squads:
        return ["no such team"]
    sa, sb = preset.squads[t.a], preset.squads[t.b]
    give, get = _card(sa, t.give), _card(sb, t.get)
    errors = []
    if give is None:
        errors.append(f"that player is not in {t.a}'s squad")
    if t.get is not None and get is None:
        errors.append(f"that player is not in {t.b}'s squad")
    for c in (give, get):
        if c is not None and c.person_id in arrived:
            errors.append(f"{c.name} arrived in a trade and cannot be traded on")
    if errors:
        return errors
    pay_give = preset.salary[give.person_id]
    pay_get = preset.salary[get.person_id] if get else 0
    after_a = [c for c in sa if c is not give] + ([get] if get else [])
    after_b = [c for c in sb if c is not get] + [give]
    return (squad_errors(preset, t.a, after_a, preset.purse[t.a] + pay_give - pay_get, t.a)
            + squad_errors(preset, t.b, after_b, preset.purse[t.b] - pay_give + pay_get, t.b))


def apply_trade(preset: Preset, t: Trade, arrived: frozenset[str] = frozenset()) -> Preset:
    errors = trade_errors(preset, t, arrived)
    if errors:
        raise PreMoveError(errors)
    sa, sb = preset.squads[t.a], preset.squads[t.b]
    give, get = _card(sa, t.give), _card(sb, t.get)
    pay_give = preset.salary[give.person_id]
    pay_get = preset.salary[get.person_id] if get else 0
    squads = dict(preset.squads)
    squads[t.a] = [c for c in sa if c is not give] + ([get] if get else [])
    squads[t.b] = [c for c in sb if c is not get] + [give]
    purse = dict(preset.purse)
    purse[t.a] += pay_give - pay_get
    purse[t.b] += pay_get - pay_give
    return replace(preset, squads=squads, purse=purse)


def retention_errors(preset: Preset, r: Retention) -> list[str]:
    if r.team not in preset.squads:
        return ["no such team"]
    squad = preset.squads[r.team]
    offered = {c.person_id: (c, pay) for c, pay in preset.released.get(r.team, [])}
    errors = []
    if len(set(r.release)) != len(r.release) or len(set(r.resign)) != len(r.resign):
        errors.append("a player is named twice")
    for pid in r.release:
        if _card(squad, pid) is None:
            errors.append(f"that player is not in {r.team}'s squad")
    for pid in r.resign:
        if pid not in offered:
            errors.append(f"that player was not released by {r.team}")
    if errors:
        return errors
    after = [c for c in squad if c.person_id not in r.release] + [offered[p][0] for p in r.resign]
    purse = (preset.purse[r.team] + sum(preset.salary[p] for p in r.release)
             - sum(offered[p][1] for p in r.resign))
    return squad_errors(preset, r.team, after, purse, r.team)


def apply_retention(preset: Preset, r: Retention) -> Preset:
    errors = retention_errors(preset, r)
    if errors:
        raise PreMoveError(errors)
    if not r.release and not r.resign:
        return preset
    offered = {c.person_id: (c, pay) for c, pay in preset.released.get(r.team, [])}
    let_go = [c for c in preset.squads[r.team] if c.person_id in r.release]
    squads = dict(preset.squads)
    squads[r.team] = ([c for c in preset.squads[r.team] if c.person_id not in r.release]
                      + [offered[p][0] for p in r.resign])
    purse = dict(preset.purse)
    purse[r.team] += sum(preset.salary[c.person_id] for c in let_go) - sum(offered[p][1] for p in r.resign)
    salary = dict(preset.salary)
    for p in r.resign:
        salary[p] = offered[p][1]
    released = dict(preset.released)
    released[r.team] = [(c, pay) for c, pay in preset.released.get(r.team, []) if c.person_id not in r.resign]
    # A re-signed player leaves the list; a released one joins it at the usual base for his card.
    lots = [lot for lot in preset.lots if lot[0].person_id not in r.resign]
    # listed like every other lot: no franchise on the card, or a story about his sale in the
    # paper would wear the crest of the team that let him go
    lots += [(replace(c, franchise=None), base_price(c), c.person_id in preset.capped) for c in let_go]
    notes = dict(preset.notes)
    for c in let_go:
        notes[c.person_id] = f"Released by {r.team} before the auction. " + notes.get(c.person_id, "")
    return replace(preset, squads=squads, purse=purse, salary=salary, released=released,
                   lots=lots, notes=notes)


def apply_premoves(preset: Preset, trades: list[Trade] = (),
                   retentions: list[Retention] = ()) -> Preset:
    """Every trade in the order made, then each team's retention. Raises PreMoveError on
    the first move the rules refuse, so a stored log that no longer replays is loud."""
    arrived: set[str] = set()
    for t in trades:
        preset = apply_trade(preset, t, frozenset(arrived))
        arrived.add(t.give)
        if t.get:
            arrived.add(t.get)
    seen: set[str] = set()
    for r in retentions:
        if r.team in seen:
            raise PreMoveError([f"{r.team} has already made its retentions"])
        seen.add(r.team)
        preset = apply_retention(preset, r)
    return preset
