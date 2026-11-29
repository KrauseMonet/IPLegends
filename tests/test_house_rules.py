"""[A331] House rules for Pro auction rooms, stage A: the lot clock, the time a bid leaves
everyone to answer it, the fill-round and twelve clocks, trades per team, and in a mega
auction how many players a team keeps and how many Right to Match cards it holds.

Every number a test expects is written out here rather than read from the code, so moving a
standard value or a choice fails a test instead of moving it with the code (A207's trap).
"""

from __future__ import annotations

import pathlib

import pytest

import game.auction as au
from etl.feasibility import order_errors
from tests.test_room_auction import Clock, load, run_to_the_end  # noqa: F401
from tests.test_rooms import FakeConn
from tools import snapshot_deck
from web import house_rules as hr
from web import room_auction as ra
from web import rooms

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOC = snapshot_deck.read_document()


@pytest.fixture(scope="module")
def deck():
    if DOC is None:
        pytest.skip("no deck snapshot committed")
    return snapshot_deck.deck_from(DOC)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    return c


def _room(conn, deck, game="auction", pro=True, rules=None, start=True, trades=False):
    room, host = rooms.create_room(conn, "league", 30, "Asha", game=game, pro=pro,
                                   trades=trades)
    room, guest = rooms.join_room(conn, room.code, "Ben", deck)
    rooms.choose_franchise(conn, room.code, host, "MI")
    rooms.choose_franchise(conn, room.code, guest, "CSK")
    if rules is not None:
        rooms.set_rules(conn, room.code, host, rules)
    if start:
        rooms.start_room(conn, room.code, host, deck)
    return room.code, host, guest


# --- the rules themselves ------------------------------------------------------------------

def test_the_standard_values_are_the_rules_rooms_have_always_played():
    std = {r.key: r.default for r in hr.rules()}
    assert std == {"lot_seconds": 15, "bid_window": 10, "fill_seconds": 20,
                   "twelve_seconds": 150, "trades": 3, "retentions": 5, "rtm_cards": 6,
                   "purse": 12000, "squad_size": 18, "overseas_cap": 6}


def test_a_bid_window_is_never_under_eight_seconds():
    assert min(hr.by_key()["bid_window"].choices) == 8


def test_parse_keeps_only_what_differs_and_nothing_is_the_standard_rules():
    assert hr.parse({"lot_seconds": 30, "bid_window": 10}, "auction") == {"lot_seconds": 30}
    assert hr.parse({"lot_seconds": 15}, "auction") is None
    assert hr.parse({}, "mega") is None


@pytest.mark.parametrize("raw, game, why", [
    ({"lot_seconds": 12}, "auction", "must be one of"),
    ({"lot_seconds": True}, "auction", "must be one of"),
    ({"bid_window": 5}, "auction", "must be one of"),
    ({"nonsense": 1}, "auction", "no house rule"),
    ({"retentions": 2}, "auction", "cannot change"),        # retentions are a mega auction's
    ({"trades": 3}, "mini", "cannot change"),               # a mini auction has no trades
    ({"rtm_cards": 2}, "mini", "cannot change"),
    ({"lot_seconds": 30}, "draft", "auction rooms"),
])
def test_parse_refuses_what_is_not_on_the_list(raw, game, why):
    with pytest.raises(hr.HouseRuleError, match=why):
        hr.parse(raw, game)


class R:
    def __init__(self, game="auction", pro=True, rules=None):
        self.game, self.pro, self.rules = game, pro, rules


def test_a_rule_counts_only_in_a_pro_room_of_a_game_it_applies_to():
    assert hr.value(R(rules={"lot_seconds": 30}), "lot_seconds") == 30
    assert hr.value(R(pro=False, rules={"lot_seconds": 30}), "lot_seconds") == 15
    assert hr.value(R(game="auction", rules={"retentions": 2}), "retentions") == 5
    assert hr.value(R(game="mega", rules={"retentions": 2}), "retentions") == 2
    assert hr.value(R(rules={"lot_seconds": 31}), "lot_seconds") == 15   # not a choice
    assert hr.changed(R(rules={"lot_seconds": 30, "bid_window": 15})) == {
        "lot_seconds": 30, "bid_window": 15}
    assert hr.changed(R(pro=False, rules={"lot_seconds": 30})) == {}


def test_the_lobby_offers_a_mini_auction_only_its_clocks():
    keys = {o["key"] for o in hr.options("mini")}
    assert keys == {"lot_seconds", "bid_window", "fill_seconds", "twelve_seconds"}
    assert {o["key"] for o in hr.options("mega")} >= {"retentions", "rtm_cards", "trades"}
    assert hr.options("draft") == []


