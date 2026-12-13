"""[A374] Who plays an auction room, once the bidding has started: the host hands a seat to
someone who arrived (every room), removes a person so a computer team runs the franchise,
or gives a computer team's franchise to someone who arrived (both a Pro room's).

The rule everything rests on: a change lands at the point in the log where it was made, so
every lot before it replays exactly as it was played. Each test that changes a seat checks
that, against the sales as they stood before the change.

Runs on `tests/test_rooms.py`'s FakeConn and the committed deck snapshot."""

from __future__ import annotations

import pytest

from tests.test_room_auction import Clock, deck, load, skip_to_end  # noqa: F401
from tests.test_rooms import FakeConn
from web import app as webapp
from web import room_auction as ra
from web import rooms


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    return c


SEEDS = range(1, 11)        # rooms on fixed seeds: a rule that fails on some draws fails here


@pytest.fixture
def seeded(monkeypatch):
    def use(seed):
        monkeypatch.setattr(rooms.sess, "new_seed", lambda: seed)
    return use


def started(conn, deck, pro=False, a="MI", b="CSK"):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", pro=pro)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, a)
    rooms.choose_franchise(conn, room.code, guest, b)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, host, guest


def sales(conn, code, deck):
    r = ra.replay(load(conn, code), deck)
    return [(s.lot.index, s.round, s.winner, s.price) for s in r.auction.sales]


def pass_lots(conn, code, deck, pids, n):
    """Every person in `pids` passes, `n` lots running: the computer teams buy them."""
    for _ in range(n):
        r = ra.replay(load(conn, code), deck)
        if r.phase != "bid":
            return
        for pid in pids:
            r = ra.replay(load(conn, code), deck)
            if r.phase != "bid" or pid not in r.team_of or r.human_done(r.team_of[pid], r.flags):
                continue
            ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")


def arrive(conn, code, deck, name="Cat"):
    _room, pid = rooms.join_room(conn, code, name, deck)
    return pid


def team(conn, code, deck, short):
    r = ra.replay(load(conn, code), deck)
    return next(t for t in r.auction.teams if t.short == short)


# --- arriving -------------------------------------------------------------------------------

