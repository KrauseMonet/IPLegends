"""[A350] Trades and retentions before a Pro mini room's auction, phase 3: the room.

Runs on `tests/test_rooms.py`'s FakeConn and the committed snapshots, with the clock driven
by hand, like `tests/test_room_auction.py`. The rules themselves are `game.premoves`'
(tests/test_premoves.py); these check the room reaches them, in order, and only when it
should.
"""
from __future__ import annotations

import pytest

import game.auction as au
from tests.test_room_auction import Clock, load, run_to_the_end  # noqa: F401
from tests.test_rooms import FakeConn
from tools import snapshot_deck
from tools.snapshot_mini import load_preset
from web import room_auction as ra
from web import rooms

DOC = snapshot_deck.read_document()
PRESET = load_preset()
pytestmark = pytest.mark.skipif(DOC is None or PRESET is None, reason="no snapshots committed")


@pytest.fixture(scope="module")
def deck():
    return snapshot_deck.deck_from(DOC)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    return c


def pro_mini(conn, deck, humans=(("Asha", "MI"), ("Ben", "KKR")), pro=True, rules=None):
    (host_name, host_team), *rest = humans
    room, host = rooms.create_room(conn, "league", 30, host_name, game="mini", pro=pro)
    pids = [host]
    rooms.choose_franchise(conn, room.code, host, host_team)
    for name, team in rest:
        room, pid = rooms.join_room(conn, room.code, name, deck)
        rooms.choose_franchise(conn, room.code, pid, team)
        pids.append(pid)
    if rules is not None:
        rooms.set_rules(conn, room.code, host, rules)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, pids


def person(name, short):
    return next(c for c in PRESET.squads[short] if c.name == name).person_id


def released(name, short):
    return next((c, pay) for c, pay in PRESET.released[short] if c.name == name)


def move(conn, code, deck, action, pid, *args):
    return ra.submit(conn, code, deck, action, pid, *args)


def both_ready(conn, code, deck, pids):
    for pid in pids:
        move(conn, code, deck, ra.trade_ready, pid, True)


# ---------------------------------------------------------------- only when it should