# --- who may set them, and when -----------------------------------------------------------

def test_only_the_host_of_a_pro_room_in_the_lobby_sets_house_rules(deck, clock):
    conn = FakeConn()
    code, host, guest = _room(conn, deck, start=False)
    with pytest.raises(rooms.RoomError, match="only the host"):
        rooms.set_rules(conn, code, guest, {"lot_seconds": 30})
    rooms.set_rules(conn, code, host, {"lot_seconds": 30})
    assert load(conn, code).rules == {"lot_seconds": 30}
    rooms.start_room(conn, code, host, deck)
    with pytest.raises(rooms.RoomError, match="before the auction starts"):
        rooms.set_rules(conn, code, host, {"lot_seconds": 20})

    plain = FakeConn()
    code2, host2, _ = _room(plain, deck, pro=False, start=False)
    with pytest.raises(rooms.RoomError, match="Pro room"):
        rooms.set_rules(plain, code2, host2, {"lot_seconds": 30})


def test_turning_pro_off_drops_the_house_rules(deck, clock):
    conn = FakeConn()
    code, host, _ = _room(conn, deck, rules={"bid_window": 15}, start=False)
    rooms.set_pro(conn, code, host, False)
    assert load(conn, code).rules is None


def test_a_bad_rule_is_refused_as_a_room_error(deck, clock):
    conn = FakeConn()
    code, host, _ = _room(conn, deck, start=False)
    with pytest.raises(rooms.RoomError, match="must be one of"):
        rooms.set_rules(conn, code, host, {"lot_seconds": 12})


# --- the clocks ---------------------------------------------------------------------------

def test_the_first_lot_runs_on_the_house_lot_clock(deck, clock):
    conn = FakeConn()
    code, _, _ = _room(conn, deck, rules={"lot_seconds": 30})
    room = load(conn, code)
    assert ra.replay(room, deck).phase == "bid"
    assert room.turn_started_at == pytest.approx(clock.now + 30)

    std = FakeConn()
    code2, _, _ = _room(std, deck)
    assert load(std, code2).turn_started_at == pytest.approx(clock.now + 15)


def _a_bid(conn, code, deck, host, guest):
    r = ra.replay(load(conn, code), deck)
    pid = next(p for p in (host, guest) if r.team_of[p] != r.leader
               and r.can_bid(r.auction.teams[r.team_of[p]]))
    ra.submit(conn, code, deck, ra.bid, pid, r.next_price)


def test_a_bid_tops_the_clock_up_to_the_house_bid_window(deck, clock):
    conn = FakeConn()
    code, host, guest = _room(conn, deck, rules={"bid_window": 15})
    clock.now += 14                       # one second of the fifteen-second lot left
    _a_bid(conn, code, deck, host, guest)
    assert load(conn, code).turn_started_at == pytest.approx(clock.now + 15)

    std = FakeConn()
    code2, h2, g2 = _room(std, deck)
    clock.now += 14
    _a_bid(std, code2, deck, h2, g2)
    assert load(std, code2).turn_started_at == pytest.approx(clock.now + 10)


def test_the_fill_and_twelve_clocks_follow_the_house_rules(deck, clock):
    conn = FakeConn()
    code, host, _ = _room(conn, deck, rules={"fill_seconds": 30, "twelve_seconds": 240})
    room = load(conn, code)
    r = ra.replay(room, deck)
    r.phase = "fill"
    assert ra._stage_seconds(r, room) == 30
    r.phase = "twelve"
    assert ra._stage_seconds(r, room) == 240
    r.phase = "retain"
    assert ra._stage_seconds(r, room) == ra.RETAIN_SECONDS      # not a house rule


def test_a_resume_leaves_at_least_the_house_bid_window(deck, clock):
    conn = FakeConn()
    code, host, _ = _room(conn, deck, rules={"bid_window": 15})
    room = load(conn, code)
    room.moves = room.moves + [{"k": "pause", "left": 1, "at": clock.now}]
    ra._resume(room, clock.now)
    assert room.turn_started_at == pytest.approx(clock.now + 15)


# --- trades -------------------------------------------------------------------------------

def test_trades_per_team_follow_the_house_rule():
    assert ra.trades_limit(R(game="auction", rules={"trades": 5})) == 5
    assert ra.trades_limit(R(game="auction", rules={"trades": 1})) == 1
    assert ra.trades_limit(R(game="auction", rules={"trades": 2})) == 2   # fewer than a Pro room's three
    assert ra.trades_limit(R(game="auction", rules=None)) == 3          # a Pro room's three
    assert ra.trades_limit(R(game="auction", pro=False, rules={"trades": 5})) == 2


