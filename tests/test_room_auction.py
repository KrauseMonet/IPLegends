"""Auction rooms (A139): several people and the computer franchises bidding live.

Runs on `tests/test_rooms.py`'s `FakeConn` and the committed deck snapshot, with the clock
driven by hand so a lot's fifteen seconds cost nothing.
"""

from __future__ import annotations

import pytest

import game.auction as au
from etl.feasibility import order_errors
from tests.test_rooms import FakeConn
from tools import snapshot_deck
from web import room_auction as ra
from web import rooms

DOC = snapshot_deck.read_document()
pytestmark = pytest.mark.skipif(DOC is None, reason="no deck snapshot committed")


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


def two_human_room(conn, deck, clock, a="MI", b="CSK"):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, a)
    rooms.choose_franchise(conn, room.code, guest, b)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, host, guest


def load(conn, code):
    return rooms._load_room(conn, code, lock=False)


def skip_to_end(conn, code, deck):
    """[A171] The host skips to the end for the whole room (players no longer can)."""
    room = load(conn, code)
    if ra.replay(room, deck).phase == "bid":
        ra.submit(conn, code, deck, ra.pass_lot, room.host_id, "all")


def legacy_skip_set(conn, code, deck, pid):
    """One player's own Skip set, as logs written before A171 hold it. No route records
    this any more, so it is appended directly; the replay must still read it."""
    room = load(conn, code)
    r = ra.replay(room, deck)
    ra.record(room, deck, {"k": "pass_set", "seat": pid, "lot": r.lot.index, "r": r.round_no})
    rooms._save_room(conn, room)


# --- the lobby ----------------------------------------------------------------------------

def test_an_auction_room_is_league_only(conn=None):
    conn = FakeConn()
    with pytest.raises(rooms.RoomError):
        rooms.create_room(conn, "cup", 30, "Asha", game="auction")
    room, _ = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    assert room.game == "auction"


def test_two_seats_cannot_hold_the_same_franchise(deck):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, "MI")
    with pytest.raises(rooms.RoomError):
        rooms.choose_franchise(conn, room.code, guest, "MI")


class Fixed:
    """An rng whose `sample` returns a scripted sequence of draws, one per call."""
    def __init__(self, *draws):
        self.draws = list(draws)
        self.calls = 0

    def sample(self, pool, n):
        self.calls += 1
        out = self.draws.pop(0)
        assert len(out) == n and set(out) <= set(pool)
        return list(out)


def three_in_lobby(conn, deck):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    _, ben = rooms.join_room(conn, room.code, "Ben", deck)
    _, cat = rooms.join_room(conn, room.code, "Cat", deck)
    return room.code, host, ben, cat


def test_the_host_hands_everyone_a_distinct_random_franchise(deck):
    conn = FakeConn()
    code, host, ben, cat = three_in_lobby(conn, deck)
    rooms.choose_franchise(conn, code, ben, "RR")   # overwritten, not kept
    rooms.randomise_franchises(conn, code, host, rng=Fixed(["KKR", "MI", "CSK"]))
    held = {pid: p.franchise for pid, p in load(conn, code).players.items()}
    assert held == {host: "KKR", ben: "MI", cat: "CSK"}


def test_a_reroll_never_hands_back_the_same_assignment(deck):
    conn = FakeConn()
    code, host, ben, cat = three_in_lobby(conn, deck)
    rooms.randomise_franchises(conn, code, host, rng=Fixed(["KKR", "MI", "CSK"]))
    rng = Fixed(["KKR", "MI", "CSK"], ["MI", "KKR", "CSK"])
    rooms.randomise_franchises(conn, code, host, rng=rng)
    assert rng.calls == 2
    held = [load(conn, code).players[p].franchise for p in (host, ben, cat)]
    assert held == ["MI", "KKR", "CSK"]


def test_only_the_host_randomises_and_only_in_an_auction_lobby(deck, clock):
    conn = FakeConn()
    code, host, ben, cat = three_in_lobby(conn, deck)
    with pytest.raises(rooms.RoomError, match="only the host"):
        rooms.randomise_franchises(conn, code, ben)
    assert all(p.franchise is None for p in load(conn, code).players.values())
    draft, dhost = rooms.create_room(conn, "league", 30, "Asha")
    with pytest.raises(rooms.RoomError, match="auction"):
        rooms.randomise_franchises(conn, draft.code, dhost)
    started, shost, _ = two_human_room(conn, deck, clock)
    with pytest.raises(rooms.RoomError, match="lobby"):
        rooms.randomise_franchises(conn, started, shost)


def test_a_randomised_room_starts_with_those_franchises(deck, clock):
    conn = FakeConn()
    code, host, ben, cat = three_in_lobby(conn, deck)
    rooms.randomise_franchises(conn, code, host, rng=Fixed(["PBKS", "DC", "SRH"]))
    rooms.start_room(conn, code, host, deck)
    room = load(conn, code)
    assert [room.players[p].franchise for p in (host, ben, cat)] == ["PBKS", "DC", "SRH"]
    assert sorted(p.franchise for p in room.players.values()) == sorted(s for s, _ in au.FRANCHISES)


def test_a_draft_room_has_no_franchises(deck):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha")
    with pytest.raises(rooms.RoomError):
        rooms.choose_franchise(conn, room.code, host, "MI")


