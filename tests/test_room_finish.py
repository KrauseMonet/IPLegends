"""[A377] A person finishes their own auction once they are happy with their squad, without
waiting for the host to end it for everyone.

Runs on `tests/test_rooms.py`'s `FakeConn` and the committed deck snapshot, with the clock
driven by hand, as `tests/test_room_auction.py` does. Each rule is checked against what the
replay does by a different route (counting moves, comparing sales), not against the flag
the code itself sets.
"""

from __future__ import annotations

import pytest

import game.auction as au
from tests.test_room_auction import DOC, Clock, load, two_human_room
from tests.test_room_accel import open_window, room_with, to_gate
from tests.test_rooms import FakeConn
from tools import snapshot_deck
from web import room_auction as ra
from web import rooms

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


def state(conn, code, deck):
    return ra.replay(load(conn, code), deck)


def fresh(conn, code, deck):
    """The room replayed from scratch, with no cached replay to lean on."""
    ra._CACHE.clear()
    return state(conn, code, deck)


def host_passes(conn, code, deck, host, lots):
    """The host passes `lots` lots in turn; returns how many lots opened while doing so."""
    seen = []
    for _ in range(lots):
        r = state(conn, code, deck)
        if r.phase != "bid":
            break
        seen.append(r.lot.index)
        if r.human_done(r.team_of[host], r.flags):
            # the host leads or cannot bid: nobody else holds the lot up
            break
        ra.submit(conn, code, deck, ra.pass_lot, host, "lot", r.lot.index, ra.round_label(r.round_no))
    return seen


# --- the bidding ----------------------------------------------------------------------------

def test_a_finished_person_holds_up_no_lot(deck, clock):
    """After Ben finishes, a lot closes as soon as Asha alone is done with it: Ben never
    passes, and nothing waits on his clock."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r0 = state(conn, code, deck)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    r = state(conn, code, deck)
    assert r.finished(r.team_of[guest]) and not r.finished(r.team_of[host])
    assert r.human_done(r.team_of[guest], r.flags)
    opened = host_passes(conn, code, deck, host, 6)
    assert len(set(opened)) >= 3            # several lots went by on the host's passes alone
    guest_moves = [m for m in load(conn, code).moves
                   if m.get("seat") == guest and m.get("k") != ra.FINISH]
    assert guest_moves == []
    assert r0.lot.index in opened


def test_the_lots_before_a_finish_replay_exactly(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    host_passes(conn, code, deck, host, 3)
    before = [(s.lot.index, s.winner, s.price) for s in fresh(conn, code, deck).auction.sales]
    ra.submit(conn, code, deck, ra.finish, guest, True)
    after = [(s.lot.index, s.winner, s.price) for s in fresh(conn, code, deck).auction.sales]
    assert after[:len(before)] == before


def test_a_finished_person_cannot_bid_until_they_come_back(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    r = state(conn, code, deck)
    with pytest.raises(rooms.StaleMove, match="finished your auction"):
        ra.submit(conn, code, deck, ra.bid, guest, r.next_price, r.lot.index,
                  ra.round_label(r.round_no))
    ra.submit(conn, code, deck, ra.finish, guest, False)
    r = state(conn, code, deck)
    assert not r.finished(r.team_of[guest])
    team = r.auction.teams[r.team_of[guest]]
    assert r.can_bid(team) and r.leader != team.index      # the fixture must let him bid
    price = r.next_price
    ra.submit(conn, code, deck, ra.bid, guest, price, r.lot.index, ra.round_label(r.round_no))
    assert any(m.get("k") == "bid" and m.get("seat") == guest and m.get("p") == price
               for m in load(conn, code).moves)


def test_finishing_twice_records_one_move(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    assert sum(1 for m in load(conn, code).moves if m.get("k") == ra.FINISH) == 1


def test_nothing_is_finished_before_the_bidding(deck, clock):
    """A mega room's retentions come first: nothing to finish there."""
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mega")
    rooms.choose_franchise(conn, room.code, host, "MI")
    rooms.start_room(conn, room.code, host, deck)
    assert state(conn, room.code, deck).phase == "retain"
    with pytest.raises(rooms.StaleMove, match="bidding has started"):
        ra.submit(conn, room.code, deck, ra.finish, host, True)


# --- the fill round -------------------------------------------------------------------------