def test_the_replay_plays_the_house_trade_limit(deck, clock):
    conn = FakeConn()
    code, _, _ = _room(conn, deck, rules={"trades": 5}, trades=True)
    ra._CACHE.clear()
    seen = {}
    real = ra._replay

    def spy(*args, **kw):
        seen["limit"] = args[8]
        return real(*args, **kw)
    ra._replay = spy
    try:
        ra.replay(load(conn, code), deck)
    finally:
        ra._replay = real
    assert seen["limit"] == 5


# --- retentions and Right to Match --------------------------------------------------------

def _legal_picks(r, team_index, n):
    team, pool = r.auction.teams[team_index], r.pools[team_index]
    picks, chosen = [], []
    for i, c in enumerate(pool):
        if c.person_id in {x.person_id for x in chosen}:
            continue
        if not au.retention_errors(team, chosen + [c], 6):
            picks.append(i)
            chosen.append(c)
        if len(picks) == n:
            break
    assert len(picks) == n, "the fixture needs a legal set of retentions"
    return picks


def test_a_mega_room_refuses_more_retentions_than_its_house_rule(deck, clock):
    conn = FakeConn()
    code, host, guest = _room(conn, deck, game="mega", rules={"retentions": 2})
    r = ra.replay(load(conn, code), deck)
    assert r.phase == "retain"
    three = _legal_picks(r, r.team_of[host], 3)
    with pytest.raises(rooms.RoomError, match="at most 2 retentions"):
        ra.submit(conn, code, deck, ra.retain, host, three)
    ra.submit(conn, code, deck, ra.retain, host, three[:2])


def test_every_team_keeps_no_more_and_holds_no_more_cards_than_the_house_rules(deck, clock):
    conn = FakeConn()
    code, host, guest = _room(conn, deck, game="mega",
                              rules={"retentions": 2, "rtm_cards": 1})
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.retain, host, _legal_picks(r, r.team_of[host], 2))
    ra.submit(conn, code, deck, ra.retain, guest, [])
    r = ra.replay(load(conn, code), deck)
    assert r.phase != "retain"
    teams = r.auction.teams
    assert max(t.retained for t in teams) == 2, "some computer team would have kept more"
    assert all(t.retained <= 2 for t in teams)
    assert all(t.rtm == min(1, 6 - t.retained) for t in teams)
    assert {t.rtm for t in teams} == {1}


def test_with_no_retentions_every_team_starts_with_a_full_purse(deck, clock):
    conn = FakeConn()
    code, host, guest = _room(conn, deck, game="mega", rules={"retentions": 0})
    r = ra.replay(load(conn, code), deck)
    with pytest.raises(rooms.RoomError, match="at most 0 retentions"):
        ra.submit(conn, code, deck, ra.retain, host, _legal_picks(r, r.team_of[host], 1))
    ra.submit(conn, code, deck, ra.retain, host, [])
    ra.submit(conn, code, deck, ra.retain, guest, [])
    r = ra.replay(load(conn, code), deck)
    assert all(t.retained == 0 and t.purse == au.PURSE and t.rtm == 6 for t in r.auction.teams)


def test_the_timeouts_suggestion_keeps_within_the_house_rule(deck, clock):
    conn = FakeConn()
    code, host, _ = _room(conn, deck, game="mega", rules={"retentions": 1})
    r = ra.replay(load(conn, code), deck)
    assert len(ra.retention_suggestion(r, r.team_of[host])) <= 1


def test_a_standard_mega_room_retains_as_it_always_has(deck, clock):
    """No house rules: the computer teams keep their usual numbers and every card count is
    six less the retentions, exactly as before A331."""
    conn = FakeConn()
    code, host, guest = _room(conn, deck, game="mega", pro=False)
    ra.submit(conn, code, deck, ra.retain, host, [])
    ra.submit(conn, code, deck, ra.retain, guest, [])
    r = ra.replay(load(conn, code), deck)
    assert max(t.retained for t in r.auction.teams) > 2
    assert all(t.rtm == 6 - t.retained for t in r.auction.teams)


# --- what every seat sees -----------------------------------------------------------------

