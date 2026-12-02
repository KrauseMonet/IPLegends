"""Watching an auction room [A345].

Ratified 2026-12-03: in a Pro auction room (its host holds a pass) the host may run the
auction without playing in it, and anyone with the code may join to watch at any stage. A
watcher is never a seat. Runs on `tests/test_rooms.py`'s `FakeConn` and the committed deck
snapshot, with the clock driven by hand.
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from tests.test_room_auction import Clock, load, run_to_the_end
from tests.test_rooms import FakeConn
from tools import snapshot_deck
from web import room_auction as ra
from web import rooms

DOC = snapshot_deck.read_document()
pytestmark = pytest.mark.skipif(DOC is None, reason="no deck snapshot committed")


@pytest.fixture(scope="module")
def deck():
    return snapshot_deck.deck_from(DOC)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    return c


def pro_room(conn, game="auction", pro=True):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game=game, pro=pro)
    return room.code, host


def hosted_without_playing(conn, deck, clock, players=("MI", "CSK")):
    """A Pro room whose host only runs it, with people seated on the given franchises."""
    code, host = pro_room(conn)
    rooms.set_host_watch(conn, code, host, True)
    seats = []
    for i, short in enumerate(players):
        _, pid = rooms.join_room(conn, code, f"P{i}", deck)
        rooms.choose_franchise(conn, code, pid, short)
        seats.append(pid)
    rooms.start_room(conn, code, host, deck)
    return code, host, seats


# --- who may watch ---------------------------------------------------------------------------

@pytest.mark.parametrize("game,pro", [("auction", False), ("draft", True)])
def test_only_a_pro_auction_room_can_be_watched(deck, game, pro):
    conn = FakeConn()
    if game == "draft":
        room, host = rooms.create_room(conn, "league", 30, "Asha", pro=pro)
        code = room.code
    else:
        code, host = pro_room(conn, game, pro)
    with pytest.raises(rooms.RoomError, match="Pro auction room"):
        rooms.watch_room(conn, code, "Viewer")
    with pytest.raises(rooms.RoomError, match="Pro auction room"):
        rooms.set_host_watch(conn, code, host, True)


@pytest.mark.parametrize("game", ["auction", "mega", "mini"])
def test_every_auction_game_can_be_watched_once_pro(deck, game):
    conn = FakeConn()
    code, _host = pro_room(conn, game)
    room, wid = rooms.watch_room(conn, code, "Viewer")
    assert room.spectators == {wid: "Viewer"}


def test_a_watcher_is_never_a_seat_and_joining_moves_no_version(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    before = load(conn, code).version
    _, wid = rooms.watch_room(conn, code, "Viewer")
    room = load(conn, code)
    assert wid not in room.players and room.spectators[wid] == "Viewer"
    assert room.version == before, "a watcher arriving is not a state change players see"
    # The seats are still all free for players
    for i in range(room.seats - 1):
        rooms.join_room(conn, code, f"P{i}", deck)
    assert load(conn, code).full


def test_a_room_can_be_watched_after_it_has_started(deck, clock):
    conn = FakeConn()
    code, host, _ = hosted_without_playing(conn, deck, clock)
    assert load(conn, code).status == "auctioning"
    _, wid = rooms.watch_room(conn, code, "Late")
    assert load(conn, code).spectators[wid] == "Late"


def test_watchers_are_capped_and_the_host_does_not_count(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    rooms.set_host_watch(conn, code, host, True)
    for i in range(20):
        rooms.watch_room(conn, code, f"W{i}")
    with pytest.raises(rooms.RoomError, match="20 people watching"):
        rooms.watch_room(conn, code, "One too many")
    room = load(conn, code)
    assert len(room.watchers) == 20 and room.host_id in room.spectators


def test_a_watcher_leaves_and_the_host_cannot_leave_that_way(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    _, wid = rooms.watch_room(conn, code, "Viewer")
    rooms.unwatch(conn, code, wid)
    assert wid not in load(conn, code).spectators
    rooms.set_host_watch(conn, code, host, True)
    with pytest.raises(rooms.RoomError, match="host can't leave"):
        rooms.unwatch(conn, code, host)


# --- the host without a seat ---------------------------------------------------------------

def test_hosting_without_playing_frees_the_seat_for_ten_players(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    rooms.set_host_watch(conn, code, host, True)
    room = load(conn, code)
    assert host not in room.players and room.host_watching and room.host_name == "Asha"
    for i in range(10):
        rooms.join_room(conn, code, f"P{i}", deck)
    room = load(conn, code)
    assert len(room.players) == 10 and room.full
    with pytest.raises(rooms.RoomError, match="no seat to take back"):
        rooms.set_host_watch(conn, code, host, False)


def test_the_host_takes_a_seat_back_while_one_is_free(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    _, guest = rooms.join_room(conn, code, "Ben", deck)
    rooms.set_host_watch(conn, code, host, True)
    rooms.set_host_watch(conn, code, host, False)
    room = load(conn, code)
    assert host in room.players and room.players[host].name == "Asha"
    assert host not in room.spectators and not room.host_watching
    assert list(room.players) == [guest, host], "a seat taken back joins at the end"


def test_only_the_host_chooses_and_only_in_the_lobby(deck, clock):
    conn = FakeConn()
    code, host = pro_room(conn)
    _, guest = rooms.join_room(conn, code, "Ben", deck)
    with pytest.raises(rooms.RoomError, match="only the host"):
        rooms.set_host_watch(conn, code, guest, True)
    rooms.choose_franchise(conn, code, guest, "MI")
    rooms.start_room(conn, code, host, deck)
    with pytest.raises(rooms.RoomError, match="before the room starts"):
        rooms.set_host_watch(conn, code, host, True)


def test_hosting_without_playing_drops_the_hosts_legend(deck):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", legends=True,
                                   pro=True)
    rooms.set_legend(conn, room.code, host, {"name": "L", "rating": 90, "year": 2015,
                                             "role_label": "Opener", "career": "a" * 64,
                                             "skilled": True, "card": {}})
    rooms.set_host_watch(conn, room.code, host, True)
    assert rooms.seat_legends(load(conn, room.code), host) == []


def test_pro_off_is_refused_while_the_host_watches_and_otherwise_ends_watching(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    rooms.watch_room(conn, code, "Viewer")
    rooms.set_host_watch(conn, code, host, True)
    with pytest.raises(rooms.RoomError, match="take a seat"):
        rooms.set_pro(conn, code, host, False)
    rooms.set_host_watch(conn, code, host, False)
    rooms.set_pro(conn, code, host, False)
    assert load(conn, code).spectators == {}


def test_an_auction_with_nobody_seated_cannot_start(deck):
    conn = FakeConn()
    code, host = pro_room(conn)
    rooms.set_host_watch(conn, code, host, True)
    with pytest.raises(rooms.RoomError, match="nobody is playing"):
        rooms.start_room(conn, code, host, deck)


# --- running the auction without a team ------------------------------------------------------

def test_a_watching_host_is_not_a_bidder_and_does_not_hold_lots_open(deck, clock):
    conn = FakeConn()
    code, host, (p0, p1) = hosted_without_playing(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    assert host not in r.team_of
    assert {t.franchise for t in r.auction.teams if t.human} == {
        dict(ra.au.FRANCHISES)["MI"], dict(ra.au.FRANCHISES)["CSK"]}
    with pytest.raises(ra.AuctionRoomError, match="not bidding"):
        ra.submit(conn, code, deck, ra.bid, host, r.next_price)
    first = (r.lot.index, r.round_no)
    ra.submit(conn, code, deck, ra.pass_lot, p0, "lot")
    ra.submit(conn, code, deck, ra.pass_lot, p1, "lot")
    after = ra.replay(load(conn, code), deck)
    assert (after.lot.index, after.round_no) != first, "the two players decide every lot"


@pytest.mark.parametrize("scope", ["player", "set", "all"])
def test_a_watching_host_still_skips_for_the_room(deck, clock, scope):
    conn = FakeConn()
    code, host, _ = hosted_without_playing(conn, deck, clock)
    ra.submit(conn, code, deck, ra.pass_lot, host, scope)
    kinds = [m["k"] for m in load(conn, code).moves]
    assert kinds == [{"player": "skip_lot", "set": "skip_set", "all": "skip_all"}[scope]]


def test_a_watching_host_pauses_and_a_watcher_does_nothing(deck, clock):
    conn = FakeConn()
    code, host, _ = hosted_without_playing(conn, deck, clock)
    _, wid = rooms.watch_room(conn, code, "Viewer")
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    assert ra.pause_state(load(conn, code)) is not None
    ra.submit(conn, code, deck, ra.set_paused, host, False)
    r = ra.replay(load(conn, code), deck)
    for action, args in ((ra.bid, (r.next_price,)), (ra.pass_lot, ("lot",)),
                         (ra.pass_lot, ("set",)), (ra.set_paused, (True,))):
        with pytest.raises(ra.AuctionRoomError):
            ra.submit(conn, code, deck, action, wid, *args)


def test_a_room_hosted_without_playing_runs_to_the_end_and_resets(deck, clock):
    conn = FakeConn()
    code, host, seats = hosted_without_playing(conn, deck, clock)
    room = run_to_the_end(conn, code, deck, clock)
    assert room.status == "complete"
    sides = rooms.room_sides(room, deck)
    assert len(sides) == 10 and host not in {pid for pid, *_ in sides}
    room = rooms.play_again(conn, code, host)
    assert room.status == "lobby" and room.host_watching
    with pytest.raises(rooms.RoomError, match="not seated"):
        rooms.play_again(conn, code, "stranger")


# --- seat order -----------------------------------------------------------------------------

def test_stored_seat_order_follows_join_order_after_a_seat_leaves(deck):
    """A seat freed and another joined used to leave two rows with one seat number."""
    conn = FakeConn()
    code, host = pro_room(conn)
    _, b = rooms.join_room(conn, code, "B", deck)
    _, c = rooms.join_room(conn, code, "C", deck)
    rooms.leave_room(conn, code, b)
    _, d = rooms.join_room(conn, code, "D", deck)
    stored = {pid: row[0] for pid, row in conn.players[code].items()}
    assert stored == {host: 0, c: 1, d: 2}


# --- the open list and the API ---------------------------------------------------------------

def test_the_open_list_marks_watchable_rooms_and_names_a_watching_host(deck):
    conn = FakeConn()
    plain, _ = rooms.create_room(conn, "league", 30, "Plain", game="auction", is_open=True)
    pro, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", is_open=True,
                                  pro=True)
    rooms.set_host_watch(conn, pro.code, host, True)
    listed = {r.code: r for r in rooms.list_open_rooms(conn)}
    assert listed[pro.code].watchable and listed[pro.code].host_name == "Asha"
    assert not listed[plain.code].watchable


@contextmanager
def _fake_db(conn):
    yield conn


@pytest.fixture
def api(monkeypatch, deck):
    from web import app as app_mod
    conn = FakeConn()
    monkeypatch.setattr(app_mod, "_db", lambda: _fake_db(conn))
    monkeypatch.setitem(app_mod.STATE, "deck", deck)
    return app_mod, conn


def test_a_watcher_sees_names_never_ids(api, clock):
    app_mod, conn = api
    deck = app_mod.STATE["deck"]
    code, host, seats = hosted_without_playing(conn, deck, clock)
    out = app_mod.watch_room(code, app_mod.WatchRoomIn(name="Viewer"))
    wid = out.player_id
    state = app_mod.get_room(code, player_id=wid)
    assert state.you_watch and state.host_watching and state.watch_open
    assert state.watchers == ["Viewer"] and state.host_name == "Asha"
    assert state.auction is not None and state.auction.you == ""
    # Nobody else's view carries a watcher's id or the watching host's
    seated = app_mod.get_room(code, player_id=seats[0])
    text = json.dumps(seated.model_dump(mode="json"))
    assert wid not in text
    assert not seated.you_watch and seated.watchers == ["Viewer"]


def test_a_watcher_follows_any_teams_squad(api, clock):
    app_mod, conn = api
    deck = app_mod.STATE["deck"]
    code, host, seats = hosted_without_playing(conn, deck, clock)
    room = run_to_the_end(conn, code, deck, clock)
    r = ra.replay(room, deck)
    for t in r.auction.teams:
        out = app_mod.room_auction_squad(code, team=t.short)
        assert [s.card.person_id for s in out.squad] == [c.person_id for c in t.squad]
        assert [s.price for s in out.squad] == list(t.paid)
        assert out.purse == t.purse
    with pytest.raises(app_mod.HTTPException):
        app_mod.room_auction_squad(code, team="XXX")


def test_the_match_output_marks_a_caller_with_no_side(api, clock):
    app_mod, conn = api
    deck = app_mod.STATE["deck"]
    code, host, seats = hosted_without_playing(conn, deck, clock)
    room = run_to_the_end(conn, code, deck, clock)
    from web import room_match
    replay = room_match.RoomMatchReplay(awaiting_start=True) if hasattr(
        room_match, "RoomMatchReplay") else None
    if replay is None:
        pytest.skip("no replay type to build")
    host_view = app_mod._room_match_out(room, replay, host, deck)
    seat_view = app_mod._room_match_out(room, replay, seats[0], deck)
    assert host_view.you_watch and host_view.you_decide_start
    assert not seat_view.you_watch and not seat_view.you_decide_start


def test_a_watching_host_closes_the_trade_window(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", pro=True,
                                   trades=True)
    code = room.code
    rooms.set_host_watch(conn, code, host, True)
    seats = []
    for i, short in enumerate(("MI", "CSK")):
        _, pid = rooms.join_room(conn, code, f"P{i}", deck)
        rooms.choose_franchise(conn, code, pid, short)
        seats.append(pid)
    rooms.start_room(conn, code, host, deck)
    ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    for _ in range(80):
        r = ra.replay(load(conn, code), deck)
        if r.phase == "trade":
            break
        room = load(conn, code)
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    else:
        pytest.fail("never reached the trade window")
    with pytest.raises(ra.AuctionRoomError, match="only the host"):
        ra.submit(conn, code, deck, ra.end_trades, seats[0])
    ra.submit(conn, code, deck, ra.end_trades, host)
    assert ra.replay(load(conn, code), deck).phase != "trade"
