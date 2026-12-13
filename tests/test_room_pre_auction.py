"""[A363] The pre-auction stage: a mega or Pro mini room opens into retentions (and a mini
room's trades) with NO clock, people may join until the bidding starts, retentions can be
changed until then, and the first lot waits for the host's "Start bidding".

Runs on `tests/test_rooms.py`'s `FakeConn` and the committed deck, with the clock driven by
hand. Every other auction-room test keeps the timed flow (`conftest.pre_auction_off`),
which is also how a room opened before A363 plays.
"""

from __future__ import annotations

import pytest

import game.auction as au
from tests.test_rooms import FakeConn
from tools import snapshot_deck
from web import room_auction as ra
from web import rooms

PRE_AUCTION_TESTS = True

DOC = snapshot_deck.read_document()
pytestmark = pytest.mark.skipif(DOC is None, reason="no deck snapshot committed")
HOUR = 3600


@pytest.fixture(scope="module")
def deck():
    return snapshot_deck.deck_from(DOC)


class Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    return c


def load(conn, code):
    return rooms._load_room(conn, code, lock=False)


def replay(conn, code, deck):
    return ra.replay(load(conn, code), deck)


def mega(conn, deck, a="RCB", b="KKR"):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mega")
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, a)
    rooms.choose_franchise(conn, room.code, guest, b)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, host, guest


def pro_mini(conn, deck, teams=("MI", "KKR")):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mini", pro=True)
    rooms.choose_franchise(conn, room.code, host, teams[0])
    pids = [host]
    for i, short in enumerate(teams[1:]):
        room, pid = rooms.join_room(conn, room.code, f"P{i}", deck)
        rooms.choose_franchise(conn, room.code, pid, short)
        pids.append(pid)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, pids


def picks(r, pid, n, skip=0):
    """`n` retention picks of distinct players for `pid`, after skipping `skip` of them."""
    pool = r.pools[r.team_of[pid]]
    out, seen = [], set()
    for i, c in enumerate(pool):
        if c.person_id not in seen:
            seen.add(c.person_id)
            if len(seen) > skip:
                out.append(i)
        if len(out) == n:
            break
    return out


def go(conn, code, deck, action, pid, *args):
    return ra.submit(conn, code, deck, action, pid, *args)


def kept(r, pid):
    team = r.auction.teams[r.team_of[pid]]
    return [c.person_id for c in team.squad[:team.retained]]


# --- opening, and no clock ---------------------------------------------------------------

