"""[A370] The 2027 mini auction's accelerated auction by nomination, in a room.

Runs on `tests/test_rooms.py`'s `FakeConn` and the committed deck snapshot, with the clock
driven by hand, as `tests/test_room_auction.py` does.
"""

from __future__ import annotations

import pytest

import game.auction as au
from tests.test_room_auction import DOC, Clock, load, run_to_the_end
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


def room_with(conn, deck, cutoff_index=5, humans=(("Asha", "MI"), ("Ben", "CSK")), start=True):
    """A mini room whose host set the cutoff in the lobby (by set number in calling order;
    None for off)."""
    (host_name, host_team), *rest = humans
    room, host = rooms.create_room(conn, "league", 30, host_name, game="mini")
    rooms.choose_franchise(conn, room.code, host, host_team)
    pids = [host]
    for name, team in rest:
        _, pid = rooms.join_room(conn, room.code, name, deck)
        rooms.choose_franchise(conn, room.code, pid, team)
        pids.append(pid)
    if cutoff_index is not None:
        r = rooms._load_room(conn, room.code)
        ra.set_accel(r, deck, host, sets(r, deck)[cutoff_index])
        rooms._save_room(conn, r)
    if start:
        rooms.start_room(conn, room.code, host, deck)
    return room.code, pids


def sets(room, deck):
    return ra.set_codes(ra._catalogue(room, deck))


def state(conn, code, deck):
    return ra.replay(load(conn, code), deck)


def to_gate(conn, code, deck):
    """The host skips the rest of the main round for everyone."""
    host = load(conn, code).host_id
    if state(conn, code, deck).phase == "bid":
        ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    r = state(conn, code, deck)
    assert r.phase == "accel_gate"
    return r


def open_window(conn, code, deck, secs=180):
    r = state(conn, code, deck)
    ra.submit(conn, code, deck, ra.accel_open, load(conn, code).host_id, r.accel_window + 1, secs)
    r = state(conn, code, deck)
    assert r.phase == "nominate"
    return r


def nominate(conn, code, deck, pid, names, done=True):
    r = state(conn, code, deck)
    ra.submit(conn, code, deck, ra.nominate, pid, r.accel_window, names, done)
    return state(conn, code, deck)


# --- the cutoff --------------------------------------------------------------------------------

def test_with_the_setting_off_the_room_plays_exactly_as_before(deck, clock):
    """A cutoff set and then cleared leaves no trace: the same log replays sale for sale,
    the unsold re-run and all."""
    conn = FakeConn()
    code, (host, _) = room_with(conn, deck, cutoff_index=None)
    done = run_to_the_end(conn, code, deck, clock)
    plain = ra.replay(done, deck)
    assert done.status == "complete"
    assert any(s.round == "accelerated" for s in plain.auction.sales)   # the re-run ran
    assert not getattr(plain.auction, "accel_lists", None)
    cleared = load(conn, code)
    cleared.moves = [{"k": ra.ACCEL_AT, "seat": host, "set": sets(cleared, deck)[3]},
                     {"k": ra.ACCEL_AT, "seat": host, "set": None}] + cleared.moves
    assert ra.accel_after(cleared) is None
    again = ra.replay(cleared, deck)
    sale = lambda s: (s.lot.card.person_id, s.round, s.winner, s.price)
    assert [sale(s) for s in again.auction.sales] == [sale(s) for s in plain.auction.sales]
    assert again.phase == plain.phase == "complete"