def test_joining_after_the_bidding_starts_waits_without_a_seat(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    cat = arrive(conn, code, deck)
    room = load(conn, code)
    assert cat in room.spectators and cat not in room.players
    assert rooms.waiting_for_seat(room, cat)
    out = webapp._room_state_out(room, deck, caller_id=cat)
    assert out.you_wait and out.auction is None            # nothing of the floor
    assert webapp._room_state_out(room, deck, caller_id=guest).auction is not None


def test_in_a_pro_room_an_arrival_watches_instead(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    cat = arrive(conn, code, deck)
    room = load(conn, code)
    out = webapp._room_state_out(room, deck, caller_id=cat)
    assert not out.you_wait and out.auction is not None


def test_only_the_host_is_told_who_is_waiting_and_by_handle(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    cat = arrive(conn, code, deck)
    room = load(conn, code)
    mine = webapp._room_state_out(room, deck, caller_id=host)
    assert mine.seat_ops == ["hand"]
    assert [a.name for a in mine.arrivals] == ["Cat"]
    assert mine.arrivals[0].player_id == rooms.seat_handle(room, cat)    # never the id
    theirs = webapp._room_state_out(room, deck, caller_id=guest)
    assert theirs.arrivals == [] and theirs.seat_ops == []


# --- handing a seat over (free) ---------------------------------------------------------------

def test_a_handover_keeps_every_earlier_lot_and_moves_the_seat(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    pass_lots(conn, code, deck, [host, guest], 4)
    before = sales(conn, code, deck)
    assert before
    cat = arrive(conn, code, deck)
    room = load(conn, code)
    ra.change_seat(conn, code, deck, host, "hand", seat=rooms.seat_handle(room, guest),
                   newcomer=rooms.seat_handle(room, cat))
    room = load(conn, code)
    assert room.players[cat].franchise == "CSK" and guest not in room.players
    assert cat not in room.spectators
    r = ra.replay(room, deck)
    assert r.team_of[cat] == team(conn, code, deck, "CSK").index and guest not in r.team_of
    assert sales(conn, code, deck)[:len(before)] == before
    with pytest.raises(ra.AuctionRoomError):
        ra.submit(conn, code, deck, ra.pass_lot, guest, "lot")     # the old id is done
    ra.submit(conn, code, deck, ra.pass_lot, cat, "lot")           # the new one plays
    pass_lots(conn, code, deck, [host, cat], 3)
    assert sales(conn, code, deck)[:len(before)] == before
    ra._CACHE.clear()                                               # and from scratch
    assert sales(conn, code, deck)[:len(before)] == before


def test_a_handover_needs_no_pro_room_and_the_others_do(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    cat = arrive(conn, code, deck)
    with pytest.raises(ra.AuctionRoomError, match="Pro room"):
        ra.change_seat(conn, code, deck, host, "cpu", seat=guest)
    with pytest.raises(ra.AuctionRoomError, match="Pro room"):
        ra.change_seat(conn, code, deck, host, "seat", newcomer=cat, franchise="RCB")
    ra.change_seat(conn, code, deck, host, "hand", seat=guest, newcomer=cat)


def test_only_the_host_changes_seats(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    cat = arrive(conn, code, deck)
    with pytest.raises(ra.AuctionRoomError, match="only the host"):
        ra.change_seat(conn, code, deck, guest, "hand", seat=guest, newcomer=cat)


def test_the_host_s_own_seat_is_never_handed_or_removed(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    cat = arrive(conn, code, deck)
    with pytest.raises(ra.AuctionRoomError, match="host"):
        ra.change_seat(conn, code, deck, host, "hand", seat=host, newcomer=cat)
    with pytest.raises(ra.AuctionRoomError, match="host"):
        ra.change_seat(conn, code, deck, host, "cpu", seat=host)


def test_a_seat_goes_only_to_someone_without_one(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    with pytest.raises(ra.AuctionRoomError, match="without a seat"):
        ra.change_seat(conn, code, deck, host, "hand", seat=guest, newcomer=host)


def test_nothing_changes_before_the_bidding(deck, clock):
    """A mega room's retentions are A363's: seats change there by leaving and joining."""
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mega", pro=True)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, "MI")
    rooms.choose_franchise(conn, room.code, guest, "CSK")
    rooms.start_room(conn, room.code, host, deck)
    with pytest.raises(ra.AuctionRoomError, match="bidding has started|at this stage"):
        ra.change_seat(conn, room.code, deck, host, "cpu", seat=guest)


def test_a_handed_seat_s_twelve_goes_with_it(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    skip_to_end(conn, code, deck)
    for _ in range(400):                                  # the fill round
        r = ra.replay(load(conn, code), deck)
        if r.phase != "fill":
            break
        ra.submit(conn, code, deck, ra.fill, r.pid_of[r.fill_team], 0)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "twelve"
    order, impact = ra.suggestion(r.auction, r.team_of[guest])
    ra.submit(conn, code, deck, ra.twelve, guest, order, impact)
    cat = arrive(conn, code, deck)
    ra.change_seat(conn, code, deck, host, "hand", seat=guest, newcomer=cat)
    r = ra.replay(load(conn, code), deck)
    assert cat in r.twelves and guest not in r.twelves
    order, impact = ra.suggestion(r.auction, r.team_of[host])
    ra.submit(conn, code, deck, ra.twelve, host, order, impact)
    assert load(conn, code).status == "complete"


# --- removing a person (Pro) -------------------------------------------------------------------

@pytest.mark.parametrize("seed", SEEDS)
def test_a_removed_person_s_franchise_is_a_computer_team_from_that_point(deck, clock, seeded, seed):
    """The lot just closed when the change is made must keep its price: the change lands
    where the room was waiting, never inside a lot every person was already done with."""
    seeded(seed)
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    pass_lots(conn, code, deck, [host, guest], 4)
    before = sales(conn, code, deck)
    ra.change_seat(conn, code, deck, host, "cpu", seat=guest)
    room = load(conn, code)
    assert guest not in room.players
    assert any(p.is_cpu and p.franchise == "CSK" for p in room.players.values())
    assert not team(conn, code, deck, "CSK").human
    # The lots before were played with CSK passing; replaying them with CSK as a computer
    # team from the start would sell them differently.
    assert sales(conn, code, deck)[:len(before)] == before
    # Only the host is waited on now: their pass ends each lot.
    pass_lots(conn, code, deck, [host], 3)
    ra._CACHE.clear()
    assert sales(conn, code, deck)[:len(before)] == before
    with pytest.raises(ra.AuctionRoomError):
        ra.submit(conn, code, deck, ra.pass_lot, guest, "lot")


def test_the_last_person_playing_cannot_be_removed(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", pro=True)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, "MI")
    rooms.choose_franchise(conn, room.code, guest, "CSK")
    rooms.set_host_watch(conn, room.code, host, True)          # the host runs it without a seat
    rooms.start_room(conn, room.code, host, deck)
    with pytest.raises(ra.AuctionRoomError, match="last person"):
        ra.change_seat(conn, room.code, deck, host, "cpu", seat=guest)


def test_a_removed_person_in_the_fill_round_is_picked_for_at_once(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    skip_to_end(conn, code, deck)
    for _ in range(400):
        r = ra.replay(load(conn, code), deck)
        if r.phase != "fill" or r.fill_team == r.team_of[guest]:
            break
        ra.submit(conn, code, deck, ra.fill, r.pid_of[r.fill_team], 0)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "fill" and r.fill_team == r.team_of[guest]
    ra.change_seat(conn, code, deck, host, "cpu", seat=guest)
    room = load(conn, code)
    r = ra.replay(room, deck)
    assert guest not in r.team_of and not team(conn, code, deck, "CSK").human
    # the computer team picked: nothing was recorded in Ben's name after he left
    at = next(i for i, m in enumerate(room.moves) if m.get("k") == ra.SEAT_CTL)
    assert not any(m.get("seat") == guest for m in room.moves[at + 1:])


# --- giving a computer team's franchise (Pro) -------------------------------------------------

@pytest.mark.parametrize("seed", SEEDS)
def test_a_newcomer_takes_over_a_computer_franchise_and_is_waited_on(deck, clock, seeded, seed):
    seeded(seed)
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    pass_lots(conn, code, deck, [host, guest], 4)
    before = sales(conn, code, deck)
    cat = arrive(conn, code, deck)
    ra.change_seat(conn, code, deck, host, "seat", newcomer=rooms.seat_handle(load(conn, code), cat),
                   franchise="RCB")
    room = load(conn, code)
    assert room.players[cat].franchise == "RCB" and not room.players[cat].is_cpu
    assert team(conn, code, deck, "RCB").human
    assert sales(conn, code, deck)[:len(before)] == before
    # Asha and Ben passing no longer end the lot: Cat has not answered.
    pass_lots(conn, code, deck, [host, guest], 1)
    r = ra.replay(load(conn, code), deck)
    if r.phase == "bid" and r.team_of[cat] not in r.passed and r.can_bid(r.auction.teams[r.team_of[cat]]) \
            and r.leader != r.team_of[cat]:
        assert not r.human_done(r.team_of[cat], r.flags)
    ra._CACHE.clear()
    assert sales(conn, code, deck)[:len(before)] == before


def test_only_a_computer_team_s_franchise_can_be_given(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    cat = arrive(conn, code, deck)
    with pytest.raises(ra.AuctionRoomError, match="computer team"):
        ra.change_seat(conn, code, deck, host, "seat", newcomer=cat, franchise="CSK")


# --- the reconstruction -----------------------------------------------------------------------

def test_the_seats_at_the_start_are_the_seats_now_with_every_change_undone():
    class P:
        def __init__(self, fr, cpu=False):
            self.franchise, self.is_cpu = fr, cpu

    class R:
        players = {"cat": P("CSK"), "dev": P("RCB"), "__cpu_MI__": P("MI", True)}
        moves = [{"k": "bid"},
                 {"k": ra.SEAT_CTL, "op": "cpu", "seat": "asha", "fr": "MI"},
                 {"k": "pause"},
                 {"k": "pass"},
                 {"k": ra.SEAT_CTL, "op": "hand", "seat": "ben", "to": "cat", "fr": "CSK"},
                 {"k": ra.SEAT_CTL, "op": "seat", "seat": "dev", "fr": "RCB"}]

    assert ra.humans_at_start(R) == {"asha": "MI", "ben": "CSK"}
    assert [q for q, _ in ra.seat_controls(R)] == [1, 2, 2]


# --- the places a change lands mid-stage ------------------------------------------------------

def fill_to_twelve(conn, code, deck):
    skip_to_end(conn, code, deck)
    for _ in range(400):
        r = ra.replay(load(conn, code), deck)
        if r.phase != "fill":
            return r
        ra.submit(conn, code, deck, ra.fill, r.pid_of[r.fill_team], 0)
    raise AssertionError("the fill round never ended")


def test_a_computer_team_takes_over_the_lot_on_the_block_at_once(deck, clock):
    """Removed mid-lot, the franchise bids at once with a computer team's limit: found on a
    lot where that limit is above the price, and CSK must then be in the bidding."""
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    for _ in range(40):
        room = load(conn, code)
        r = ra.replay(room, deck)
        assert r.phase == "bid"
        csk = next(t for t in r.auction.teams if t.short == "CSK")
        cap = ra.au.cpu_ceiling(csk, r.lot, room.seed, r.round_no)
        if (cap >= r.next_price and csk.may_buy(r.lot.card)
                and not r.human_done(r.team_of[host], r.flags)):
            ra.submit(conn, code, deck, ra.pass_lot, guest, "lot")
            ra.change_seat(conn, code, deck, host, "cpu", seat=guest)
            after = ra.replay(load(conn, code), deck)
            assert after.lot.index == r.lot.index                    # still open for Asha
            assert any(b.team == csk.index for b in after.bids)
            return
        pass_lots(conn, code, deck, [host, guest], 1)
    pytest.skip("no lot found where CSK's computer limit was above the price")


def test_a_removed_person_s_twelve_is_dropped_and_a_computer_one_used(deck, clock):
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    r = fill_to_twelve(conn, code, deck)
    assert r.phase == "twelve"
    order, impact = ra.suggestion(r.auction, r.team_of[guest])
    ra.submit(conn, code, deck, ra.twelve, guest, order, impact)
    ra.change_seat(conn, code, deck, host, "cpu", seat=guest)
    r = ra.replay(load(conn, code), deck)
    assert guest not in r.twelves and r.phase == "twelve"
    order, impact = ra.suggestion(r.auction, r.team_of[host])
    ra.submit(conn, code, deck, ra.twelve, host, order, impact)
    assert load(conn, code).status == "complete"


def test_a_removed_person_s_open_trade_offers_go_void(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", pro=True,
                                   trades=True)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    code = room.code
    rooms.choose_franchise(conn, code, host, "MI")
    rooms.choose_franchise(conn, code, guest, "CSK")
    rooms.start_room(conn, code, host, deck)
    r = fill_to_twelve(conn, code, deck)
    assert r.phase == "trade"
    a, b = r.team_of[guest], r.team_of[host]
    pair = next(((g, t) for g in r.auction.teams[a].squad for t in r.auction.teams[b].squad
                 if not r.offer_errors(a, b, g, t)), None)
    if pair is None:
        pytest.skip("no legal swap between the two squads")
    ra.submit(conn, code, deck, ra.offer, guest, host, pair[0].person_id, pair[1].person_id)
    ra.change_seat(conn, code, deck, host, "cpu", seat=guest)
    r = ra.replay(load(conn, code), deck)
    assert [o.state for o in r.offers] == ["void"]
    assert r.phase == "twelve"                  # one person left: nobody to trade with


def test_a_change_the_log_cannot_support_is_refused_on_replay(deck):
    """The replay checks each change against the seats as they then stand, so a log written
    wrongly can never quietly move a franchise."""
    humans = {"asha": "MI", "ben": "CSK"}
    bad = [
        {"k": ra.SEAT_CTL, "op": "cpu", "seat": "asha", "fr": "CSK"},    # Asha runs MI
        {"k": ra.SEAT_CTL, "op": "seat", "seat": "cat", "fr": "CSK"},    # CSK has Ben
        {"k": ra.SEAT_CTL, "op": "seat", "seat": "ben", "fr": "RCB"},    # Ben has a seat
        {"k": ra.SEAT_CTL, "op": "hand", "seat": "asha", "to": "ben", "fr": "MI"},
        {"k": ra.SEAT_CTL, "op": "hand", "seat": "ben", "to": "cat", "fr": "MI"},
        {"k": ra.SEAT_CTL, "op": "swap", "seat": "ben", "fr": "CSK"},
    ]
    for mv in bad:
        with pytest.raises(ra.AuctionRoomError):
            ra._replay(7, humans, [], deck, controls=[(0, mv)])
    ok = ra._replay(7, humans, [], deck,
                    controls=[(0, {"k": ra.SEAT_CTL, "op": "hand", "seat": "ben", "to": "cat",
                                   "fr": "CSK"})])
    assert "cat" in ok.team_of and "ben" not in ok.team_of


def test_a_newcomer_bids_for_themselves_on_the_lot_in_play(deck, clock):
    """Given RCB mid-lot while RCB leads, the computer team's limit goes with the computer
    team: when Asha outbids, nobody answers for Cat until Cat does."""
    conn = FakeConn()
    code, host, guest = started(conn, deck, pro=True)
    cat = arrive(conn, code, deck)
    for _ in range(60):
        room = load(conn, code)
        r = ra.replay(room, deck)
        assert r.phase == "bid"
        rcb = next(t for t in r.auction.teams if t.short == "RCB")
        mi = r.auction.teams[r.team_of[host]]
        cap = ra.au.cpu_ceiling(rcb, r.lot, room.seed, r.round_no)
        if r.leader == rcb.index and r.can_bid(mi) and cap >= ra.au.next_price(r.next_price):
            ra.change_seat(conn, code, deck, host, "seat", newcomer=cat, franchise="RCB")
            r = ra.replay(load(conn, code), deck)
            ra.submit(conn, code, deck, ra.bid, host, r.next_price, r.lot.index)
            after = ra.replay(load(conn, code), deck)
            assert after.lot.index == r.lot.index and after.leader == mi.index
            return
        pass_lots(conn, code, deck, [host, guest], 1)
    pytest.skip("no lot found where RCB led with room to go higher")


def test_no_two_scripts_on_the_room_page_declare_the_same_function():
    """Found by loading the page: room.js's first `roomSeats` replaced common.js's (A373's
    seat memory) -- a later script's function of the same name silently wins."""
    import collections
    import pathlib
    import re
    static = pathlib.Path(__file__).resolve().parents[1] / "web" / "static"
    html = (static / "room.html").read_text()
    seen = collections.defaultdict(list)
    for f in re.findall(r'<script[^>]+src="/static/([\w.-]+\.js)', html):
        for name in re.findall(r"^(?:async\s+)?function\s+(\w+)\s*\(", (static / f).read_text(),
                               re.M):
            seen[name].append(f)
    assert len(seen) > 100
    assert {k: v for k, v in seen.items() if len(v) > 1} == {}