def test_a_mega_room_opens_into_retentions_with_no_clock(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    room = load(conn, code)
    assert room.moves[0] == {"k": rooms.PRE_MARK} and rooms.in_pre_auction(room)
    r = replay(conn, code, deck)
    assert r.phase == "retain" and sorted(r.waiting_on()) == sorted([host, guest])
    clock.now += 12 * HOUR
    rooms.room_state(conn, code, deck)
    assert load(conn, code).moves == [{"k": rooms.PRE_MARK}], "nobody's time ran out"


def test_a_move_hours_later_does_not_time_anybody_else_out(deck, clock):
    """Every move catches the room up with the clock first; before the bidding there is no
    clock to catch up with, so one person's retention never decides everyone else's."""
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    clock.now += 12 * HOUR
    go(conn, code, deck, ra.retain, host, [])
    assert replay(conn, code, deck).waiting_on() == [guest]


def test_a_poll_before_the_bidding_never_takes_the_lock(deck, clock, monkeypatch):
    conn = FakeConn()
    code, _, _ = mega(conn, deck)
    clock.now += HOUR
    monkeypatch.setattr(ra, "resolve", lambda *a, **k: pytest.fail("a pre-auction poll resolved"))
    rooms.room_state(conn, code, deck)


def test_once_everyone_has_retained_the_room_waits_for_the_host(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    r = replay(conn, code, deck)
    go(conn, code, deck, ra.retain, host, picks(r, host, 2))
    go(conn, code, deck, ra.retain, guest, picks(r, guest, 1))
    r = replay(conn, code, deck)
    assert r.phase == "gate" and r.waiting_on() == []
    assert len(kept(r, host)) == 2 and len(kept(r, guest)) == 1, "squads show the retentions"
    clock.now += 12 * HOUR
    rooms.room_state(conn, code, deck)
    assert replay(conn, code, deck).phase == "gate", "no clock opens the first lot"


def test_a_retention_can_be_changed_until_the_bidding_starts(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    r = replay(conn, code, deck)
    first, second = picks(r, guest, 1), picks(r, guest, 1, skip=1)
    go(conn, code, deck, ra.retain, host, [])
    go(conn, code, deck, ra.retain, guest, first)
    assert replay(conn, code, deck).phase == "gate"
    go(conn, code, deck, ra.retain, guest, second)          # changed at the gate
    r = replay(conn, code, deck)
    assert r.phase == "gate"
    assert kept(r, guest) == [r.pools[r.team_of[guest]][second[0]].person_id]
    go(conn, code, deck, ra.start_bidding, host)
    with pytest.raises(rooms.StaleMove):
        go(conn, code, deck, ra.retain, guest, first)


# --- joining, moving, leaving -----------------------------------------------------------

def test_a_late_arrival_takes_the_first_computer_franchise_and_is_waited_for(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    r = replay(conn, code, deck)
    go(conn, code, deck, ra.retain, host, [])
    go(conn, code, deck, ra.retain, guest, [])
    assert replay(conn, code, deck).phase == "gate"
    first_cpu = next(s for s, _ in au.FRANCHISES if s not in ("RCB", "KKR"))
    room, late = rooms.join_room(conn, code, "Cara", deck)
    assert room.players[late].franchise == first_cpu
    assert f"__cpu_{first_cpu}__" not in load(conn, code).players
    r = replay(conn, code, deck)
    assert r.phase == "retain" and r.waiting_on() == [late]


def test_a_late_arrival_may_switch_to_another_computer_franchise_only(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    _, late = rooms.join_room(conn, code, "Cara", deck)
    first = load(conn, code).players[late].franchise
    r = replay(conn, code, deck)
    go(conn, code, deck, ra.retain, late, picks(r, late, 1))
    with pytest.raises(rooms.RoomError, match="taken"):
        rooms.choose_franchise(conn, code, late, "KKR")               # a person holds it
    other = next(s for s, _ in au.FRANCHISES if s not in ("RCB", "KKR", first))
    rooms.choose_franchise(conn, code, late, other)
    room = load(conn, code)
    assert room.players[late].franchise == other
    assert room.players[f"__cpu_{first}__"].is_cpu, "the old franchise is a computer team again"
    assert late in replay(conn, code, deck).waiting_on(), \
        "a retention made for the old franchise is set aside"


def test_leaving_or_being_removed_hands_the_franchise_back(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    r = replay(conn, code, deck)
    go(conn, code, deck, ra.retain, guest, picks(r, guest, 2))
    _, late = rooms.join_room(conn, code, "Cara", deck)
    late_fr = load(conn, code).players[late].franchise
    rooms.leave_room(conn, code, late)
    rooms.kick_player(conn, code, host, guest)
    room = load(conn, code)
    assert room.players["__cpu_KKR__"].is_cpu and room.players[f"__cpu_{late_fr}__"].is_cpu
    r = replay(conn, code, deck)
    assert r.waiting_on() == [host], "the removed seat's retention went with it"
    with pytest.raises(rooms.RoomError, match="host"):
        rooms.kick_player(conn, code, host, host)


def test_after_the_bidding_starts_nobody_joins_moves_or_leaves(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    go(conn, code, deck, ra.start_bidding, host)
    # [A374] Joining now arrives WITHOUT a seat, for the host to give one: no franchise moves.
    room, cara = rooms.join_room(conn, code, "Cara", deck)
    assert cara not in room.players and cara in room.spectators
    with pytest.raises(rooms.RoomError):
        rooms.choose_franchise(conn, code, guest, "MI")
    with pytest.raises(rooms.RoomError):
        rooms.kick_player(conn, code, host, guest)


# --- the host's two buttons -------------------------------------------------------------

def test_locking_gives_a_no_show_what_a_computer_team_would_keep(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    go(conn, code, deck, ra.retain, host, [])
    before = replay(conn, code, deck)
    expected = ra.retention_suggestion(before, before.team_of[guest])
    with pytest.raises(rooms.StaleMove, match="only the host"):
        go(conn, code, deck, ra.lock_stage, guest)
    go(conn, code, deck, ra.lock_stage, host)
    last = load(conn, code).moves[-1]
    assert last == {"k": "retain", "seat": guest, "fr": "KKR", "picks": expected}
    assert replay(conn, code, deck).phase == "gate"


def test_start_bidding_closes_everything_and_starts_the_first_clock(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    with pytest.raises(rooms.StaleMove, match="only the host"):
        go(conn, code, deck, ra.start_bidding, guest)
    go(conn, code, deck, ra.start_bidding, host)            # nobody had retained yet
    room = load(conn, code)
    assert not rooms.in_pre_auction(room)
    assert room.moves[-1] == {"k": rooms.BID_START}
    assert ra.replay(room, deck).phase == "bid"
    from web import house_rules
    assert room.turn_started_at == pytest.approx(clock.now + house_rules.value(room, "lot_seconds"))
    with pytest.raises(rooms.StaleMove, match="already started"):
        go(conn, code, deck, ra.start_bidding, host)


# --- a Pro mini room ----------------------------------------------------------------------

def test_a_pro_mini_room_opens_into_trades_with_no_clock(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    assert replay(conn, code, deck).phase == "pretrade"
    clock.now += 12 * HOUR
    rooms.room_state(conn, code, deck)
    assert replay(conn, code, deck).phase == "pretrade"


def test_a_window_closed_by_everyone_cannot_be_reopened_by_a_late_arrival(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    go(conn, code, deck, ra.trade_ready, a, True)
    go(conn, code, deck, ra.trade_ready, b, True)
    assert load(conn, code).moves[-1] == {"k": "trade_close"}
    r = replay(conn, code, deck)
    assert r.phase == "preretain" and set(r.waiting_on()) == {a, b}
    _, late = rooms.join_room(conn, code, "Cara", deck)
    r = replay(conn, code, deck)
    assert r.phase == "preretain" and late in r.waiting_on()


def test_a_mini_retention_can_be_changed_at_the_gate(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    go(conn, code, deck, ra.lock_stage, a)                  # the host closes trades
    r = replay(conn, code, deck)
    mine = [c.person_id for c in r.preset.squads["MI"]]
    go(conn, code, deck, ra.pre_retain, a, [mine[0]], [])
    go(conn, code, deck, ra.pre_retain, b, [], [])
    assert replay(conn, code, deck).phase == "gate"
    go(conn, code, deck, ra.pre_retain, a, [mine[1]], [])
    r = replay(conn, code, deck)
    assert r.phase == "gate" and r.pre_retained[r.team_of[a]].release == (mine[1],)


def test_a_player_who_has_traded_cannot_leave_or_move(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    give = replay(conn, code, deck).preset.squads["KKR"][0].person_id
    go(conn, code, deck, ra.offer, b, a, give, None)
    with pytest.raises(rooms.RoomError, match="traded"):
        rooms.leave_room(conn, code, b)
    with pytest.raises(rooms.RoomError, match="traded"):
        rooms.choose_franchise(conn, code, b, "RR")


# --- the rest -----------------------------------------------------------------------------

def test_an_open_auction_has_no_pre_auction_stage(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    rooms.start_room(conn, room.code, host, deck)
    room = load(conn, room.code)
    assert not rooms.pre_flow(room) and ra.replay(room, deck).phase == "bid"


def test_the_replay_cache_tells_the_two_flows_apart(deck, clock, monkeypatch):
    """Same code, seed and move count, different flows: never one cached answer for both."""
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    pre_room = load(conn, code)
    timed = load(conn, code)
    r = ra.replay(pre_room, deck)
    timed.moves = [{"k": "retain", "seat": host, "fr": "RCB", "picks": []}]
    assert len(timed.moves) == len(pre_room.moves)
    assert sorted(r.waiting_on()) == sorted([host, guest])
    assert ra.replay(timed, deck).waiting_on() == [guest]


def test_a_host_away_past_the_time_can_be_replaced_before_the_bidding(deck, clock):
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    room = load(conn, code)
    room.scheduled_at = clock.now - 20 * 60
    room.presence = {}
    assert rooms.host_away(room)
    go(conn, code, deck, ra.start_bidding, host)
    room = load(conn, code)
    room.scheduled_at = clock.now - 20 * 60
    assert not rooms.host_away(room), "once the bidding runs the host is not replaced"


# --- a real Postgres: the unique franchise index (migration 033) ---------------------------

import os  # noqa: E402

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")


@pytest.mark.skipif(not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway database")
def test_joining_switching_and_leaving_respect_the_franchise_index(deck, clock):
    """Two seats may never hold one franchise, and Postgres checks that row by row, so the
    order of each write matters: a computer seat's row goes before a person takes its
    franchise, and a person's old franchise is free before a computer team gets it back."""
    import psycopg
    conn = psycopg.connect(SCRATCH, autocommit=True)
    code = None
    try:
        code, host, guest = mega(conn, deck)
        _, late = rooms.join_room(conn, code, "Cara", deck)
        first = load(conn, code).players[late].franchise
        other = next(s for s, _ in au.FRANCHISES if s not in ("RCB", "KKR", first))
        rooms.choose_franchise(conn, code, late, other)
        rooms.leave_room(conn, code, late)
        rows = conn.execute("select franchise, count(*) from room_players where room_code = %s "
                            "group by franchise", (code,)).fetchall()
        assert len(rows) == len(au.FRANCHISES) and all(n == 1 for _, n in rows)
        assert ra.replay(load(conn, code), deck).phase == "retain"
    finally:
        if code:
            conn.execute("delete from rooms where code = %s", (code,))
        conn.close()


@pytest.mark.skipif(not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway database")
def test_an_open_room_stays_on_the_join_list_until_the_bidding_starts(deck):
    """The list's SQL, against Postgres: lobby rooms as before, a room in its pre-auction
    stage too (counting people, not computer teams), and not once the bidding has started."""
    import psycopg
    conn = psycopg.connect(SCRATCH, autocommit=True)
    code = None
    try:
        room, host = rooms.create_room(conn, "league", 30, "Asha", game="mega", is_open=True)
        code = room.code
        rooms.start_room(conn, code, host, deck)
        listed = {o.code: o for o in rooms.list_open_rooms(conn)}
        assert code in listed and listed[code].seats_filled == 1
        ra.submit(conn, code, deck, ra.start_bidding, host)
        assert code not in {o.code for o in rooms.list_open_rooms(conn)}
    finally:
        if code:
            conn.execute("delete from rooms where code = %s", (code,))
        conn.close()


def test_a_resent_lock_never_locks_the_next_stage(deck, clock):
    conn = FakeConn()
    code, (a, b) = pro_mini(conn, deck)
    go(conn, code, deck, ra.lock_stage, a, "pretrade")
    assert replay(conn, code, deck).phase == "preretain"
    with pytest.raises(rooms.StaleMove, match="already locked"):
        go(conn, code, deck, ra.lock_stage, a, "pretrade")       # the resent copy
    assert replay(conn, code, deck).phase == "preretain", "retentions are still open"


def test_the_speed_waits_for_the_bidding(deck, clock):
    """[A369] Nothing is timed before the bidding, and a speed move from the host there
    would count as a move of the host's, which stops a traded seat leaving (A363)."""
    conn = FakeConn()
    code, host, guest = mega(conn, deck)
    with pytest.raises(ra.AuctionRoomError, match="before the bidding"):
        ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    assert load(conn, code).moves == [{"k": rooms.PRE_MARK}]