def test_the_room_state_carries_the_rules_and_the_lobby_carries_the_options(deck, clock, monkeypatch):
    from web import app as A
    conn = FakeConn()
    code, host, guest = _room(conn, deck, game="mega", rules={"lot_seconds": 30}, start=False)
    out = A._room_state_out(load(conn, code), deck, caller_id=guest)
    assert out.house_rules == {"lot_seconds": 30}
    assert {o["key"] for o in out.house_rule_options} >= {"lot_seconds", "retentions"}
    rooms.start_room(conn, code, host, deck)
    out = A._room_state_out(load(conn, code), deck, caller_id=guest)
    assert out.house_rules == {"lot_seconds": 30} and out.house_rule_options == []


def test_a_mega_rooms_retention_screen_reads_the_house_rules(deck, clock):
    from web import app as A
    conn = FakeConn()
    code, host, _ = _room(conn, deck, game="mega", rules={"retentions": 2, "rtm_cards": 3})
    out = A._room_state_out(load(conn, code), deck, caller_id=host)
    assert out.auction.retention_slabs == list(au.RETENTION_SLABS[:2])
    assert out.auction.rtm_cards == 3


def test_the_rules_route_is_routed_and_the_lobby_draws_the_rules():
    from web.app import app
    assert "/api/rooms/{code}/rules" in app.openapi()["paths"]
    js = (ROOT / "web" / "static" / "room.js").read_text()
    # the call from the lobby, not the function's own definition (which also names it)
    assert "if (auction) renderLobbyRules(r);" in js and "/api/rooms/${ROOM_CODE}/rules" in js
    assert "${ruleOf(r, 'lot_seconds')}s a lot · a bid leaves ${ruleOf(r, 'bid_window')}s" in js
    html = (ROOT / "web" / "static" / "room.html").read_text()
    assert 'id="lobbyRules"' in html


# --- stage B [A334]: the money and the squads ----------------------------------------------

@pytest.mark.parametrize("game, purse, squad, overseas, offered", [
    ("auction", 8000, 18, 4, True), ("auction", 15000, 21, 8, True),
    ("auction", 8000, 21, 4, True), ("auction", 10000, 18, 8, True),
    ("mega", 12000, 18, 6, True), ("mega", 15000, 21, 7, True), ("mega", 15000, 18, 4, True),
    ("mega", 12000, 21, 6, False), ("mega", 10000, 18, 6, False), ("mega", 8000, 18, 6, False),
    ("mega", 10000, 21, 8, False),
])
def test_only_measured_money_and_squad_combinations_are_offered(game, purse, squad, overseas, offered):
    assert (hr.economy_refusal(game, purse, squad, overseas) is None) is offered


def test_the_offered_list_is_exactly_the_combinations_that_pass():
    assert len(hr.offered_economies("auction")) == 40     # 4 purses x 2 squads x 5 overseas
    assert len(hr.offered_economies("mega")) == 15        # 3 purse/squad pairs x 5
    assert [12000, 18, 6] in hr.offered_economies("mega")
    assert hr.offered_economies("mini") == [] and hr.offered_economies("draft") == []


def test_parse_refuses_a_combination_that_is_not_offered():
    with pytest.raises(hr.HouseRuleError, match="not enough for a squad of 21"):
        hr.parse({"squad_size": 21}, "mega")                       # at the standard ₹120 cr
    assert hr.parse({"purse": 15000, "squad_size": 21}, "mega") == {"purse": 15000, "squad_size": 21}
    for squad in (15, 25):                    # measured to strand a team now and then
        with pytest.raises(hr.HouseRuleError, match="must be one of 18, 21"):
            hr.parse({"squad_size": squad}, "auction")
    with pytest.raises(hr.HouseRuleError, match="cannot change"):
        hr.parse({"purse": 15000}, "mini")


def test_the_economy_is_none_for_the_standard_rules_and_outside_a_pro_room():
    assert hr.economy(R(rules=None)) is None
    assert hr.economy(R(pro=False, rules={"purse": 15000})) is None
    assert hr.economy(R(rules={"purse": 15000, "squad_size": 21})) == au.Economy(15000, 21, 6)


def test_the_catalogue_grows_with_the_places_of_each_kind():
    assert au.catalogue_sizes() == (192, 68)
    assert au.catalogue_sizes(au.Economy.of(12000, 25, 8)) == (round(192 * 17 / 12), round(68 * 8 / 6))
    assert au.catalogue_sizes(au.Economy.of(12000, 15, 4)) == (round(192 * 11 / 12), round(68 * 4 / 6))


def test_retention_slabs_scale_with_the_purse_on_the_25_lakh_ladder():
    assert au.retention_slabs(au.PURSE) == (1800, 1400, 1100, 1800, 1400)
    assert au.retention_slabs(15000) == (2250, 1750, 1375, 2250, 1750)
    assert all(x % 25 == 0 for x in au.retention_slabs(10000))