def test_a_pro_mini_room_opens_with_the_trade_window(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "pretrade" and set(r.waiting_on()) == {a, b}
    assert r.preset.purse["MI"] == PRESET.purse["MI"]
    room = load(conn, code)
    assert room.turn_started_at == clock.now + ra.TRADE_SECONDS


def test_not_pro_or_switched_off_goes_straight_to_the_auction(deck, clock):
    conn = FakeConn()
    code, _ = pro_mini(conn, deck, pro=False)
    assert ra.replay(load(conn, code), deck).phase == "bid"
    conn = FakeConn()
    code, _ = pro_mini(conn, deck, rules={"premoves": 0})
    assert ra.replay(load(conn, code), deck).phase == "bid"


def test_one_person_has_nobody_to_trade_with_and_goes_to_retentions(deck, clock):
    conn = FakeConn()
    code, (a,) = pro_mini(conn, deck, humans=(("Asha", "MI"),))
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "preretain" and r.waiting_on() == [a]


# ---------------------------------------------------------------- the trade window

def test_a_cash_trade_moves_the_player_and_both_purses(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    bumrah = person("Jasprit Bumrah", "MI")
    pay = PRESET.salary[bumrah]
    move(conn, code, deck, ra.offer, a, b, bumrah, None)
    r = ra.replay(load(conn, code), deck)
    assert r.offers[0].get is None and r.offers[0].state == "open"
    move(conn, code, deck, ra.answer, b, 0, True)
    r = ra.replay(load(conn, code), deck)
    assert r.preset.purse["MI"] == PRESET.purse["MI"] + pay
    assert r.preset.purse["KKR"] == PRESET.purse["KKR"] - pay
    kkr = r.auction.teams[r.team_of[b]]
    assert bumrah in {c.person_id for c in kkr.squad}
    assert r.trades[0].b_gave is None and r.trades[0].a_paid == pay
    # the window and the retentions close; the auction runs with him at KKR
    both_ready(conn, code, deck, (a, b))
    for pid in (a, b):
        move(conn, code, deck, ra.pre_retain, pid, [], [])
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "bid"
    assert bumrah in {c.person_id for c in r.auction.teams[r.team_of[b]].squad}
    assert r.auction.teams[r.team_of[a]].purse == PRESET.purse["MI"] + pay
    assert len(r.auction.pre_trades) == 1


def test_a_swap_voids_the_other_offers_on_the_table(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    bumrah, boult = person("Jasprit Bumrah", "MI"), person("Suryakumar Yadav", "MI")
    rinku = person("Rinku Singh", "KKR")
    move(conn, code, deck, ra.offer, a, b, bumrah, rinku)
    move(conn, code, deck, ra.offer, a, b, boult, None)
    move(conn, code, deck, ra.answer, b, 0, True)
    r = ra.replay(load(conn, code), deck)
    assert [o.state for o in r.offers] == ["accepted", "void"]
    assert r.preset.purse["MI"] == PRESET.purse["MI"] + PRESET.salary[bumrah] - PRESET.salary[rinku]


def test_the_window_refuses_what_the_rules_refuse(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    bumrah = person("Jasprit Bumrah", "MI")
    room = load(conn, code)
    cpu = next(pid for pid, p in room.players.items() if p.is_cpu) if any(
        p.is_cpu for p in room.players.values()) else None
    with pytest.raises(ra.AuctionRoomError, match="people in the room"):
        move(conn, code, deck, ra.offer, a, cpu or "nobody", bumrah, None)
    # a player who arrived cannot be traded on
    move(conn, code, deck, ra.offer, a, b, bumrah, None)
    move(conn, code, deck, ra.answer, b, 0, True)
    with pytest.raises(ra.AuctionRoomError, match="arrived in a trade"):
        move(conn, code, deck, ra.offer, b, a, bumrah, None)


def test_the_trade_preview_shows_money_and_no_rating(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    bumrah = person("Jasprit Bumrah", "MI")
    rinku = person("Rinku Singh", "KKR")
    r = ra.replay(load(conn, code), deck)
    cash = ra.trade_check(r, a, b, bumrah, "")
    assert cash == {"errors": [], "purse_you": PRESET.purse["MI"] + PRESET.salary[bumrah],
                    "purse_them": PRESET.purse["KKR"] - PRESET.salary[bumrah]}
    swap = ra.trade_check(r, a, b, bumrah, rinku)
    assert "you" not in swap and "them" not in swap
    assert swap["purse_you"] == PRESET.purse["MI"] + PRESET.salary[bumrah] - PRESET.salary[rinku]


def test_an_unanswered_window_closes_on_the_clock(deck, clock):
    conn = FakeConn()
    code, _ = pro_mini(conn, deck)
    room = load(conn, code)
    clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    assert ra.replay(load(conn, code), deck).phase == "preretain"


# ---------------------------------------------------------------- retentions

def test_a_release_and_a_resign_reach_the_auction(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    both_ready(conn, code, deck, (a, b))
    let_go = person("Jasprit Bumrah", "MI")
    pathirana, pay = released("Matheesha Pathirana", "KKR")
    move(conn, code, deck, ra.pre_retain, a, [let_go], [])
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "preretain" and r.waiting_on() == [b]       # sealed: waits for both
    move(conn, code, deck, ra.pre_retain, b, [], [pathirana.person_id])
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "bid"
    listed = {lot.card.person_id for lot in r.auction.lots}
    assert let_go in listed and pathirana.person_id not in listed
    assert r.auction.teams[r.team_of[a]].purse == PRESET.purse["MI"] + PRESET.salary[let_go]
    assert r.auction.teams[r.team_of[b]].purse == PRESET.purse["KKR"] - pay
    assert pathirana.person_id in {c.person_id for c in r.auction.teams[r.team_of[b]].squad}


def test_a_retention_is_made_once_and_checked(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    both_ready(conn, code, deck, (a, b))
    pathirana, _ = released("Matheesha Pathirana", "KKR")
    with pytest.raises(ra.AuctionRoomError, match="not released by MI"):
        move(conn, code, deck, ra.pre_retain, a, [], [pathirana.person_id])
    move(conn, code, deck, ra.pre_retain, a, [], [])
    n = len(load(conn, code).moves)
    move(conn, code, deck, ra.pre_retain, a, [], [])               # a retry: nothing recorded
    assert len(load(conn, code).moves) == n
    with pytest.raises(ra.AuctionRoomError, match="made your retentions"):
        move(conn, code, deck, ra.pre_retain, a, [person("Jasprit Bumrah", "MI")], [])


def test_a_seat_out_of_time_keeps_its_whole_squad(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    both_ready(conn, code, deck, (a, b))
    move(conn, code, deck, ra.pre_retain, a, [], [])
    room = load(conn, code)
    clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "bid"
    kkr = r.auction.teams[r.team_of[b]]
    assert [c.person_id for c in kkr.squad] == [c.person_id for c in PRESET.squads["KKR"]]
    assert load(conn, code).moves[-1] == {"k": "pre_retain", "seat": b, "release": [],
                                          "resign": []}


def test_a_pro_mini_room_with_moves_plays_through(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    move(conn, code, deck, ra.offer, a, b, person("Jasprit Bumrah", "MI"), None)
    move(conn, code, deck, ra.answer, b, 0, True)
    both_ready(conn, code, deck, (a, b))
    move(conn, code, deck, ra.pre_retain, a, [person("Suryakumar Yadav", "MI")], [])
    move(conn, code, deck, ra.pre_retain, b, [], [released("Matheesha Pathirana", "KKR")[0].person_id])
    room = run_to_the_end(conn, code, deck, clock)
    assert room.status == "complete"
    r = ra.replay(room, deck)
    for t in r.auction.teams:
        assert au.MINI_SQUAD_MIN <= len(t.squad) <= t.squad_size
        assert t.overseas <= t.overseas_cap and t.purse >= 0


# ---------------------------------------------------------------- what the seats are shown

def test_the_screens_show_salaries_and_purses_and_no_rating(deck, clock):
    from tests.test_mini_auction import _no_ratings
    from web import app as web_app
    web_app.STATE["deck"] = deck
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    bumrah = person("Jasprit Bumrah", "MI")
    move(conn, code, deck, ra.offer, a, b, bumrah, None)
    # and a swap: a rating change on it would be a rating by another name (A298)
    move(conn, code, deck, ra.offer, a, b, person("Suryakumar Yadav", "MI"),
         person("Rinku Singh", "KKR"))
    out = web_app._room_auction_out(load(conn, code), deck, b).model_dump()
    assert len(out["trade"]["offers"]) == 2
    assert all(o["delta_you"] is None and o["delta_them"] is None for o in out["trade"]["offers"])
    assert out["phase"] == "pretrade" and out["trade"]["before"]
    assert out["trade"]["you"]["purse"] == PRESET.purse["KKR"]
    mi = out["trade"]["partners"][0]
    assert mi["short"] == "MI" and mi["purse"] == PRESET.purse["MI"]
    assert next(p for p in mi["squad"] if p["person_id"] == bumrah)["price"] == PRESET.salary[bumrah]
    offer = out["trade"]["offers"][0]
    assert offer["get"] is None and offer["cash"] == PRESET.salary[bumrah]
    assert offer["delta_you"] is None
    _no_ratings(out)
    both_ready(conn, code, deck, (a, b))
    out = web_app._room_auction_out(load(conn, code), deck, a).model_dump()
    pre = out["pre_retain"]
    assert out["phase"] == "preretain" and not pre["submitted"]
    assert pre["purse"] == PRESET.purse["MI"]
    assert {p["person_id"] for p in pre["released"]} == {c.person_id for c, _ in PRESET.released["MI"]}
    assert all(p["salary"] > 0 for p in pre["squad"])
    _no_ratings(out)
    move(conn, code, deck, ra.pre_retain, a, [], [])
    assert web_app._room_auction_out(load(conn, code), deck, a).model_dump()["phase"] == "wait"


def test_the_trades_per_team_house_rule_binds_before_the_auction(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck, rules={"trades": 1})
    move(conn, code, deck, ra.offer, a, b, person("Jasprit Bumrah", "MI"), None)
    move(conn, code, deck, ra.answer, b, 0, True)
    r = ra.replay(load(conn, code), deck)
    # one trade each: the window has nothing left to do and closes itself
    assert r.phase == "preretain"
    # with four people two can still trade, so the window stays open -- and the one who
    # has used his trade is refused
    conn = FakeConn()
    code, (a, b, c, _) = pro_mini(conn, deck, rules={"trades": 1},
                                  humans=(("Asha", "MI"), ("Ben", "KKR"), ("Cy", "CSK"),
                                          ("Di", "RR")))
    move(conn, code, deck, ra.offer, a, b, person("Jasprit Bumrah", "MI"), None)
    move(conn, code, deck, ra.answer, b, 0, True)
    assert ra.replay(load(conn, code), deck).phase == "pretrade"
    with pytest.raises(ra.AuctionRoomError, match="used your 1 trades"):
        move(conn, code, deck, ra.offer, a, c, person("Suryakumar Yadav", "MI"), None)


def test_a_cash_offer_is_only_for_the_window_before_a_mini_auction(deck, clock, monkeypatch):
    """The ordinary trade window, after an auction, stays one for one (A174)."""
    import dataclasses
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    before = ra.replay(load(conn, code), deck)
    after = dataclasses.replace(before, phase="trade", preset=None)
    monkeypatch.setattr(ra, "replay", lambda room, deck: after)
    with pytest.raises(ra.AuctionRoomError, match="ask for one of their players"):
        ra.offer(load(conn, code), deck, a, b, person("Jasprit Bumrah", "MI"), None)
    assert ra.trade_check(after, a, b, person("Jasprit Bumrah", "MI"), "") == {
        "errors": ["ask for one of their players in return"]}