def test_starting_fills_the_other_eight_franchises_with_computer_bidders(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = load(conn, code)
    assert room.status == "auctioning"
    assert sorted(p.franchise for p in room.players.values()) == sorted(s for s, _ in au.FRANCHISES)
    cpus = [p for p in room.players.values() if p.is_cpu]
    assert len(cpus) == 8 and all(p.name == dict(au.FRANCHISES)[p.franchise] for p in cpus)
    assert room.turn_started_at == pytest.approx(clock.now + ra.LOT_SECONDS)


# --- a lot ---------------------------------------------------------------------------------

def test_a_bid_must_name_the_price_it_raises_to(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    stale = r.bids[-1].price if r.bids else r.lot.base - 5
    # "outbid" specifically: the replay would refuse a stale bid anyway, but only this
    # check says why, and it is the message a player in a live room actually sees.
    with pytest.raises(ra.AuctionRoomError, match="outbid"):
        ra.submit(conn, code, deck, ra.bid, host, stale)


def test_the_computer_teams_answer_a_human_bid_at_once(deck, clock):
    """Exactly the reply the engine gives, not merely "something happened": the first
    version of this test accepted either the human leading OR a reply, and so passed with
    the computer teams never replying at all. It now waits for a lot the computer teams
    are keen on and checks the whole exchange against `continue_bidding`."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    for _ in range(40):
        r = ra.replay(load(conn, code), deck)
        auto = {t.index: au.cpu_ceiling(t, r.lot, r.auction.seed, r.round_no, r.auction.mega)
                for t in r.auction.teams if not t.human}
        if r.can_bid(r.auction.teams[r.team_of[host]]) \
                and max(auto.values()) > au.next_price(r.next_price):
            break
        for pid in (host, guest):
            ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    else:
        pytest.skip("no contested lot in 40")
    ra.submit(conn, code, deck, ra.bid, host, r.next_price)
    after = ra.replay(load(conn, code), deck)
    assert after.lot.index == r.lot.index, "the guest has not decided, so the lot is open"
    expected = au.continue_bidding(r.lot, r.bids + [au.Bid(r.team_of[host], r.next_price)],
                                   auto, r.auction.seed, r.round_no)
    assert after.bids == expected
    assert after.leader != r.team_of[host], "a computer team wanted him more"


def test_a_lot_closes_the_moment_every_human_is_done(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    first = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.pass_lot, host, "lot")
    mid = ra.replay(load(conn, code), deck)
    assert mid.lot.index == first.lot.index, "one human still to decide"
    ra.submit(conn, code, deck, ra.pass_lot, guest, "lot")
    after = ra.replay(load(conn, code), deck)
    assert (after.lot.index, after.round_no) != (first.lot.index, first.round_no)
    assert not any(m.get("k") == "close" for m in load(conn, code).moves), \
        "an early close is derived from the log, never recorded"


def _rejoin_scenario(conn, deck, code, host, guest):
    """Walk lots with the guest always skipping the set, until one where the guest bids
    back in and the host then takes the lead. Returns the replay at that moment, with the
    lot still on screen, or None. Re-skipping before every lot means the guest is always
    under a Skip when he bids, which is the case room KF3LLG lost."""
    h, g = None, None
    for _ in range(60):
        r = ra.replay(load(conn, code), deck)
        if r.phase != "bid":
            return None
        h, g = r.team_of[host], r.team_of[guest]
        if r.skipping(g) is None:
            legacy_skip_set(conn, code, deck, guest)
            r = ra.replay(load(conn, code), deck)
            if r.phase != "bid" or r.skipping(g) is None:
                continue                       # the skip closed that lot; next one
        lot = r.lot.index
        assert r.skipping(g) == "set" and r.human_done(g, r.flags)
        if r.can_bid(r.auction.teams[g]) and r.leader != g:
            ra.submit(conn, code, deck, ra.bid, guest, r.next_price)
            r = ra.replay(load(conn, code), deck)
            if r.phase == "bid" and r.lot.index == lot and r.leader == g \
                    and r.can_bid(r.auction.teams[h]):
                ra.submit(conn, code, deck, ra.bid, host, r.next_price)
                r = ra.replay(load(conn, code), deck)
                if r.phase == "bid" and r.lot.index == lot and r.leader == h:
                    return r
        r = ra.replay(load(conn, code), deck)
        if r.phase == "bid" and r.lot.index == lot:
            for pid in (host, guest):
                if not r.human_done(r.team_of[pid], r.flags):
                    ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
                    r = ra.replay(load(conn, code), deck)
                    if r.phase != "bid" or r.lot.index != lot:
                        break
    return None


def test_bidding_after_a_skip_puts_you_back_in(deck, clock):
    """[A170] A Skip used to stand while the same player kept bidding, so the moment the
    other side took the lead every human counted as done and the lot was hammered with no
    chance to answer: room KF3LLG lost lots 8, 14, 16 and 29 that way (on lot 14 the guest
    bid four times, the host bid once, and it sold on the spot)."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = _rejoin_scenario(conn, deck, code, host, guest)
    assert r is not None, "never found a lot where the guest bid back in and was outbid"
    g = r.team_of[guest]
    assert r.skipping(g) is None
    assert not r.human_done(g, r.flags), "outbid, so the room must wait on the guest"
    assert r.leader == r.team_of[host]


def test_a_log_written_before_a_bid_could_undo_a_skip_still_replays(deck, clock):
    """Back then the lot closed the moment the bidder led and nothing was recorded, so the
    next move is for a later lot. That must read as the lot having closed -- a finished
    room (KF3LLG is one) is replayed every time its results are shown. A move for an
    EARLIER lot is still a corrupt log and still refused."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = _rejoin_scenario(conn, deck, code, host, guest)
    assert r is not None
    room = load(conn, code)
    lot, rn, leader, price = r.lot.index, r.round_no, r.leader, r.bids[-1].price
    old_log = room.moves + [{"k": "pass", "seat": host, "lot": lot + 1, "r": rn}]
    humans = {pid: p.franchise for pid, p in room.players.items() if not p.is_cpu}
    replayed = ra._replay(room.seed, humans, old_log, deck, False)
    sale = next(x for x in replayed.auction.sales if x.lot.index == lot)
    assert (sale.winner, sale.price) == (leader, price)
    assert replayed.lot.index > lot
    corrupt = room.moves + [{"k": "pass", "seat": host, "lot": lot - 1, "r": rn}]
    with pytest.raises(ra.AuctionRoomError, match="another lot"):
        ra._replay(room.seed, humans, corrupt, deck, False)


@pytest.mark.parametrize("scope", ["set", "all"])
def test_only_the_host_can_skip_ahead(deck, clock, scope):
    """[A171] Skipping a set or to the end moves the whole room on, so a player who is not
    the host is refused and nothing is recorded."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    before = list(load(conn, code).moves)
    with pytest.raises(ra.AuctionRoomError, match="only the host"):
        ra.submit(conn, code, deck, ra.pass_lot, guest, scope)
    assert load(conn, code).moves == before


def test_the_host_skipping_a_set_skips_it_for_everybody(deck, clock):
    """Every human passes the rest of the set at once, so the whole set resolves in the
    one request and the room lands on the next set -- nobody is left half-in it."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    skipped = r.lot.set_code
    ra.submit(conn, code, deck, ra.pass_lot, host, "set")
    after = ra.replay(load(conn, code), deck)
    assert after.phase != "bid" or after.lot.set_code != skipped
    rest = [x for x in r.auction.lots if x.set_code == skipped]
    assert all(any(s.lot.index == x.index for s in after.auction.sales) for x in rest)
    assert [m["k"] for m in load(conn, code).moves] == ["skip_set"]


def test_a_bid_tops_the_clock_up_and_a_new_lot_restarts_it(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    before = load(conn, code).turn_started_at
    clock.now += 12                                   # 3 s left, under the bid window
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.bid, host, r.next_price)
    after = ra.replay(load(conn, code), deck)
    room = load(conn, code)
    if after.lot.index == r.lot.index:
        assert room.turn_started_at == pytest.approx(clock.now + ra.BID_WINDOW)
        assert room.turn_started_at > before
    else:
        assert room.turn_started_at == pytest.approx(clock.now + ra.LOT_SECONDS)


def test_rapid_bids_never_run_the_clock_past_its_window(deck, clock):
    """[A158] Adding time per bid let a fast bidding war push the deadline out without
    limit. A bid only tops the clock up, so however many land, at most LOT_SECONDS (or
    BID_WINDOW after the latest bid) is ever left."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    lot = ra.replay(load(conn, code), deck).lot.index
    bids = 0
    for _ in range(12):
        r = ra.replay(load(conn, code), deck)
        if r.phase != "bid" or r.lot.index != lot:
            break
        pid = next((p for p in (host, guest) if r.team_of[p] != r.leader
                    and r.can_bid(r.auction.teams[r.team_of[p]])), None)
        if pid is None:
            break
        ra.submit(conn, code, deck, ra.bid, pid, r.next_price)
        bids += 1
        clock.now += 0.5
        left = load(conn, code).turn_started_at - clock.now
        assert left <= ra.LOT_SECONDS
    assert bids >= 4, "the fixture never got a bidding war going"


def test_the_clock_closes_a_lot_nobody_finished(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    first = ra.replay(load(conn, code), deck)
    clock.now += ra.LOT_SECONDS + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    room = load(conn, code)
    assert room.moves[-1] == {"k": "close", "lot": first.lot.index, "r": first.round_no}
    assert ra.replay(room, deck).lot.index != first.lot.index


def test_a_limit_bids_for_its_owner_up_to_it_and_no_further(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    cap = r.next_price + 300
    ra.submit(conn, code, deck, ra.limit, host, cap)
    ra.submit(conn, code, deck, ra.pass_lot, guest, "lot")
    room = load(conn, code)
    rr = ra.replay(room, deck)
    sale = next(s for s in rr.auction.sales if s.lot.index == r.lot.index)
    mi = rr.team_of[host]
    assert all(b.price <= cap for b in sale.bids if b.team == mi)
    assert any(b.team == mi for b in sale.bids)


def test_a_limit_once_set_cannot_be_lowered(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.limit, host, r.next_price + 500)
    r2 = ra.replay(load(conn, code), deck)
    if r2.phase == "bid" and r2.lot.index == r.lot.index:
        with pytest.raises(ra.AuctionRoomError):
            ra.submit(conn, code, deck, ra.limit, host, r.next_price + 100)


def test_someone_not_seated_cannot_bid(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    with pytest.raises(ra.AuctionRoomError):
        ra.submit(conn, code, deck, ra.bid, "__cpu_RCB__", r.next_price)


# --- the whole room ------------------------------------------------------------------------

def run_to_the_end(conn, code, deck, clock):
    """Both humans pass on everything; the clock settles the fill round and the twelves."""
    skip_to_end(conn, code, deck)
    for _ in range(80):
        room = load(conn, code)
        if room.status != "auctioning":
            break
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    return load(conn, code)


def test_a_room_whose_humans_skip_everything_still_completes_with_legal_twelves(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = run_to_the_end(conn, code, deck, clock)
    assert room.status == "complete"
    sides = rooms.room_sides(room, deck)
    assert len(sides) == 10
    r = ra.replay(room, deck)
    for pid, player, order, impact in sides:
        team = next(t for t in r.auction.teams if t.short == player.franchise)
        assert len(team.squad) == au.SQUAD_SIZE
        assert order_errors(order, impact, team.squad) == []


def test_a_human_s_chosen_twelve_is_the_one_that_plays(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    skip_to_end(conn, code, deck)
    for _ in range(80):
        room = load(conn, code)
        r = ra.replay(room, deck)
        if r.phase == "twelve":
            break
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    order, impact = ra.suggestion(r.auction, r.team_of[host])
    order[0], order[1] = order[1], order[0]           # a legal swap of the openers
    ra.submit(conn, code, deck, ra.twelve, host, order, impact)
    with pytest.raises(ra.AuctionRoomError):
        ra.submit(conn, code, deck, ra.twelve, host, order, impact)
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    room = load(conn, code)
    assert room.status == "complete"
    side = next(s for s in rooms.room_sides(room, deck) if s[0] == host)
    squad = ra.replay(room, deck).auction.teams[ra.replay(room, deck).team_of[host]].squad
    assert side[2] == [squad[i] for i in order]


def test_replaying_the_log_from_scratch_gives_the_same_auction(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.bid, host, r.next_price)
    ra.submit(conn, code, deck, ra.pass_lot, host, "set")
    room = load(conn, code)
    cached = ra.replay(room, deck)
    ra._CACHE.clear()
    fresh = ra.replay(room, deck)
    assert [(s.lot.index, s.winner, s.price) for s in cached.auction.sales] == \
        [(s.lot.index, s.winner, s.price) for s in fresh.auction.sales]
    assert (cached.lot.index, cached.bids) == (fresh.lot.index, fresh.bids)


# --- mega rooms: retentions and Right to Match [A140] -------------------------------------

def mega_room(conn, deck, clock, a="RCB", b="KKR"):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mega")
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, a)
    rooms.choose_franchise(conn, room.code, guest, b)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, host, guest


def distinct(pool, n):
    out, seen = [], set()
    for i, c in enumerate(pool):
        if c.person_id not in seen:
            seen.add(c.person_id)
            out.append(i)
        if len(out) == n:
            break
    return out


def test_a_mega_room_opens_on_retentions_for_every_human(deck, clock):
    conn = FakeConn()
    code, host, guest = mega_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "retain" and sorted(r.waiting_on()) == sorted([host, guest])
    assert load(conn, code).turn_started_at == pytest.approx(clock.now + ra.RETAIN_SECONDS)
    for pid in (host, guest):
        team = r.auction.teams[r.team_of[pid]]
        assert all(au.franchise_of(c) == team.franchise for c in r.pools[team.index])


def test_a_shared_legend_goes_to_the_franchise_with_his_better_season(deck, clock):
    """[A141] Gayle's best RCB season rates 99, his best KKR season 87. Ben (KKR) asks
    FIRST and claims a season rated higher than the one Asha (RCB) claims -- so neither
    first-come nor comparing the claimed seasons would give him to RCB. Only the rule as
    ratified (each franchise's best season of him) does."""
    conn = FakeConn()
    code, host, guest = mega_room(conn, deck, clock)      # Asha RCB, Ben KKR
    r = ra.replay(load(conn, code), deck)
    rcb, kkr = r.team_of[host], r.team_of[guest]
    gayle_rcb_2014 = next(i for i, c in enumerate(r.pools[rcb])
                          if c.name == "Chris Gayle" and c.season_year == 2014)
    gayle_kkr = next(i for i, c in enumerate(r.pools[kkr]) if c.name == "Chris Gayle")
    other_kkr = next(i for i, c in enumerate(r.pools[kkr]) if c.name != "Chris Gayle")
    assert r.pools[kkr][gayle_kkr].display > r.pools[rcb][gayle_rcb_2014].display
    ra.submit(conn, code, deck, ra.retain, guest, [gayle_kkr, other_kkr])   # Ben first
    ra.submit(conn, code, deck, ra.retain, host, [gayle_rcb_2014])          # sealed: accepted
    after = ra.replay(load(conn, code), deck)
    rcb_t, kkr_t = after.auction.teams[rcb], after.auction.teams[kkr]
    assert "Chris Gayle" in [c.name for c in rcb_t.squad[:rcb_t.retained]]
    assert "Chris Gayle" not in [c.name for c in kkr_t.squad]
    # Ben keeps his other pick, at the FIRST slab now, and the lost place is a card.
    assert kkr_t.retained == 1 and kkr_t.paid[0] == au.RETENTION_SLABS[0]
    assert kkr_t.rtm == au.RTM_PLACES - 1
    assert [(c.name, w) for c, w in after.retention_lost[kkr]] == [("Chris Gayle", rcb)]


def test_retentions_charge_the_slabs_and_the_rest_become_cards(deck, clock):
    conn = FakeConn()
    code, host, guest = mega_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.retain, host, distinct(r.pools[r.team_of[host]], 2))
    ra.submit(conn, code, deck, ra.retain, guest, [])
    r = ra.replay(load(conn, code), deck)
    rcb, kkr = r.auction.teams[r.team_of[host]], r.auction.teams[r.team_of[guest]]
    assert rcb.paid[:2] == list(au.RETENTION_SLABS[:2]) and rcb.rtm == au.RTM_PLACES - 2
    assert kkr.retained == 0 and kkr.rtm == au.RTM_PLACES
    assert not {c.person_id for c in rcb.squad} & {lot.card.person_id for lot in r.auction.lots}


def test_a_retention_nobody_submits_is_what_a_computer_team_would_keep(deck, clock):
    conn = FakeConn()
    code, host, guest = mega_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.retain, host, [])
    before = ra.replay(load(conn, code), deck)
    expected = ra.retention_suggestion(before, before.team_of[guest])
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    # [A363] a retention names the franchise it was made for
    fr = before.auction.teams[before.team_of[guest]].short
    assert load(conn, code).moves[-1] == {"k": "retain", "seat": guest, "fr": fr,
                                          "picks": expected}


def walk_to_rtm(conn, code, deck, host, guest, clock, kinds=("rtm_use",)):
    """Both humans pass lot by lot until a Right to Match question in `kinds` appears."""
    for _ in range(600):
        r = ra.replay(load(conn, code), deck)
        if r.phase in kinds:
            return r
        if r.phase != "bid":
            return None
        for pid in (host, guest):
            rr = ra.replay(load(conn, code), deck)
            if rr.phase == "bid" and (rr.lot.index, rr.round_no) == (r.lot.index, r.round_no) \
                    and not rr.human_done(rr.team_of[pid], {}):
                ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    return None


def started_mega(conn, deck, clock):
    code, host, guest = mega_room(conn, deck, clock)
    for pid in (host, guest):
        ra.submit(conn, code, deck, ra.retain, pid, [])
    return code, host, guest


def test_a_card_is_offered_to_the_franchise_the_season_was_played_for(deck, clock):
    conn = FakeConn()
    code, host, guest = started_mega(conn, deck, clock)
    r = walk_to_rtm(conn, code, deck, host, guest, clock)
    assert r is not None, "no Right to Match question in the whole auction"
    asked = r.auction.teams[r.rtm_team]
    assert asked.human and asked.franchise == au.franchise_of(r.lot.card)
    assert r.bids and r.bids[-1].team == r.rtm_other and r.bids[-1].price == r.rtm_price


def test_using_and_matching_a_card_takes_the_player_and_spends_the_card(deck, clock):
    conn = FakeConn()
    code, host, guest = started_mega(conn, deck, clock)
    r = walk_to_rtm(conn, code, deck, host, guest, clock)
    pid = r.pid_of[r.rtm_team]
    lot, cards = r.lot, r.auction.teams[r.rtm_team].rtm
    ra.submit(conn, code, deck, ra.rtm, pid, True)
    r2 = ra.replay(load(conn, code), deck)
    if r2.phase == "rtm_match":
        ra.submit(conn, code, deck, ra.rtm, pid, True)
    after = ra.replay(load(conn, code), deck)
    team = after.auction.teams[after.team_of[pid]]
    assert lot.card in team.squad and team.rtm == cards - 1


def _asked_twice(conn, code, deck, host, guest, clock):
    """[A241] Walk to a Right to Match question whose answer "yes" leaves the SAME seat with
    another question on the same lot -- the winner raised, so the holder is asked to match.
    That is where a resent answer would have done harm."""
    for _ in range(60):
        r = walk_to_rtm(conn, code, deck, host, guest, clock)
        if r is None:
            return None
        pid = r.pid_of[r.rtm_team]
        probe = load(conn, code)
        probe.moves = probe.moves + [{"k": "rtm_use", "seat": pid, "use": True}]
        nxt = ra.replay(probe, deck)
        if nxt.phase == "rtm_match" and nxt.pid_of[nxt.rtm_team] == pid:
            return r
        ra.submit(conn, code, deck, ra.rtm, pid, False)
    return None


def test_a_resent_right_to_match_answer_is_refused_not_applied_to_the_next_question(deck, clock):
    conn = FakeConn()
    code, host, guest = started_mega(conn, deck, clock)
    r = _asked_twice(conn, code, deck, host, guest, clock)
    assert r is not None, "no card was ever raised and put back to its holder"
    pid, lot, rnd = r.pid_of[r.rtm_team], r.lot.index, au.ROUNDS[r.round_no]
    ra.submit(conn, code, deck, ra.rtm, pid, True, None, lot, rnd, "rtm_use")
    after = ra.replay(load(conn, code), deck)
    assert after.phase == "rtm_match" and after.pid_of[after.rtm_team] == pid
    moves = list(load(conn, code).moves)
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.rtm, pid, True, None, lot, rnd, "rtm_use")
    assert load(conn, code).moves == moves        # the match question is still unanswered


def test_a_right_to_match_answer_for_another_lot_is_refused(deck, clock):
    conn = FakeConn()
    code, host, guest = started_mega(conn, deck, clock)
    r = walk_to_rtm(conn, code, deck, host, guest, clock)
    pid, rnd = r.pid_of[r.rtm_team], au.ROUNDS[r.round_no]
    moves = list(load(conn, code).moves)
    with pytest.raises(rooms.StaleMove):
        ra.submit(conn, code, deck, ra.rtm, pid, True, None, r.lot.index - 1, rnd, "rtm_use")
    assert load(conn, code).moves == moves
    ra.submit(conn, code, deck, ra.rtm, pid, False, None, r.lot.index, rnd, "rtm_use")
    assert load(conn, code).moves[-1]["k"] == "rtm_use"


def test_a_card_nobody_answers_is_not_played(deck, clock):
    conn = FakeConn()
    code, host, guest = started_mega(conn, deck, clock)
    r = walk_to_rtm(conn, code, deck, host, guest, clock)
    pid = r.pid_of[r.rtm_team]
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    assert load(conn, code).moves[-1] == {"k": "rtm_use", "seat": pid, "use": False}
    after = ra.replay(load(conn, code), deck)
    assert r.lot.card not in after.auction.teams[r.rtm_team].squad


def test_someone_who_skipped_to_the_end_is_never_asked_about_a_card(deck, clock):
    conn = FakeConn()
    code, host, guest = started_mega(conn, deck, clock)
    skip_to_end(conn, code, deck)
    r = ra.replay(load(conn, code), deck)
    assert r.phase in ("fill", "twelve")
    assert not any(m["k"].startswith("rtm") for m in load(conn, code).moves)


# --- late and repeated moves [A146] ---------------------------------------------------------

def test_a_bid_inside_the_grace_lands_on_the_lot_it_was_made_for(deck, clock):
    """A bid with a second on the clock reaches the server a round trip later; it used to
    find the lot closed. Inside CLOCK_GRACE_S it lands, and extends the clock."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S / 2
    rooms.room_state(conn, code, deck)
    assert not any(m["k"] == "close" for m in load(conn, code).moves), "not closed yet"
    ra.submit(conn, code, deck, ra.bid, host, r.next_price, r.lot.index, au.ROUNDS[r.round_no])
    assert load(conn, code).moves[-1]["k"] == "bid"


def test_a_pass_for_a_closed_lot_is_refused_not_applied_to_the_next(deck, clock):
    """Without naming its lot, a pass that arrived after its lot closed passed on the NEXT
    player -- one the person never saw. It is refused as stale instead, the refusal carries
    the room as it now is, and the clock close it caught up is saved with nothing else."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    first = ra.replay(load(conn, code), deck)
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    with pytest.raises(rooms.StaleMove) as refused:
        ra.submit(conn, code, deck, ra.pass_lot, host, "lot", first.lot.index,
                  au.ROUNDS[first.round_no])
    assert isinstance(refused.value, ra.AuctionRoomError), "still an auction refusal"
    now_open = ra.replay(refused.value.room, deck)
    assert now_open.lot.index != first.lot.index
    moves = load(conn, code).moves
    assert moves == [{"k": "close", "lot": first.lot.index, "r": first.round_no}], \
        "the close is saved and the refused pass is not"


def test_a_retried_pass_or_limit_records_nothing_twice(deck, clock):
    """A move whose response was lost is retried by the page. With the lot named it can
    only ever land on that lot, and a repeat is a no-op rather than a second move. Each
    repeat is made while the OTHER human is still deciding, so the lot is still open and
    it is the no-op, not the stale-lot refusal, being tested."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    lot, rnd = r.lot.index, au.ROUNDS[r.round_no]
    ra.submit(conn, code, deck, ra.pass_lot, host, "lot", lot, rnd)
    n = len(load(conn, code).moves)
    ra.submit(conn, code, deck, ra.pass_lot, host, "lot", lot, rnd)
    assert len(load(conn, code).moves) == n

    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    for _ in range(40):
        r = ra.replay(load(conn, code), deck)
        if r.can_bid(r.auction.teams[r.team_of[guest]]):
            break
        for pid in (host, guest):
            ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    lot, rnd = r.lot.index, au.ROUNDS[r.round_no]
    ceiling = r.auction.teams[r.team_of[guest]].max_bid()
    ra.submit(conn, code, deck, ra.limit, guest, ceiling, lot, rnd)
    assert ra.replay(load(conn, code), deck).lot.index == lot, "the host is still deciding"
    n = len(load(conn, code).moves)
    ra.submit(conn, code, deck, ra.limit, guest, ceiling, lot, rnd)
    assert len(load(conn, code).moves) == n


def test_a_move_refused_inside_the_replay_is_never_saved(deck, clock):
    """`record` appends a move before replaying it, and a fill index out of range is only
    found by the replay. When the same request also caught up an expired clock, the
    catch-up is saved -- and without restoring the log, the refused move went with it, so
    every later replay of the room raised and the room was dead for everybody."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    skip_to_end(conn, code, deck)
    for _ in range(80):
        room = load(conn, code)
        if ra.replay(room, deck).phase == "fill":
            break
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    ahead = load(conn, code)
    ra.resolve(ahead, deck)                          # what the request will catch up to
    r = ra.replay(ahead, deck)
    if r.phase != "fill" or r.fill_team not in r.pid_of:
        pytest.skip("the clock's fill ended the humans' turns")
    with pytest.raises(ra.AuctionRoomError):
        ra.submit(conn, code, deck, ra.fill, r.pid_of[r.fill_team], 10**6)
    stored = load(conn, code)
    assert len(stored.moves) == len(ahead.moves), "the catch-up is saved..."
    ra._CACHE.clear()
    ra.replay(stored, deck)                          # ...and the room still replays


# --- a team the fill round cannot complete [A150] ------------------------------------------

def _careless_room(conn, deck, clock, seed, game="mega"):
    """Two humans who keep nobody, pass on everything and always take fill option 0 -- the
    shape that left a human squad with no legal twelve before A150."""
    room, host = rooms.create_room(conn, "league", 30, "Asha", game=game)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, "MI")
    rooms.choose_franchise(conn, room.code, guest, "CSK")
    conn.execute("update rooms set seed = %s where code = %s", (seed, room.code))
    rooms.start_room(conn, room.code, host, deck)
    code = room.code
    for _ in range(400):
        rm = load(conn, code)
        if rm.status != "auctioning":
            break
        r = ra.replay(rm, deck)
        if r.phase == "retain":
            for pid in r.waiting_on():
                ra.submit(conn, code, deck, ra.retain, pid, [])
        elif r.phase == "bid":
            skip_to_end(conn, code, deck)
        elif r.phase == "fill":
            ra.submit(conn, code, deck, ra.fill, r.pid_of[r.fill_team], 0)
        elif r.phase.startswith("rtm"):
            ra.submit(conn, code, deck, ra.rtm, r.pid_of[r.rtm_team], False)
        else:
            break
    return code, host, guest


def test_a_careless_room_can_still_field_every_twelve(deck, clock):
    """Seed 8 is the measured case: CSK's last fill place needed a wicketkeeper and none was
    left in the unsold lots or the register, so the squad ended one short with no legal
    twelve -- and the twelve step then raised on every poll, freezing the room for good.
    The fill round now widens to the whole deck when nothing else fits."""
    conn = FakeConn()
    code, host, guest = _careless_room(conn, deck, clock, seed=8)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "twelve", r.phase
    assert not r.auction.stranded
    assert all(r.auction.twelve(t) is not None for t in r.auction.teams)
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    room = rooms.room_state(conn, code, deck)     # the twelve timeout: used to raise here
    assert room.status == "complete"
    assert len(rooms.room_sides(room, deck)) == 10


def test_a_team_that_still_cannot_field_a_twelve_ends_the_room_cleanly(deck, clock, monkeypatch):
    """The last line of defence: if a team is ever left without a legal twelve anyway, the
    room is marked failed with a reason for every seat -- never an exception on each poll."""
    real = ra.au.fill_options
    monkeypatch.setattr(ra.au, "fill_options",
                        lambda auction, team: [] if team.short == "CSK" else real(auction, team))
    ra._CACHE.clear()
    conn = FakeConn()
    code, host, guest = _careless_room(conn, deck, clock, seed=8)
    # Failed by the very move that left the team short -- not left 'auctioning' in a phase
    # no page can render until the next clock catch-up gets round to it.
    assert load(conn, code).status == "failed"
    clock.now = load(conn, code).turn_started_at + rooms.CLOCK_GRACE_S + 1
    room = rooms.room_state(conn, code, deck)
    assert room.status == "failed"
    assert "Chennai Super Kings could not field a legal twelve" in room.failure_reason
    ra._CACHE.clear()


def test_the_sets_list_every_lot_in_calling_order_with_how_each_went(deck, clock):
    """[A172] The "This set" / "All sets" panels. Checked against the auction's own lots
    and sales, not against the builder's output: every lot appears once, in its set, in
    the order it is called; a sold lot names its real buyer and price; the lot on the
    block is the one marked current, and its set is the only current set."""
    from web.app import _catalogue_out
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    first = ra.replay(load(conn, code), deck).lot.set_code
    ra.submit(conn, code, deck, ra.pass_lot, host, "set")
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "bid"
    out = _catalogue_out(r.auction, r.lot, r.phase)

    assert [x.lot for s in out.sets for x in s.lots] == [x.index for x in r.auction.lots]
    by_index = {x.index: x for x in r.auction.lots}
    for s in out.sets:
        assert all(by_index[x.lot].set_code == s.code for x in s.lots)
    assert len({s.code for s in out.sets}) == len(out.sets), "a set appears twice"
    # [A275] each row carries the season's batting numbers, read off the lot's own card
    for s in out.sets:
        for x in s.lots:
            assert x.positions == sorted(by_index[x.lot].card.positions)
    assert any(x.positions for s in out.sets for x in s.lots)

    sales = {x.lot.index: x for x in r.auction.sales}
    rows = {x.lot: x for s in out.sets for x in s.lots}
    for i, row in rows.items():
        sale = sales.get(i)
        if i == r.lot.index:
            assert row.status == "current"
        elif sale is None:
            assert row.status == "upcoming" and row.team is None
        elif sale.winner is None:
            assert row.status == "unsold"
        else:
            assert (row.status, row.team, row.price) == \
                ("sold", r.auction.teams[sale.winner].short, sale.price)
    skipped = next(s for s in out.sets if s.code == first)
    assert all(x.status in ("sold", "unsold") for x in skipped.lots)
    assert [s.code for s in out.sets if s.current] == [r.lot.set_code] == [out.current_set]
    assert any(x.status == "sold" for x in skipped.lots)
    # [A291] the panel's "still available" is the unsold rows, by band, counted here
    by_band = {"top": [0, 0], "middle": [0, 0], "finisher": [0, 0], "tail": [0, 0]}
    names = ("top", "middle", "finisher", "tail")
    for s in out.sets:
        for x in s.lots:
            if x.status != "sold":
                b = by_band[names[au.band(by_index[x.lot].card)]]
                b[0] += 1
                b[1] += (x.rating or 0) >= 85
    assert [(x.band, x.available, x.good) for x in out.band_supply] == \
        [(n, *by_band[n]) for n in names]
    # and the floor's own response carries the same counts
    from web.app import _room_auction_out
    floor = _room_auction_out(load(conn, code), deck, host)
    assert floor.band_supply == out.band_supply


def test_the_sets_are_empty_until_retentions_are_done(deck, clock):
    from web.app import _catalogue_out
    conn = FakeConn()
    code, host, guest = mega_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "retain"
    out = _catalogue_out(r.auction, r.lot, r.phase)
    assert out.sets == [] and out.current_set is None


# --- the trade window [A174] ----------------------------------------------------------------

def trade_room(conn, deck, clock, trades=True, a="MI", b="CSK"):
    """Two people, everything skipped, the clock run through the fill round: the room is
    wherever the fill round leads -- the trade window if it is on, the twelves if not."""
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", trades=trades)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, a)
    rooms.choose_franchise(conn, room.code, guest, b)
    rooms.start_room(conn, room.code, host, deck)
    code = room.code
    skip_to_end(conn, code, deck)
    for _ in range(80):
        room = load(conn, code)
        if ra.replay(room, deck).phase in ("trade", "twelve"):
            break
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    return code, host, guest


def legal_swaps(r, a, b):
    """Every (give, get) the window would accept from team `a` to team `b`, by person id."""
    teams = r.auction.teams
    return [(g.person_id, t.person_id) for g in teams[a].squad for t in teams[b].squad
            if not r.offer_errors(a, b, g, t)]


def sides(conn, code, deck):
    r = ra.replay(load(conn, code), deck)
    return r, r.team_of


def test_the_window_opens_after_the_fill_round_only_when_the_room_has_it(deck, clock):
    off_conn = FakeConn()
    off = trade_room(off_conn, deck, clock, trades=False)
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock, trades=True)
    assert ra.replay(load(conn, code), deck).phase == "trade"
    assert ra.replay(load(off_conn, off[0]), deck).phase == "twelve"


def test_an_accepted_offer_swaps_the_two_players_with_their_prices(deck, clock):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    a, b = team_of[host], team_of[guest]
    give, get = legal_swaps(r, a, b)[0]
    before_a = {c.person_id: p for c, p in zip(r.auction.teams[a].squad, r.auction.teams[a].paid)}
    before_b = {c.person_id: p for c, p in zip(r.auction.teams[b].squad, r.auction.teams[b].paid)}
    ra.submit(conn, code, deck, ra.offer, host, guest, give, get)
    ra.submit(conn, code, deck, ra.answer, guest, 0, True)
    r, _ = sides(conn, code, deck)
    ta, tb = r.auction.teams[a], r.auction.teams[b]
    ids_a, ids_b = [c.person_id for c in ta.squad], [c.person_id for c in tb.squad]
    assert get in ids_a and give not in ids_a
    assert give in ids_b and get not in ids_b
    assert len(ta.squad) == len(tb.squad) == au.SQUAD_SIZE
    assert dict(zip(ids_a, ta.paid))[get] == before_b[get]
    assert dict(zip(ids_b, tb.paid))[give] == before_a[give]
    assert au.twelve_feasible(ta.squad, 0) and au.twelve_feasible(tb.squad, 0)
    assert [(t.a, t.b, t.a_gave.person_id, t.b_gave.person_id) for t in r.trades] == \
        [(a, b, give, get)]


def test_nobody_can_trade_with_a_computer_franchise(deck, clock):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    a = team_of[host]
    cpu = next(t for t in r.auction.teams if not t.human)
    errors = r.offer_errors(a, cpu.index, r.auction.teams[a].squad[0], cpu.squad[0])
    assert errors and "computer" in errors[0]
    with pytest.raises(ra.AuctionRoomError, match="computer"):
        ra.submit(conn, code, deck, ra.offer, host, "not-a-seat",
                  r.auction.teams[a].squad[0].person_id, cpu.squad[0].person_id)


def test_an_illegal_swap_is_refused_with_its_reason(deck, clock):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    a, b = team_of[host], team_of[guest]
    teams = r.auction.teams
    bad = next((g, t) for g in teams[a].squad for t in teams[b].squad
               if au.trade_errors(teams[a], teams[b], g, t))
    reason = au.trade_errors(teams[a], teams[b], *bad)[0]
    with pytest.raises(ra.AuctionRoomError) as exc:
        ra.submit(conn, code, deck, ra.offer, host, guest, bad[0].person_id, bad[1].person_id)
    assert reason in str(exc.value)


def test_each_team_trades_at_most_twice_and_never_trades_on_an_arrival(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction", trades=True)
    room, g1 = rooms.join_room(conn, room.code, "Ben", deck)
    room, g2 = rooms.join_room(conn, room.code, "Cai", deck)
    for pid, short in ((host, "MI"), (g1, "CSK"), (g2, "RCB")):
        rooms.choose_franchise(conn, room.code, pid, short)
    rooms.start_room(conn, room.code, host, deck)
    code = room.code
    skip_to_end(conn, code, deck)
    for _ in range(80):
        rr = load(conn, code)
        if ra.replay(rr, deck).phase == "trade":
            break
        clock.now = rr.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    for partner in (g1, g2):
        r, team_of = sides(conn, code, deck)
        give, get = legal_swaps(r, team_of[host], team_of[partner])[0]
        ra.submit(conn, code, deck, ra.offer, host, partner, give, get)
        n = len(ra.replay(load(conn, code), deck).offers) - 1
        ra.submit(conn, code, deck, ra.answer, partner, n, True)
    r, team_of = sides(conn, code, deck)
    assert r.trades_used(team_of[host]) == ra.TRADES_PER_TEAM
    teams, a, b = r.auction.teams, team_of[host], team_of[g1]
    assert any("used your" in e for e in r.offer_errors(a, b, teams[a].squad[0], teams[b].squad[0]))
    # The two others can still trade with each other, but not with what they just got.
    arrived = r.trades[0].a_gave                 # host -> g1
    b, c = team_of[g1], team_of[g2]
    assert any("arrived in a trade" in e
               for e in r.offer_errors(b, c, arrived, teams[c].squad[0]))


def test_a_trade_voids_every_other_open_offer_either_side_made(deck, clock):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    swaps = legal_swaps(r, team_of[host], team_of[guest])
    ra.submit(conn, code, deck, ra.offer, host, guest, *swaps[0])
    other = next(s for s in swaps if s[0] != swaps[0][0] and s[1] != swaps[0][1])
    ra.submit(conn, code, deck, ra.offer, host, guest, *other)
    ra.submit(conn, code, deck, ra.answer, guest, 1, True)
    r, _ = sides(conn, code, deck)
    assert [o.state for o in r.offers] == ["void", "accepted"]
    with pytest.raises(ra.AuctionRoomError, match="no longer on the table"):
        ra.submit(conn, code, deck, ra.answer, guest, 0, True)
    assert len(ra.replay(load(conn, code), deck).trades) == 1


def test_only_the_receiver_answers_and_only_the_maker_withdraws(deck, clock):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    swaps = legal_swaps(r, team_of[host], team_of[guest])
    ra.submit(conn, code, deck, ra.offer, host, guest, *swaps[0])
    with pytest.raises(ra.AuctionRoomError, match="not made to you"):
        ra.submit(conn, code, deck, ra.answer, host, 0, True)
    with pytest.raises(ra.AuctionRoomError, match="not your offer"):
        ra.submit(conn, code, deck, ra.withdraw, guest, 0)
    ra.submit(conn, code, deck, ra.withdraw, host, 0)
    ra.submit(conn, code, deck, ra.offer, host, guest, *swaps[1])
    ra.submit(conn, code, deck, ra.answer, guest, 1, False)
    r, _ = sides(conn, code, deck)
    assert [o.state for o in r.offers] == ["withdrawn", "declined"]
    assert r.trades == []


@pytest.mark.parametrize("how", ["ready", "host", "clock"])
def test_the_window_closes_by_everyone_ready_the_host_or_the_clock(deck, clock, how):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    if how == "ready":
        ra.submit(conn, code, deck, ra.trade_ready, host, True)
        assert ra.replay(load(conn, code), deck).phase == "trade"   # one is not everyone
        ra.submit(conn, code, deck, ra.trade_ready, guest, True)
    elif how == "host":
        with pytest.raises(ra.AuctionRoomError, match="only the host"):
            ra.submit(conn, code, deck, ra.end_trades, guest)
        ra.submit(conn, code, deck, ra.end_trades, host)
    else:
        room = load(conn, code)
        assert room.turn_started_at == pytest.approx(clock.now + ra.TRADE_SECONDS, abs=60)
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    assert ra.replay(load(conn, code), deck).phase == "twelve"


def test_a_room_with_trades_replays_identically_from_scratch(deck, clock):
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    ra.submit(conn, code, deck, ra.offer, host, guest,
              *legal_swaps(r, team_of[host], team_of[guest])[0])
    ra.submit(conn, code, deck, ra.answer, guest, 0, True)
    room = load(conn, code)
    cached = ra.replay(room, deck)
    ra._CACHE.clear()
    fresh = ra.replay(room, deck)
    for t in range(au.TEAMS):
        assert [c.person_id for c in cached.auction.teams[t].squad] == \
            [c.person_id for c in fresh.auction.teams[t].squad]


def test_only_the_host_sets_the_window_and_only_in_the_lobby(deck, clock):
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    assert load(conn, room.code).trades is False
    with pytest.raises(rooms.RoomError, match="only the host"):
        rooms.set_trades(conn, room.code, guest, True)
    rooms.set_trades(conn, room.code, host, True)
    assert load(conn, room.code).trades is True
    rooms.choose_franchise(conn, room.code, host, "MI")
    rooms.choose_franchise(conn, room.code, guest, "CSK")
    rooms.start_room(conn, room.code, host, deck)
    with pytest.raises(rooms.RoomError, match="before the auction"):
        rooms.set_trades(conn, room.code, host, False)
    draft, dhost = rooms.create_room(conn, "final", 30, "Dee")
    with pytest.raises(rooms.RoomError, match="only an auction room"):
        rooms.set_trades(conn, draft.code, dhost, True)


def test_a_retained_player_who_is_traded_stops_being_retained():
    teams = au.make_teams(1, humans=frozenset({"MI", "CSK"}))
    a, b = teams[0], teams[1]
    from etl.feasibility import Card
    mk = lambda n: Card(fs_id=n, person_id=f"p{n}", name=f"P{n}", positions=frozenset({1}))
    a.squad, a.paid, a.retained = [mk(1), mk(2), mk(3)], [1800, 1400, 50], 2
    b.squad, b.paid = [mk(4), mk(5)], [70, 90]
    au.apply_trade(a, b, a.squad[0], b.squad[1])
    assert [c.person_id for c in a.squad] == ["p2", "p3", "p5"]
    assert a.paid == [1400, 50, 90] and a.retained == 1
    assert [c.person_id for c in b.squad] == ["p4", "p1"] and b.paid == [70, 1800]
    assert b.retained == 0


def test_a_swap_that_leaves_either_squad_without_a_legal_twelve_is_refused(deck, clock):
    """The overseas cap is the commonest refusal, so a test taking the first refused pair
    never reached this rule -- found by breaking it and watching nothing fail."""
    conn = FakeConn()
    code, host, guest = trade_room(conn, deck, clock)
    r, team_of = sides(conn, code, deck)
    a, b = team_of[host], team_of[guest]
    teams = r.auction.teams
    bad = next(((g, t) for g in teams[a].squad for t in teams[b].squad
                if au.trade_errors(teams[a], teams[b], g, t)
                == ["your squad could no longer field a legal twelve"]), None)
    assert bad is not None, "no swap in this room breaks only the twelve; pick another seed"
    with pytest.raises(ra.AuctionRoomError, match="legal twelve"):
        ra.submit(conn, code, deck, ra.offer, host, guest, bad[0].person_id, bad[1].person_id)


# --- [A231] a finished auction is not worked out again on every poll ----------------------

def test_a_finished_room_works_out_each_computer_twelve_once_per_state(deck, clock, monkeypatch):
    """A finished auction's poll used to pick every computer team's best twelve again each
    time, ~80 ms of CPU even when warm, every second for every seat. It is kept with the
    replay, so a second poll of the same state picks none, and a different state (here the
    log one move shorter) works its own out rather than borrowing these."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    room = run_to_the_end(conn, code, deck, clock)
    picked = []
    real = au.Auction.twelve
    monkeypatch.setattr(au.Auction, "twelve",
                        lambda self, team: picked.append(team.index) or real(self, team))
    first = rooms.room_sides(room, deck)
    once = len(picked)
    assert once >= 8                                   # the eight computer franchises
    again = rooms.room_sides(room, deck)
    assert len(picked) == once
    assert [(s[0], s[2], s[3]) for s in again] == [(s[0], s[2], s[3]) for s in first]
    shorter = load(conn, code)
    shorter.moves = shorter.moves[:-1]
    rooms.room_sides(shorter, deck)
    assert set(picked[once:]) >= set(picked[:once])  # every team worked out afresh


def test_a_seat_s_suggested_twelve_is_worked_out_once_per_state(deck, clock, monkeypatch):
    """In the twelve phase every seat's poll carries its suggested twelve; the poll that
    builds the floor must ask the replay's kept answer, not work it out again."""
    from web import app as web_app
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    skip_to_end(conn, code, deck)
    for _ in range(80):
        room = load(conn, code)
        if ra.replay(room, deck).phase == "twelve":
            break
        clock.now = room.turn_started_at + rooms.CLOCK_GRACE_S + 1
        rooms.room_state(conn, code, deck)
    assert ra.replay(room, deck).phase == "twelve"
    asked = []
    real = ra.suggestion
    monkeypatch.setattr(ra, "suggestion", lambda a, i: asked.append(i) or real(a, i))
    out1 = web_app._room_state_out(room, deck, caller_id=host)
    out2 = web_app._room_state_out(room, deck, caller_id=host)
    assert asked == [ra.replay(room, deck).team_of[host]]
    assert out1.auction.suggestion == out2.auction.suggestion is not None


# --- [A249] the host's pause and skip-player ------------------------------------------------

def test_only_the_host_can_pause(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    before = list(load(conn, code).moves)
    with pytest.raises(ra.AuctionRoomError, match="only the host"):
        ra.submit(conn, code, deck, ra.set_paused, guest, True)
    assert load(conn, code).moves == before


def test_a_pause_stops_the_clock_and_a_resume_gives_the_time_back(deck, clock):
    """Time spent paused is never charged to the lot: the lot survives far longer than its
    fifteen seconds, and resuming leaves what was left (topped up to the floor)."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    lot = ra.replay(load(conn, code), deck).lot.index
    clock.now += 3                                     # 12 s left
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    clock.now += ra.PAUSE_MAX_S - 10                   # well past the lot's own deadline
    rooms.room_state(conn, code, deck)
    room = load(conn, code)
    assert ra.pause_state(room) is not None
    assert ra.replay(room, deck).lot.index == lot
    ra.submit(conn, code, deck, ra.set_paused, host, False)
    room = load(conn, code)
    assert ra.pause_state(room) is None
    assert room.turn_started_at == pytest.approx(clock.now + 12, abs=0.01)


def test_a_resume_leaves_at_least_the_floor(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    clock.now += ra.LOT_SECONDS - 1                    # 1 s left
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    clock.now += 30
    ra.submit(conn, code, deck, ra.set_paused, host, False)
    assert load(conn, code).turn_started_at == pytest.approx(clock.now + ra.RESUME_FLOOR)


def test_nobody_can_act_while_paused(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    r = ra.replay(load(conn, code), deck)
    before = list(load(conn, code).moves)
    for pid in (host, guest):
        with pytest.raises(ra.AuctionRoomError, match="paused"):
            ra.submit(conn, code, deck, ra.bid, pid, r.next_price)
        with pytest.raises(ra.AuctionRoomError, match="paused"):
            ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    assert load(conn, code).moves == before


def test_a_pause_resumes_by_itself_after_the_cap(deck, clock):
    """A host who closes the tab cannot freeze the room: the pause ends at PAUSE_MAX_S,
    and the clock carries on from what was left, as of that moment."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    clock.now += 5                                     # 10 s left
    paused_at = clock.now
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    clock.now = paused_at + ra.PAUSE_MAX_S + rooms.CLOCK_GRACE_S + 1
    rooms.room_state(conn, code, deck)
    room = load(conn, code)
    assert ra.pause_state(room) is None
    assert room.moves[-1] == {"k": "resume", "at": paused_at + ra.PAUSE_MAX_S}
    assert room.turn_started_at == pytest.approx(paused_at + ra.PAUSE_MAX_S + 10, abs=0.01)


def test_a_repeated_pause_or_resume_records_nothing(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_paused, host, False)
    assert load(conn, code).moves == []
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    assert [m["k"] for m in load(conn, code).moves] == ["pause"]


def test_a_paused_auction_replays_as_the_same_auction(deck, clock):
    """The control moves change only the clock: the auction with them is the auction
    without them, lot for lot and sale for sale."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    ra.submit(conn, code, deck, ra.set_paused, host, False)
    ra.submit(conn, code, deck, ra.pass_lot, host, "set")
    room = load(conn, code)
    humans = {pid: p.franchise for pid, p in room.players.items() if not p.is_cpu}
    bare = ra._replay(room.seed, humans, [m for m in room.moves if m["k"] == "skip_set"], deck)
    got = ra.replay(room, deck)
    assert [(s.lot.index, s.winner, s.price) for s in got.auction.sales] == \
        [(s.lot.index, s.winner, s.price) for s in bare.auction.sales]


def test_only_the_host_can_skip_a_player(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    with pytest.raises(ra.AuctionRoomError, match="only the host"):
        ra.submit(conn, code, deck, ra.pass_lot, guest, "player")
    assert load(conn, code).moves == []


def test_the_host_skipping_a_player_skips_only_that_lot_for_everybody(deck, clock):
    """Every human is out of the lot and the lot is decided at once; a human whose limit
    leads keeps him at that bid. The next lot opens with everyone back in."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.limit, guest, r.auction.teams[r.team_of[guest]].max_bid())
    held = len(ra.replay(load(conn, code), deck).bids)
    assert held, "the fixture's limit never bid"
    ra.submit(conn, code, deck, ra.pass_lot, host, "player")
    after = ra.replay(load(conn, code), deck)
    sale = next(s for s in after.auction.sales if s.lot.index == r.lot.index)
    people = set(r.team_of.values())
    assert not [b for b in sale.bids[held:] if b.team in people], \
        "somebody bid after the host skipped the player"
    assert after.phase == "bid" and after.lot.index != r.lot.index
    assert after.passed == set() and after.skipping(after.team_of[host]) is None
    assert [m["k"] for m in load(conn, code).moves] == ["limit", "skip_lot"]


def test_a_reroll_that_can_only_draw_the_same_assignment_still_keeps_it(deck):
    """If every draw matches what is held, the room keeps that assignment -- the clear
    before the write must never leave seats with no franchise."""
    conn = FakeConn()
    code, host, ben, cat = three_in_lobby(conn, deck)
    rooms.randomise_franchises(conn, code, host, rng=Fixed(["KKR", "MI", "CSK"]))
    rooms.randomise_franchises(conn, code, host, rng=Fixed(*[["KKR", "MI", "CSK"]] * 20))
    held = [load(conn, code).players[p].franchise for p in (host, ben, cat)]
    assert held == ["KKR", "MI", "CSK"]


def test_the_sets_panel_shows_each_players_batting_band():
    """[A275] A set row draws the same band tag as the squad panel, from the row's own
    `positions`, so a drafter can plan who bats where before the lot comes up."""
    import re
    from pathlib import Path
    js = (Path(__file__).parent.parent / "web/static/auction.js").read_text()
    row = re.search(r"function setLotRow\(x\)\{.*?\n\}", js, re.S)
    assert row, "setLotRow not found"
    assert "bandTag(x)" in row.group(0)


def test_the_floor_and_both_sets_panels_show_band_supply():
    """[A291] "Still available" by band is drawn in the squad panel and in both sets views,
    from the server's own counts rather than recounted in the page."""
    import re
    from pathlib import Path
    js = (Path(__file__).parent.parent / "web/static/auction.js").read_text()
    for fn in ("renderSquad", "currentSetHtml", "allSetsHtml"):
        body = re.search(rf"function {fn}\(.*?\n\}}", js, re.S)
        assert body, f"{fn} not found"
        assert "supplyHtml(d.band_supply, d.quality_mark)" in body.group(0), fn


# --- the 2027 mini auction in a room [A301] -----------------------------------------------

def mini_room(conn, deck, clock, humans=(("Asha", "MI"), ("Ben", "CSK"))):
    (host_name, host_team), *rest = humans
    room, host = rooms.create_room(conn, "league", 30, host_name, game="mini",
                                   trades=True, legends=True)
    pids = [host]
    rooms.choose_franchise(conn, room.code, host, host_team)
    for name, team in rest:
        room, pid = rooms.join_room(conn, room.code, name, deck)
        rooms.choose_franchise(conn, room.code, pid, team)
        pids.append(pid)
    rooms.start_room(conn, room.code, host, deck)
    return room.code, pids


def test_a_mini_room_has_no_trade_window_and_no_legends(deck, clock):
    """[A301] The squads are the real retained ones: asking for either at creation is
    ignored, and the host cannot turn either on in the lobby."""
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mini",
                                   trades=True, legends=True)
    assert room.game == "mini" and room.trades is False and room.legends is None
    with pytest.raises(rooms.RoomError):
        rooms.set_trades(conn, room.code, host, True)
    with pytest.raises(rooms.RoomError):
        rooms.set_legends(conn, room.code, host, True)


def test_a_mini_room_starts_from_the_real_retained_squads(deck, clock):
    from tools.snapshot_mini import load_preset
    preset = load_preset()
    conn = FakeConn()
    code, (host, guest) = mini_room(conn, deck, clock)
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "bid" and r.auction.market is not None
    for t in r.auction.teams:
        assert [c.person_id for c in t.squad] == [c.person_id for c in preset.squads[t.short]]
        assert (t.purse, t.squad_size, t.overseas_cap) == \
               (preset.purse[t.short], preset.squad_size[t.short], preset.overseas_cap[t.short])
        assert t.squad_min == 18
    assert r.auction.teams[r.team_of[host]].short == "MI"
    # the list is the 2027 one, in the mini auction's sets
    assert {lot.card.person_id for lot in r.auction.lots} == \
           {c.person_id for c, _, _ in preset.lots}


def test_a_mini_room_completes_with_every_squad_inside_the_real_rules(deck, clock):
    conn = FakeConn()
    code, _ = mini_room(conn, deck, clock)
    room = run_to_the_end(conn, code, deck, clock)
    assert room.status == "complete"
    r = ra.replay(room, deck)
    for t in r.auction.teams:
        assert au.MINI_SQUAD_MIN <= len(t.squad) <= t.squad_size
        assert t.overseas <= t.overseas_cap and t.purse >= 0
    for pid, player, order, impact in rooms.room_sides(room, deck):
        team = next(t for t in r.auction.teams if t.short == player.franchise)
        assert order_errors(order, impact, team.squad) == []


def test_a_one_person_mini_room_is_the_single_player_mini_auction(deck, clock):
    """[A301] The room's own bidding loop and the single-player one (`run_mini_auction`
    behind an AM state) must be the same auction: same seed, same person passing on
    everything and taking the first option in the fill round -- every sale identical."""
    import web.auction_session as S
    conn = FakeConn()
    code, (host,) = mini_room(conn, deck, clock, humans=(("Asha", "MI"),))
    room = run_to_the_end(conn, code, deck, clock)
    rr = ra.replay(room, deck)
    r = S.pass_lots(deck, S.new_state(room.seed, "MI", mini=True), "all")
    while r.phase == "fill":
        r = S.fill(deck, r.state, 0)
    sale = lambda s: (s.lot.card.person_id, s.round, s.winner, s.price)
    assert [sale(s) for s in rr.auction.sales] == [sale(s) for s in r.auction.sales]
    assert len(rr.auction.sales) > 40


def test_a_mini_room_shows_no_rating_on_the_floor_or_the_finished_squads(deck, clock):
    """[A301] As the single-player mini (A298): no rating, skill or 85+ count anywhere a
    mini room's seats can read, and an ordinary auction room keeps its ratings."""
    from tests.test_mini_auction import _no_ratings
    from web import app as web_app
    web_app.STATE["deck"] = deck
    conn = FakeConn()
    code, (host, guest) = mini_room(conn, deck, clock)
    floor = web_app._room_auction_out(load(conn, code), deck, host).model_dump()
    assert floor["mini"] and floor["ratings_hidden"] and floor["lot"]["card"]["status"]
    assert floor["lot"]["note"]
    # [A359] the room's lot card carries the same facts as the single-player one
    from tools.snapshot_mini import load_preset
    pid = floor["lot"]["card"]["person_id"]
    assert floor["lot"]["profile"]["figures"] == load_preset().figures[pid]
    assert floor["lot"]["profile"]["colours"]["team"].startswith("#")
    _no_ratings(floor)
    room = run_to_the_end(conn, code, deck, clock)
    state = web_app._auction_room_state_out(room, deck, host).model_dump()
    assert all(p["order"][0] for p in state["players"])          # the twelves are there
    _no_ratings(state)
    conn2 = FakeConn()
    code2, host2, _ = two_human_room(conn2, deck, clock)
    plain = web_app._room_auction_out(load(conn2, code2), deck, host2).model_dump()
    assert not plain["ratings_hidden"] and plain["lot"]["card"]["rating"] is not None
    assert plain["lot"]["profile"] is None


def test_a_mini_room_s_computer_teams_fill_as_the_single_player_ones_do(deck, clock, monkeypatch):
    """[A301] In a real mini auction the computer teams reach 18 by bidding, so their
    fill-round choice never acts; with every computer ceiling forced to nothing, every team
    fills, and the room must choose exactly as `run_mini_auction` does."""
    import web.auction_session as S
    monkeypatch.setattr(au, "mini_ceiling", lambda *a, **k: 0)
    conn = FakeConn()
    code, (host,) = mini_room(conn, deck, clock, humans=(("Asha", "MI"),))
    room = run_to_the_end(conn, code, deck, clock)
    rr = ra.replay(room, deck)
    r = S.pass_lots(deck, S.new_state(room.seed, "MI", mini=True), "all")
    while r.phase == "fill":
        r = S.fill(deck, r.state, 0)
    fills = [s for s in rr.auction.sales if s.round == "fill" and s.winner != rr.team_of[host]]
    assert len(fills) >= 3                     # teams short of 18 after their retentions
    sale = lambda s: (s.lot.card.person_id, s.round, s.winner, s.price)
    assert [sale(s) for s in rr.auction.sales] == [sale(s) for s in r.auction.sales]


# --- [A369] the host's speed, mid-auction ---------------------------------------------------


def _speeds(room):
    return [m["v"] for m in room.moves if m["k"] == "speed"]


def test_only_the_host_changes_the_speed(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    with pytest.raises(ra.AuctionRoomError, match="only the host"):
        ra.submit(conn, code, deck, ra.set_speed, guest, "quick")
    with pytest.raises(ra.AuctionRoomError, match="speed must be"):
        ra.submit(conn, code, deck, ra.set_speed, host, "ludicrous")
    assert load(conn, code).moves == []


def test_a_free_room_host_may_change_the_speed(deck, clock):
    """Every auction room's host, not only a Pro room's: the speed changes nothing a
    player is worth, like pause and skip."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    assert not load(conn, code).pro
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    room = load(conn, code)
    assert ra.speed(room) == "quick"
    assert (ra.lot_seconds(room), ra.bid_window(room)) == (6, 8)


def test_the_lot_on_the_block_keeps_its_clock_and_the_next_lot_runs_quick(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    deadline = load(conn, code).turn_started_at
    first = ra.replay(load(conn, code), deck).lot.index
    clock.now += 1
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    assert load(conn, code).turn_started_at == deadline          # never shortened
    for pid in (host, guest):                                     # both done: the lot closes
        ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    room = load(conn, code)
    assert ra.replay(room, deck).lot.index != first
    assert room.turn_started_at == pytest.approx(clock.now + 6)


def test_a_bid_under_the_quick_speed_still_leaves_eight_seconds(deck, clock):
    """Quick never leaves a bid under 8 s: a bid from India needs a round trip plus the
    grace to land (A146, A158)."""
    assert min(s[1] for s in ra.SPEEDS.values() if s) >= 8
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    for pid in (host, guest):
        ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    lot = ra.replay(load(conn, code), deck).lot.index
    clock.now += 5                                                # 1 s left
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.bid, host, r.next_price)
    after = ra.replay(load(conn, code), deck)
    assert after.lot.index == lot, "the bid closed the lot"
    assert load(conn, code).turn_started_at == pytest.approx(clock.now + 8)


def test_relaxed_gives_a_lot_thirty_seconds_and_standard_goes_back(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_speed, host, "relaxed")
    for pid in (host, guest):
        ra.submit(conn, code, deck, ra.pass_lot, pid, "lot")
    assert load(conn, code).turn_started_at == pytest.approx(clock.now + 30)
    ra.submit(conn, code, deck, ra.set_speed, host, "standard")
    room = load(conn, code)
    assert (ra.lot_seconds(room), ra.bid_window(room)) == (ra.LOT_SECONDS, ra.BID_WINDOW)


def test_standard_is_the_pro_rooms_own_house_rules(deck, clock):
    """Standard means the room's own clocks: a Pro room's house rule, not the constant."""
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="auction")
    room.pro, room.rules = True, {"lot_seconds": 30, "bid_window": 15}
    assert (ra.lot_seconds(room), ra.bid_window(room)) == (30, 15)
    room.moves = [{"k": "speed", "seat": host, "v": "quick", "at": 1.0}]
    assert (ra.lot_seconds(room), ra.bid_window(room)) == (6, 8)
    room.moves.append({"k": "speed", "seat": host, "v": "standard", "at": 2.0})
    assert (ra.lot_seconds(room), ra.bid_window(room)) == (30, 15)


def test_a_repeated_speed_records_nothing(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_speed, host, "standard")
    assert load(conn, code).moves == []
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    assert _speeds(load(conn, code)) == ["quick"]


def test_the_speed_can_change_while_paused(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_paused, host, True)
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    assert ra.speed(load(conn, code)) == "quick"


def test_every_seat_is_told_in_the_chat(deck, clock):
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    lines = [b for c, n, b in conn.messages if c == code and "clock" in b]
    assert lines == ["⏱ The host set a quick clock: 6s a lot, a bid leaves 8s, a fill pick 10s, "
                     "from the next lot or pick."]
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")      # a repeat says nothing
    assert len([b for c, n, b in conn.messages if c == code and "clock" in b]) == 1


def test_a_sped_up_auction_replays_as_the_same_auction(deck, clock):
    """The speed changes only clocks: with its moves the auction is the auction without
    them, lot for lot and sale for sale."""
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, clock)
    ra.submit(conn, code, deck, ra.set_speed, host, "quick")
    ra.submit(conn, code, deck, ra.pass_lot, host, "set")
    ra.submit(conn, code, deck, ra.set_speed, host, "relaxed")
    room = load(conn, code)
    humans = {pid: p.franchise for pid, p in room.players.items() if not p.is_cpu}
    bare = ra._replay(room.seed, humans, [m for m in room.moves if m["k"] == "skip_set"], deck)
    got = ra.replay(room, deck)
    assert [(s.lot.index, s.winner, s.price) for s in got.auction.sales] == \
        [(s.lot.index, s.winner, s.price) for s in bare.auction.sales]
    assert len(got.auction.sales) > 0


def test_the_host_bar_offers_the_three_speeds():
    """[A369] The page draws the speed control beside the pause button, for the host only,
    and sends the speed it names to the speed route."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "web" / "static" / "auction.js").read_text()
    bar = src[src.index("function renderPauseBar"):src.index("function renderPreBar")]
    assert "renderSpeed(d, host && live)" in bar
    names = src[src.index("const SPEED_NAMES"):src.index("function renderSpeed")]
    assert sorted(set(__import__("re").findall(r"(\w+):", names))) == sorted(ra.SPEEDS)
    assert "roomAuctionPost('speed', {speed: v})" in src