def test_the_cutoff_is_a_mini_room_setting_only(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    with pytest.raises(ra.AuctionRoomError):
        ra.set_accel(room, deck, host, "BA1")
    room.moves = [{"k": ra.ACCEL_AT, "seat": host, "set": "BA1"}]
    assert ra.accel_after(room) is None        # a stray cutoff in another game is ignored


def test_only_the_host_sets_the_cutoff_and_only_to_a_real_set(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck, cutoff_index=None, start=False)
    room = rooms._load_room(conn, code)
    with pytest.raises(ra.AuctionRoomError):
        ra.set_accel(room, deck, guest, sets(room, deck)[2])
    with pytest.raises(ra.AuctionRoomError):
        ra.set_accel(room, deck, host, "NOSUCH9")
    ra.set_accel(room, deck, host, sets(room, deck)[2])
    assert ra.accel_after(room) == sets(room, deck)[2]


def test_the_main_round_stops_after_the_chosen_set(deck, clock):
    conn = FakeConn()
    code, _ = room_with(conn, deck, cutoff_index=5)
    r = to_gate(conn, code, deck)
    order = ra.set_codes(r.auction.lots)
    cut = order.index(ra.accel_after(load(conn, code)))
    called = {order.index(s.lot.set_code) for s in r.auction.sales}
    assert called and max(called) == cut           # every set up to it called, none after
    upto = [x.index for x in r.auction.lots if order.index(x.set_code) <= cut]
    assert sorted(s.lot.index for s in r.auction.sales) == upto    # every lot of them, once
    assert all(s.round == "main" for s in r.auction.sales)
    assert r.accel_window == 0


def test_a_lobby_cutoff_survives_the_start_and_play_again(deck, clock):
    conn = FakeConn()
    code, _ = room_with(conn, deck, cutoff_index=4)
    room = load(conn, code)
    chosen = sets(room, deck)[4]
    assert ra.accel_after(room) == chosen and room.status == "auctioning"
    done = run_through(conn, code, deck, clock)
    assert done.status == "complete"
    rooms.play_again(conn, code, done.host_id)
    again = load(conn, code)
    assert again.status == "lobby" and ra.accel_after(again) == chosen
    assert [m["k"] for m in again.moves] == [ra.ACCEL_AT]


def test_a_pro_mini_room_with_a_cutoff_still_opens_into_its_pre_auction_stage(deck, clock,
                                                                              monkeypatch):
    monkeypatch.setattr(ra, "PRE_AUCTION_ON", True)     # conftest turns it off elsewhere
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mini", pro=True)
    rooms.choose_franchise(conn, room.code, host, "MI")
    r = rooms._load_room(conn, room.code)
    ra.set_accel(r, deck, host, sets(r, deck)[3])
    rooms._save_room(conn, r)
    rooms.start_room(conn, room.code, host, deck)
    room = load(conn, room.code)
    assert room.moves[0]["k"] == rooms.PRE_MARK and rooms.in_pre_auction(room)
    assert ra.accel_after(room) == sets(room, deck)[3]


def test_the_cutoff_moves_only_while_the_auction_is_short_of_it(deck, clock):
    conn = FakeConn()
    code, (host, _) = room_with(conn, deck, cutoff_index=6)
    room = load(conn, code)
    order = sets(room, deck)
    # still on set 1: earlier than the current set is refused, the current set or later is fine
    ra.submit(conn, code, deck, ra.set_accel, host, order[2])
    assert ra.accel_after(load(conn, code)) == order[2]
    ra.submit(conn, code, deck, ra.pass_lot, host, "set")       # set 1 done for everyone
    r = state(conn, code, deck)
    assert r.phase == "bid" and r.lot.set_code == order[1]
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.set_accel, host, order[0])
    ra.submit(conn, code, deck, ra.set_accel, host, order[1])
    to_gate(conn, code, deck)
    with pytest.raises(rooms.StaleMove):                         # decided: too late
        ra.submit(conn, code, deck, ra.set_accel, host, order[10])


# --- naming players -------------------------------------------------------------------------------

