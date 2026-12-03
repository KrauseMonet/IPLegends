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
                   "purse": 12000, "squad_size": 18, "overseas_cap": 6,
                   "era": 0, "rival": 100, "marquee": 12,
                   "premoves": 1}                      # [A350] on unless the host turns it off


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
    ({"rival": 80}, "mini", "cannot change"),               # [A350] trades it has now; not this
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


def test_the_lobby_offers_a_mini_auction_its_clocks_and_its_pre_auction_moves():
    """[A350] A mini room's squads and purses are the real ones, so beyond the clocks only
    the trades and retentions before the auction, and how many trades a team may make."""
    keys = {o["key"] for o in hr.options("mini")}
    assert keys == {"lot_seconds", "bid_window", "fill_seconds", "twelve_seconds",
                    "trades", "premoves"}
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
    # [A335] stage C's rules only with the standard economy: the 39 other economies with
    # standard stage C rules, plus the standard economy with 4 eras x 3 rivals x 3 marquees
    assert len(hr.offered_economies("auction")) == 39 + 36   # 4 purses x 2 squads x 5 overseas
    assert len(hr.offered_economies("mega")) == 14 + 36      # 3 purse/squad pairs x 5
    assert [12000, 18, 6, 0, 100, 12] in hr.offered_economies("mega")
    assert [12000, 18, 6, 2008, 125, 24] in hr.offered_economies("auction")
    assert [15000, 18, 6, 2008, 100, 12] not in hr.offered_economies("auction")
    assert [15000, 18, 6, 0, 125, 12] not in hr.offered_economies("auction")
    assert [15000, 18, 6, 0, 100, 0] not in hr.offered_economies("auction")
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


# --- stage C [A335]: the era, rival bidding and the marquee -------------------------------

ERAS = {2008: (2008, 2015), 2016: (2016, 2026), 2020: (2020, 2026)}


def test_the_eras_offered_are_the_measured_ones():
    assert au.ERAS == ERAS
    assert hr.by_key()["era"].choices == (0, 2008, 2016, 2020)
    assert hr.by_key()["rival"].choices == (80, 100, 125)
    assert hr.by_key()["marquee"].choices == (0, 12, 24)


def test_an_era_is_offered_with_the_standard_economy_only():
    assert hr.economy_refusal("auction", 12000, 18, 6, 2016) is None
    assert hr.economy_refusal("mega", 12000, 18, 6, 2020) is None
    for purse, squad, overseas in ((15000, 18, 6), (12000, 21, 6), (12000, 18, 7)):
        assert "standard purse" in hr.economy_refusal("auction", purse, squad, overseas, 2008)
    with pytest.raises(hr.HouseRuleError, match="standard purse"):
        hr.parse({"era": 2008, "purse": 15000}, "auction")
    with pytest.raises(hr.HouseRuleError, match="cannot change"):
        hr.parse({"era": 2008}, "mini")


def test_rival_bidding_and_the_marquee_need_the_standard_economy_too():
    """Measured only against the standard purse and squads, so offered only there."""
    assert hr.economy_refusal("auction", 12000, 18, 6, 0, 125, 24) is None
    assert "rival bidding" in hr.economy_refusal("auction", 8000, 18, 4, 0, 125, 12)
    assert "marquee" in hr.economy_refusal("mega", 15000, 21, 6, 0, 100, 0)
    with pytest.raises(hr.HouseRuleError, match="rival bidding"):
        hr.parse({"rival": 80, "squad_size": 21}, "auction")
    with pytest.raises(hr.HouseRuleError, match="marquee"):
        hr.parse({"marquee": 24, "purse": 15000}, "mega")


def test_the_room_economy_carries_era_rival_and_marquee():
    e = hr.economy(R(rules={"era": 2016, "rival": 125, "marquee": 24}))
    assert (e.era, e.rival, e.marquee) == ((2016, 2026), 1.25, 24)
    assert (e.purse, e.squad_size, e.overseas_cap) == (12000, 18, 6)
    assert hr.economy(R(rules={"rival": 80})).rival == 0.8
    assert hr.economy(R(rules={"marquee": 0})).marquee == 0
    assert hr.economy(R(pro=False, rules={"era": 2016})) is None


def test_an_era_auction_draws_every_player_from_inside_the_era(deck):
    for era in ERAS.values():
        e = au.Economy.of(era=era)
        for mega in (False, True):
            a = au.run_auction(deck, 5, mega=mega, economy=e)
            lo, hi = era
            assert all(lo <= lot.card.season_year <= hi for lot in a.lots)
            assert all(lo <= c.season_year <= hi for c in a.register)
            assert all(lo <= c.season_year <= hi for t in a.teams for c in t.squad
                       if a.outside_fills == 0)
            assert a.outside and len(a.reserve) < len(a.outside)


def test_a_mega_era_auction_retains_only_seasons_of_that_era(deck):
    a = au.run_auction(deck, 9, mega=True, economy=au.Economy.of(era=(2008, 2015)))
    kept = [c for t in a.teams for c in t.squad[:t.retained]]
    assert kept and all(2008 <= c.season_year <= 2015 for c in kept)
    # Gujarat Titans and Lucknow did not exist before 2022: nobody to keep
    assert all(t.retained == 0 for t in a.teams if t.short in ("GT", "LSG"))