def test_a_standard_economy_builds_exactly_the_standard_auction(deck):
    for seed in (1, 2, 3):
        a = au.build_catalogue(deck, seed)
        b = au.build_catalogue(deck, seed, economy=au.Economy.of())
        assert [(x.card.person_id, x.set_code, x.base) for x in a] == \
               [(x.card.person_id, x.set_code, x.base) for x in b]
    assert au.make_teams(4) == au.make_teams(4, economy=au.Economy.of())


def test_a_computer_team_never_pays_more_than_a_quarter_of_its_own_purse(deck, monkeypatch):
    """The cap only binds on a player valued past it, so the value is made enormous."""
    monkeypatch.setattr(au, "value_curve", lambda display, mega=False, mini=False: 10 ** 7)
    card = next(c for cs in deck.cards_by_fs.values() for c in cs if c.overseas is not True)
    for budget in (8000, 15000):
        team = au.make_teams(1, economy=au.Economy.of(budget, 18, 6))[0]
        assert team.budget == team.purse == budget
        lot = au.Lot(0, card, "M1", 200)
        assert au.cpu_ceiling(team, lot, 3, 0) == int(au.MAX_SHARE * budget)


def test_a_pro_room_plays_its_purse_and_squads(deck, clock):
    from web import app as A
    conn = FakeConn()
    code, host, guest = _room(conn, deck, rules={"purse": 15000, "squad_size": 21,
                                                 "overseas_cap": 7})
    room = load(conn, code)
    r = ra.replay(room, deck)
    assert {(t.budget, t.purse, t.squad_size, t.overseas_cap) for t in r.auction.teams} == {
        (15000, 15000, 21, 7)}
    dom, ovs = au.catalogue_sizes(au.Economy.of(15000, 21, 7))
    assert len(r.auction.lots) == dom + ovs
    out = A._room_state_out(room, deck, caller_id=host)
    assert (out.auction.purse_total, out.auction.squad_size, out.auction.squad_overseas_cap) == (
        15000, 21, 7)


def test_a_room_with_a_changed_economy_completes_with_legal_twelves(deck, clock):
    conn = FakeConn()
    code, _, _ = _room(conn, deck, rules={"purse": 8000, "squad_size": 21, "overseas_cap": 4})
    room = run_to_the_end(conn, code, deck, clock)
    assert room.status == "complete", room.failure_reason
    r = ra.replay(room, deck)
    for team in r.auction.teams:
        assert len(team.squad) == 21 and team.overseas <= 4
    for pid, player, order, impact in rooms.room_sides(room, deck):
        team = next(t for t in r.auction.teams if t.short == player.franchise)
        assert order_errors(order, impact, team.squad) == []


def test_a_mega_room_scales_its_retention_prices_with_its_purse(deck, clock):
    from web import app as A
    conn = FakeConn()
    code, host, guest = _room(conn, deck, game="mega", rules={"purse": 15000, "squad_size": 21})
    out = A._room_state_out(load(conn, code), deck, caller_id=host)
    assert out.auction.retention_slabs == list(au.retention_slabs(15000))
    r = ra.replay(load(conn, code), deck)
    ra.submit(conn, code, deck, ra.retain, host, _legal_picks(r, r.team_of[host], 2))
    ra.submit(conn, code, deck, ra.retain, guest, [])
    r = ra.replay(load(conn, code), deck)
    mine = r.auction.teams[r.team_of[host]]
    assert mine.paid[:2] == [2250, 1750] and mine.purse == 15000 - 4000


def test_a_legend_is_checked_against_the_rooms_own_overseas_places():
    t = au.Team(0, "MI", "Mumbai Indians", overseas_cap=4, squad_size=15)
    os_card = next(c for cs in snapshot_deck.deck_from(DOC).cards_by_fs.values() for c in cs
                   if c.overseas is True)
    others = [c for cs in snapshot_deck.deck_from(DOC).cards_by_fs.values() for c in cs
              if c.overseas is True and c.person_id != os_card.person_id][:4]
    t.legends = [os_card]
    assert any("overseas" in e for e in ra.legend_errors(t, others))
    t.overseas_cap = 6
    assert not any("overseas" in e for e in ra.legend_errors(t, others))


def test_the_lobby_disables_combinations_that_are_not_offered():
    js = (ROOT / "web" / "static" / "room.js").read_text()
    assert "economyOffered(r, o.key, c) ? '' : ' disabled'" in js
    assert "r.house_economies" in js