def test_nobody_may_name_more_than_fifteen(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    with pytest.raises(rooms.StaleMove):
        nominate(conn, code, deck, guest, ids[:16])
    r = nominate(conn, code, deck, guest, ids[:15], done=False)
    assert r.nominations[r.team_of[guest]] == ids[:15]
    # the replay refuses a log that holds more, however it was written
    room = load(conn, code)
    room.moves = room.moves + [{"k": ra.NOMINATE, "seat": host, "w": 1, "names": ids[:16],
                                "done": True}]
    with pytest.raises(ra.AuctionRoomError):
        ra.replay(room, deck)


def test_a_player_already_bought_cannot_be_named(deck, clock):
    conn = FakeConn()
    code, (host, _) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    sold = next(s.lot.card.person_id for s in r.auction.sales if s.winner is not None)
    assert sold not in {x.card.person_id for x in r.nominable}
    with pytest.raises(rooms.StaleMove):
        nominate(conn, code, deck, host, [sold])


def test_names_are_sealed_from_the_other_people(deck, clock):
    """Each seat sees its own list and how many are done -- never another person's names."""
    from web import app
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    nominate(conn, code, deck, host, ids[:3], done=True)
    room = load(conn, code)
    seen_by_guest = app._room_auction_out(room, deck, guest)
    seen_by_host = app._room_auction_out(room, deck, host)
    assert seen_by_host.accel.your_names == ids[:3] and seen_by_host.accel.you_done
    assert seen_by_guest.accel.your_names == [] and not seen_by_guest.accel.you_done
    assert seen_by_guest.accel.done == 1 and seen_by_guest.accel.people == 2
    blob = seen_by_guest.model_dump_json()
    for pid in ids[:3]:
        assert pid not in blob


def test_the_window_closes_once_everybody_is_done(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    r = nominate(conn, code, deck, host, ids[:2], done=True)
    assert r.phase == "nominate" and r.waiting_on() == [guest]
    r = nominate(conn, code, deck, guest, ids[1:4], done=False)   # changed, not done yet
    assert r.phase == "nominate"
    r = nominate(conn, code, deck, guest, ids[1:4], done=True)
    assert r.phase != "nominate"
    assert {r.auction.lots[i].card.person_id for i in r.auction.accel_lists[0]} >= set(ids[:4])


def test_when_time_runs_out_whatever_was_saved_counts(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck, secs=120)
    ids = [x.card.person_id for x in r.nominable]
    nominate(conn, code, deck, guest, ids[5:7], done=False)        # saved, never finished
    room = load(conn, code)
    clock.now = room.turn_started_at - 5                           # not yet
    rooms.room_state(conn, code, deck)
    assert state(conn, code, deck).phase == "nominate"
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    r = state(conn, code, deck)
    assert r.phase != "nominate"
    assert any(m.get("k") == ra.NOM_CLOSE for m in load(conn, code).moves)
    named = {r.auction.lots[i].card.person_id for i in r.auction.accel_lists[0]}
    assert set(ids[5:7]) <= named


def test_the_window_runs_for_the_time_the_host_chose(deck, clock):
    conn = FakeConn()
    code, _ = room_with(conn, deck)
    to_gate(conn, code, deck)
    clock.now += 7
    open_window(conn, code, deck, secs=300)
    assert load(conn, code).turn_started_at == pytest.approx(clock.now + 300)
    with pytest.raises(rooms.StaleMove):                           # not one of the choices
        ra.submit(conn, code, deck, ra.accel_open, load(conn, code).host_id, 2, 61)


def test_the_list_is_every_name_once_in_set_order(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    mine, theirs = [ids[30], ids[4], ids[12]], [ids[12], ids[4], ids[50]]
    nominate(conn, code, deck, host, mine)
    r = nominate(conn, code, deck, guest, theirs)
    listed = r.auction.accel_lists[0]
    assert listed == sorted(listed)                                # the official order
    assert len(listed) == len(set(listed))
    named = [r.auction.lots[i].card.person_id for i in listed]
    assert set(mine) | set(theirs) <= set(named)
    # the round calls exactly that list: first lot of it is on the block
    assert r.phase == "bid" and r.round_no == 1 and r.lot.index == listed[0]


def test_the_computer_franchises_name_by_need_and_never_by_what_people_named(deck, clock):
    """Their names are worked out from the auction as the window opens, so the list is
    exactly theirs plus the people's -- whatever the people named."""
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck, cutoff_index=3)
    r = to_gate(conn, code, deck)
    room = load(conn, code)
    eligible = r.auction.unsold
    cpu: set[str] = set()
    for t in r.auction.teams:
        names = ra.cpu_nominations(r.auction, t, eligible, room.seed, 1)
        if t.human:
            assert names == []
            continue
        assert len(names) <= min(ra.NOMINATE_MAX, t.open_places)
        assert all(t.may_buy(next(x for x in eligible if x.card.person_id == n).card)
                   for n in names)
        cpu |= set(names)
    assert cpu                                     # at a cutoff this early they want players
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    people = set(ids[-4:])                         # players the computer teams do not want
    nominate(conn, code, deck, host, ids[-4:-2])
    r = nominate(conn, code, deck, guest, ids[-2:])
    named = {r.auction.lots[i].card.person_id for i in r.auction.accel_lists[0]}
    assert named == cpu | people


def test_a_second_round_offers_only_who_is_still_unsold(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck, cutoff_index=3)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    nominate(conn, code, deck, host, ids[:6])
    nominate(conn, code, deck, guest, [])
    ra.submit(conn, code, deck, ra.pass_lot, host, "all")         # host skips the round
    r = state(conn, code, deck)
    assert r.phase == "accel_gate" and r.accel_window == 1
    r = open_window(conn, code, deck)
    sold = {s.lot.card.person_id for s in r.auction.sales if s.winner is not None}
    again = {x.card.person_id for x in r.nominable}
    assert again and not (again & sold)
    assert again == {x.card.person_id for x in r.auction.unsold}
    unsold_round_one = {r.auction.lots[i].card.person_id for i in r.auction.accel_lists[0]} - sold
    assert unsold_round_one <= again                               # unsold can be named again
    assert r.accel_window == 2


def test_a_late_move_cannot_land_in_the_next_round(deck, clock):
    """A bid or pass names its round: 'accelerated' is round one, 'accelerated-2' the next,
    so a click sent in round one never acts on the same player named again in round two."""
    assert [ra.round_label(i) for i in range(4)] == \
        ["main", "accelerated", "accelerated-2", "accelerated-3"]
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck, cutoff_index=3)
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    seed = load(conn, code).seed
    # a player no computer team would bid for in either round, so he is still unsold for
    # round two whatever the room's seed
    pid = next(x.card.person_id for x in reversed(r.nominable)
               if all(au.mini_ceiling(t, x, seed, w, r.auction.market) < x.base
                      for t in r.auction.teams if not t.human for w in (1, 2)))
    nominate(conn, code, deck, host, [pid])
    nominate(conn, code, deck, guest, [])
    r = state(conn, code, deck)
    while r.phase == "bid" and r.lot.card.person_id != pid:
        ra.submit(conn, code, deck, ra.pass_lot, host, "player")
        r = state(conn, code, deck)
    assert r.phase == "bid" and r.lot.card.person_id == pid and r.round_no == 1
    ra.submit(conn, code, deck, ra.pass_lot, host, "player")
    while state(conn, code, deck).phase == "bid":
        ra.submit(conn, code, deck, ra.pass_lot, host, "player")
    r = state(conn, code, deck)
    # the fixture needs him unsold: the least wanted player on the list nobody bids for
    assert r.phase == "accel_gate" and pid in {x.card.person_id for x in r.auction.unsold}
    r = open_window(conn, code, deck)
    nominate(conn, code, deck, host, [pid])
    r = nominate(conn, code, deck, guest, [])
    while r.phase == "bid" and r.lot.card.person_id != pid:
        ra.submit(conn, code, deck, ra.pass_lot, host, "player")
        r = state(conn, code, deck)
    assert r.phase == "bid" and r.round_no == 2 and r.lot.card.person_id == pid
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.pass_lot, guest, "lot", r.lot.index, "accelerated")
    ra.submit(conn, code, deck, ra.pass_lot, guest, "lot", r.lot.index, "accelerated-2")
    assert r.team_of[guest] in state(conn, code, deck).passed or \
        state(conn, code, deck).phase != "bid"