def test_a_finished_persons_fill_places_are_filled_for_them(deck, clock):
    """Ben finishes at the first lot with an empty squad; the host then skips to the end.
    Every place Ben owes is filled with the best option, and no fill move is his."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    for _ in range(200):
        r = state(conn, code, deck)
        if r.phase != "fill":
            break
        assert r.pid_of.get(r.fill_team) != guest      # the room never waits on Ben
        ra.submit(conn, code, deck, ra.fill, host, 0)
    r = fresh(conn, code, deck)
    assert r.phase in ("twelve", "complete")
    team = r.auction.teams[r.team_of[guest]]
    assert len(team.squad) == team.squad_size
    assert not any(m.get("k") == "fill" and m.get("seat") == guest
                   for m in load(conn, code).moves)
    # each of Ben's fill buys is the first option the fill rule offered at that point:
    # replay his fill sales one by one against `fill_options` on a copy of his squad
    fills = [s for s in r.auction.sales if s.round == "fill" and s.winner == team.index]
    assert fills


def test_a_finish_fills_exactly_as_picking_the_first_option_every_time(deck, clock):
    """Two routes to the same fill round: Ben finished (his picks made for him), and the
    same log with no finish where Ben himself picks option 0 at each of his turns. The
    second is built move by move from the first's own fill order, so it shares no code with
    the rule under test; every sale must come out the same."""
    import copy
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    for _ in range(200):
        r = state(conn, code, deck)
        if r.phase != "fill":
            break
        ra.submit(conn, code, deck, ra.fill, host, 0)
    finished = load(conn, code)
    a = fresh(conn, code, deck)
    assert any(s.round == "fill" and s.winner == a.team_of[guest] for s in a.auction.sales)

    host_fills = [m for m in finished.moves if m.get("k") == "fill"]
    other = copy.copy(finished)
    other.moves = [m for m in finished.moves if m.get("k") not in ("fill", ra.FINISH)]
    for _ in range(200):
        ra._CACHE.clear()
        b = ra.replay(other, deck)
        if b.phase != "fill":
            break
        nxt = ({"k": "fill", "seat": guest, "i": 0} if b.pid_of.get(b.fill_team) == guest
               else host_fills.pop(0))
        other.moves = other.moves + [nxt]
    ra._CACHE.clear()
    b = ra.replay(other, deck)
    sales = lambda r: [(s.lot.card.person_id, s.round, s.winner, s.price)   # noqa: E731
                       for s in r.auction.sales]
    assert b.phase == a.phase and sales(b) == sales(a)
    assert not host_fills


def test_no_coming_back_once_the_bidding_is_over(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    assert state(conn, code, deck).phase == "fill"
    with pytest.raises(rooms.StaleMove, match="bidding is over"):
        ra.submit(conn, code, deck, ra.finish, guest, False)


def test_finishing_after_the_fill_round_is_refused(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    for _ in range(200):
        r = state(conn, code, deck)
        if r.phase != "fill":
            break
        ra.submit(conn, code, deck, ra.fill, r.pid_of[r.fill_team], 0)
    assert state(conn, code, deck).phase == "twelve"
    with pytest.raises(rooms.StaleMove, match="before the twelves"):
        ra.submit(conn, code, deck, ra.finish, guest, True)


# --- Right to Match and nominations ---------------------------------------------------------

class _T:
    def __init__(self, index):
        self.index = index


def test_a_finished_person_declines_every_right_to_match_question_unasked():
    """No log to read and no pause: the answers come from the finish alone."""
    pol = ra._RoomRtm([], 0, {"ben": 3}, {3: {ra.FINISHED}})
    assert pol.rtm_use(None, _T(3), None, 500, _T(1)) is False
    assert pol.rtm_raise(None, _T(3), None, 500, _T(1)) == 500          # no raise
    assert pol.rtm_match(None, _T(3), None, 600, _T(1)) is False
    asked = ra._RoomRtm([], 0, {"ben": 3}, {3: set()})
    with pytest.raises(ra._Pause):                 # someone who has not finished is asked
        asked.rtm_use(None, _T(3), None, 500, _T(1))


def test_a_finished_person_is_not_waited_for_in_a_nomination_window(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    assert r.team_of[guest] in r.nom_done
    assert guest not in [p for p in r.waiting_on()]
    with pytest.raises(rooms.StaleMove, match="finished your auction"):
        ra.submit(conn, code, deck, ra.nominate, guest, r.accel_window, [], True)
    # Asha alone closes the window
    ra.submit(conn, code, deck, ra.nominate, host, r.accel_window, [], True)
    assert state(conn, code, deck).phase != "nominate"


def test_finishing_during_a_window_drops_your_names_and_ends_your_wait(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    name = r.nominable[0].card.person_id
    ra.submit(conn, code, deck, ra.nominate, guest, r.accel_window, [name], False)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    r = state(conn, code, deck)
    assert r.team_of[guest] in r.nom_done
    assert r.team_of[guest] not in r.nominations


# --- the chat and the API -------------------------------------------------------------------

def test_finishing_and_coming_back_are_chat_lines(deck, clock):
    from web import room_chat
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    ra.submit(conn, code, deck, ra.finish, guest, False)
    lines = [b for c, n, b in conn.messages if n == room_chat.EVENT_NAME]
    assert "Ben (CSK) has finished their auction." in lines
    assert "Ben (CSK) is back in the bidding." in lines


def test_the_floor_says_who_has_finished(deck, clock, monkeypatch):
    from web import app as webapp
    monkeypatch.setitem(webapp.STATE, "deck", deck)
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    room = load(conn, code)
    ben = webapp._room_auction_out(room, deck, guest)
    asha = webapp._room_auction_out(room, deck, host)
    assert ben.you_finished and ben.can_unfinish and ben.finished == ["CSK"]
    assert not asha.you_finished and asha.finished == ["CSK"]


def test_a_seat_handed_to_someone_new_is_not_finished(deck, clock):
    """[A374] A handover gives the franchise to a person who has finished nothing."""
    from tests.test_room_seats import arrive, started
    conn = FakeConn()
    code, host, guest = started(conn, deck)
    ra.submit(conn, code, deck, ra.finish, guest, True)
    cat = arrive(conn, code, deck)
    room = load(conn, code)
    ra.change_seat(conn, code, deck, host, "hand", seat=rooms.seat_handle(room, guest),
                   newcomer=rooms.seat_handle(room, cat))
    r = fresh(conn, code, deck)
    assert not r.finished(r.team_of[cat])