def test_an_era_lists_at_most_four_fifths_of_its_players(deck):
    """It binds once retentions have taken players out of an era (a mega auction): 2008-2015
    has 243 Indian players, so an open auction's 194 slots clear 192 by themselves."""
    e = au.Economy.of(era=(2008, 2015))
    edeck = au.era_deck(deck, e.era)
    kept = frozenset([c.person_id for c in au.draw_seasons(edeck, 3)
                      if c.overseas is not True][:40])
    drawn = [c for c in au.draw_seasons(edeck, 3) if c.person_id not in kept]
    dom = sum(c.overseas is not True for c in drawn)
    ovs = sum(c.overseas is True for c in drawn)
    lots = au.build_catalogue(edeck, 3, kept, economy=e)
    assert sum(x.card.overseas is not True for x in lots) == min(192, int(0.8 * dom))
    assert sum(x.card.overseas is True for x in lots) == min(68, int(0.8 * ovs))
    assert int(0.8 * dom) < 192                 # it binds here


def test_the_fill_round_leaves_the_era_only_when_the_era_has_nobody_left(deck):
    a = au.run_auction(deck, 2, economy=au.Economy.of(era=(2020, 2026)))
    team = a.teams[0]
    team.squad = team.squad[:-1]
    team.paid = team.paid[:-1]
    team.purse += 30
    assert all(2020 <= c.season_year <= 2026 for c in au.fill_options(a, team))
    a.lots, a.register, a.reserve = [], [], []
    wide = au.fill_options(a, team)
    assert wide and any(c.season_year < 2020 for c in wide)


def test_rival_bidding_scales_every_computer_teams_view(deck):
    card = next(c for cs in deck.cards_by_fs.values() for c in cs
                if c.overseas is not True and (c.display or 0) == 80)
    lot = au.Lot(0, card, "BA1", 30)
    base = au.cpu_ceiling(au.make_teams(1)[0], lot, 3, 0)
    for rival in (0.8, 1.25):
        team = au.make_teams(1, economy=au.Economy.of(rival=rival))[0]
        assert team.rival == rival
        assert au.cpu_ceiling(team, lot, 3, 0) == pytest.approx(base * rival, abs=1)


def test_rival_bidding_never_lifts_the_per_player_cap(deck, monkeypatch):
    monkeypatch.setattr(au, "value_curve", lambda display, mega=False, mini=False: 10 ** 7)
    card = next(c for cs in deck.cards_by_fs.values() for c in cs if c.overseas is not True)
    team = au.make_teams(1, economy=au.Economy.of(rival=1.25))[0]
    assert au.cpu_ceiling(team, au.Lot(0, card, "M1", 200), 3, 0) == int(au.MAX_SHARE * au.PURSE)


@pytest.mark.parametrize("size, sets", [(0, []), (12, ["M1"]), (24, ["M1", "M2"])])
def test_the_marquee_is_the_strongest_players_in_sets_of_twelve(deck, size, sets):
    lots = au.build_catalogue(deck, 4, economy=au.Economy.of(marquee=size))
    marquee = [x for x in lots if x.set_code.startswith("M")]
    assert sorted({x.set_code for x in marquee}) == sets
    assert len(marquee) == size and all(
        sum(x.set_code == code for x in marquee) == 12 for code in sets)
    assert [x.set_code.startswith("M") for x in lots] == [True] * size + [False] * (len(lots) - size)
    best = sorted(lots, key=lambda x: (-(x.card.display or 0), -x.card.rating, x.card.person_id))
    assert {x.card.person_id for x in marquee} == {x.card.person_id for x in best[:size]}


def test_an_era_room_completes_with_legal_twelves_from_its_seasons(deck, clock):
    conn = FakeConn()
    code, _, _ = _room(conn, deck, rules={"era": 2008, "rival": 125, "marquee": 24})
    room = run_to_the_end(conn, code, deck, clock)
    assert room.status == "complete", room.failure_reason
    r = ra.replay(room, deck)
    assert all(2008 <= lot.card.season_year <= 2015 for lot in r.auction.lots)
    assert {t.rival for t in r.auction.teams} == {1.25}
    for pid, player, order, impact in rooms.room_sides(room, deck):
        team = next(t for t in r.auction.teams if t.short == player.franchise)
        assert order_errors(order, impact, team.squad) == []


def test_the_lobby_shows_words_for_era_and_rival_bidding():
    opts = {o["key"]: o for o in hr.options("auction")}
    assert opts["era"]["labels"] == ["All seasons", "2008–2015", "2016–2026", "2020–2026"]
    assert opts["rival"]["labels"] == ["Cautious", "Standard", "Fierce"]
    js = (ROOT / "web" / "static" / "room.js").read_text()
    assert "if (o.labels && o.labels.length && i >= 0) return o.labels[i];" in js
    assert "const ECONOMY_KEYS = ['purse', 'squad_size', 'overseas_cap', 'era', 'rival', 'marquee'];" in js


def test_the_rules_route_accepts_every_rule_at_once():
    """The lobby posts every rule together. The route's size limit sat at exactly stage B's
    twelve, so stage C's thirteenth turned every lobby change into a 422 -- found in the
    browser, since every other test calls the room functions, not the route."""
    from web import app as A
    every = {r.key: r.default for r in hr.rules()}
    assert len(every) == 14
    assert A.RoomRulesIn(player_id="x", rules=every).rules == every