# --- the host's call ------------------------------------------------------------------------

def test_only_the_host_opens_names_or_finishes(deck, clock):
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.accel_open, guest, 1, 180)
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.accel_finish, guest)
    open_window(conn, code, deck)
    before = len(load(conn, code).moves)
    ra.submit(conn, code, deck, ra.accel_open, host, 1, 180)       # a resend: not a 2nd window
    assert len(load(conn, code).moves) == before


def test_finishing_goes_to_the_fill_round_and_the_room_completes(deck, clock):
    conn = FakeConn()
    code, (host, _) = room_with(conn, deck)
    to_gate(conn, code, deck)
    ra.submit(conn, code, deck, ra.accel_finish, host)
    r = state(conn, code, deck)
    assert r.phase in ("fill", "twelve")
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.accel_finish, host)
    room = settle(conn, code, deck, clock)
    assert room.status == "complete"
    for t in ra.replay(room, deck).auction.teams:
        assert au.MINI_SQUAD_MIN <= len(t.squad) <= t.squad_size


def test_an_absent_host_cannot_freeze_the_room(deck, clock):
    """The host's call waits ACCEL_GATE_SECONDS: names open by themselves the first time
    (with the standard time limit), the auction finishes by itself after that."""
    conn = FakeConn()
    code, (host, guest) = room_with(conn, deck)
    to_gate(conn, code, deck)
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    r = state(conn, code, deck)
    assert r.phase == "nominate" and r.accel_window == 1 and r.nom_seconds == ra.NOMINATE_DEFAULT
    nominate(conn, code, deck, host, [])
    nominate(conn, code, deck, guest, [])
    r = state(conn, code, deck)
    if r.phase == "bid":
        ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    r = state(conn, code, deck)
    assert r.phase == "accel_gate" and r.accel_window == 1
    room = load(conn, code)
    assert room.turn_started_at == pytest.approx(clock.now + ra.ACCEL_GATE_SECONDS, abs=1)
    clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    assert state(conn, code, deck).phase in ("fill", "twelve")


