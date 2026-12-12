"""[A373] Seats nobody is at: an offline seat is done with the lot on the block, and its own
fill pick is made at once -- only while somebody seated is here. And the host's speed sets
the fill-round pick too.

The fake connection keeps no presence, so each test says who is here by patching what
`_load_room` hands back, exactly as `room_presence` would fill it."""

from __future__ import annotations

import pytest

from tests.test_room_auction import Clock, deck, load, skip_to_end, two_human_room  # noqa: F401
from tests.test_rooms import FakeConn
from web import room_auction as ra
from web import rooms


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    return c


@pytest.fixture
def here(monkeypatch):
    """The set of member ids that read as online; everybody else was last seen long ago."""
    online: set[str] = set()
    real = rooms._load_room

    def loaded(conn, code, lock=True):
        room = real(conn, code, lock=lock)
        room.presence = {pid: {"age": 0.0 if pid in online else 600.0, "ready": False}
                         for pid in room.players}
        return room

    monkeypatch.setattr(rooms, "_load_room", loaded)
    return online


def lot_of(conn, code, deck):
    r = ra.replay(load(conn, code), deck)
    return (r.phase, r.round_no, r.lot.index if r.lot else None)


def test_the_last_person_here_passing_closes_the_lot_at_once(deck, clock, here):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    here.add(host)                                   # Ben has gone
    before = lot_of(conn, code, deck)
    ra.submit(conn, code, deck, ra.pass_lot, host, "lot")
    after = lot_of(conn, code, deck)
    assert after != before                           # no clock had to pass
    room = load(conn, code)
    assert {"k": "close", "lot": before[2], "r": 0} in room.moves


def test_a_lot_waits_for_someone_who_is_here(deck, clock, here):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    here.update({host, guest})
    before = lot_of(conn, code, deck)
    ra.submit(conn, code, deck, ra.pass_lot, host, "lot")
    assert lot_of(conn, code, deck) == before        # Ben has not answered yet
    rooms.room_state(conn, code, deck)
    assert lot_of(conn, code, deck) == before


def test_with_nobody_seated_here_the_clock_keeps_the_room(deck, clock, here):
    """A room everyone stepped away from must not race to its end when somebody looks in."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = load(conn, code)
    r = ra.replay(room, deck)
    ra.record(room, deck, {"k": "pass", "seat": host, "lot": r.lot.index, "r": r.round_no})
    rooms._save_room(conn, room)                     # Asha passed, then both went away
    before = lot_of(conn, code, deck)
    rooms.room_state(conn, code, deck)               # a watcher's poll
    assert lot_of(conn, code, deck) == before


def test_a_poll_catches_up_a_lot_held_only_by_someone_away(deck, clock, here):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = load(conn, code)
    r = ra.replay(room, deck)
    ra.record(room, deck, {"k": "pass", "seat": host, "lot": r.lot.index, "r": r.round_no})
    rooms._save_room(conn, room)
    before = lot_of(conn, code, deck)
    here.add(host)
    rooms.room_state(conn, code, deck, caller=host)  # well inside the lot's clock
    assert lot_of(conn, code, deck) != before


def test_the_person_polling_counts_as_here_whatever_their_last_seen_says(deck, clock, here):
    """Ben comes back after two minutes: his own first poll must not close the lot he came
    back for, though his stored presence still says he is away."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = load(conn, code)
    r = ra.replay(room, deck)
    ra.record(room, deck, {"k": "pass", "seat": host, "lot": r.lot.index, "r": r.round_no})
    rooms._save_room(conn, room)
    here.add(host)
    before = lot_of(conn, code, deck)
    rooms.room_state(conn, code, deck, caller=guest)
    assert lot_of(conn, code, deck) == before


def test_an_absent_owner_s_fill_picks_are_made_at_once(deck, clock, here):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    here.add(host)
    skip_to_end(conn, code, deck)
    start = clock.now
    picks = {host: 0, guest: 0}
    for _ in range(200):
        room = load(conn, code)
        r = ra.replay(room, deck)
        if r.phase != "fill":
            break
        assert r.pid_of.get(r.fill_team) != guest    # never left waiting on Ben
        if r.fill_team in r.pid_of:
            ra.submit(conn, code, deck, ra.fill, host, 0)
            picks[host] += 1
        else:
            clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
            rooms.room_state(conn, code, deck)
    assert clock.now == start                        # not one clock had to run out for Ben
    r = ra.replay(load(conn, code), deck)
    ben = r.auction.teams[r.team_of[guest]]
    assert sum(s.round == "fill" and s.winner == ben.index for s in r.auction.sales) > 0


def test_a_present_owner_s_fill_pick_waits_for_them(deck, clock, here):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    here.update({host, guest})
    skip_to_end(conn, code, deck)
    for _ in range(200):
        room = load(conn, code)
        r = ra.replay(room, deck)
        assert r.phase == "fill"
        if r.pid_of.get(r.fill_team) == guest:
            break
        ra.submit(conn, code, deck, ra.fill, host, 0)
    rooms.room_state(conn, code, deck, caller=host)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "fill" and r.pid_of.get(r.fill_team) == guest


def test_the_speed_sets_the_fill_pick_clock(deck, clock, here):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = load(conn, code)
    assert ra.fill_seconds(room) == 20               # the standard FILL_SECONDS
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    assert ra.fill_seconds(load(conn, code)) == 10
    ra.submit(conn, code, deck, ra.set_speed, host, "relaxed")
    assert ra.fill_seconds(load(conn, code)) == 30
    here.update({host, guest})
    skip_to_end(conn, code, deck)
    room = load(conn, code)
    assert ra.replay(room, deck).phase == "fill"
    assert room.turn_started_at == clock.now + 30    # the fill pick's own clock


def test_a_returning_bidder_is_not_shut_out_by_their_own_bid(deck, clock, here):
    """Ben's stored presence says away; the request carrying his bid is proof he is here, so
    the catch-up before the bid must not close the lot he is bidding on."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = load(conn, code)
    r = ra.replay(room, deck)
    ra.record(room, deck, {"k": "pass", "seat": host, "lot": r.lot.index, "r": r.round_no})
    rooms._save_room(conn, room)
    here.add(host)
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.bid, guest, r.next_price, r.lot.index, "main")
    bids = [m for m in load(conn, code).moves if m.get("k") == "bid"]
    assert bids and bids[-1]["seat"] == guest