def test_a_whole_room_with_rounds_of_names_completes_with_legal_squads(deck, clock):
    conn = FakeConn()
    code, _ = room_with(conn, deck, cutoff_index=8)
    room = run_through(conn, code, deck, clock)
    assert room.status == "complete"
    r = ra.replay(room, deck)
    for t in r.auction.teams:
        assert au.MINI_SQUAD_MIN <= len(t.squad) <= t.squad_size
        assert t.overseas <= t.overseas_cap and t.purse >= 0


# --- helpers that drive a room to the end -----------------------------------------------------

def settle(conn, code, deck, clock):
    for _ in range(200):
        room = load(conn, code)
        if room.status != "auctioning":
            break
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    return load(conn, code)


def run_through(conn, code, deck, clock):
    """Everyone names a few players in one round, the host skips the bidding, then the
    host finishes; the clock settles the rest."""
    room = load(conn, code)
    host = room.host_id
    humans = [pid for pid, p in room.players.items() if not p.is_cpu]
    to_gate(conn, code, deck)
    r = open_window(conn, code, deck)
    ids = [x.card.person_id for x in r.nominable]
    for i, pid in enumerate(humans):
        nominate(conn, code, deck, pid, ids[i * 3:i * 3 + 3])
    if state(conn, code, deck).phase == "bid":
        ra.submit(conn, code, deck, ra.pass_lot, host, "all")
    if state(conn, code, deck).phase == "accel_gate":
        ra.submit(conn, code, deck, ra.accel_finish, host)
    return settle(conn, code, deck, clock)
