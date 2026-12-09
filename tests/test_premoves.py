"""[A348] Pre-auction trades and retentions for Pro mini rooms, phase 2: the rules.

The arithmetic is checked against the real preset's own salaries and purses; each refusal
is checked on a small preset built so that its one limit is the one that binds.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from game import auction as au
from game.premoves import (PreMoveError, Retention, Trade, apply_premoves, apply_retention,
                           apply_trade, reserve, retention_errors, trade_errors)
from tools.snapshot_mini import load_preset


@pytest.fixture(scope="module")
def preset():
    p = load_preset()
    if p is None:
        pytest.skip("the 2027 mini preset is not built")
    return p


def by_name(preset, short, name):
    return next(c for c in preset.squads[short] if c.name == name)


def released(preset, short, name):
    return next((c, pay) for c, pay in preset.released[short] if c.name == name)


def sales(preset, seed=7):
    a = au.run_mini_auction(preset, seed)
    return [(s.lot.card.person_id, s.round, s.winner, s.price) for s in a.sales]


# ---------------------------------------------------------------- nothing changes by default

def test_no_moves_is_the_very_same_auction(preset):
    assert apply_premoves(preset) is preset
    assert apply_premoves(preset, [], [Retention("MI")]) is preset
    assert sales(apply_premoves(preset, [], [Retention("MI")])) == sales(preset)


# ---------------------------------------------------------------- trades

def test_a_swap_moves_each_purse_by_the_salary_difference(preset):
    hardik = by_name(preset, "PBKS", "Hardik Pandya")
    chahal = by_name(preset, "PBKS", "Yuzvendra Chahal")
    bumrah = by_name(preset, "MI", "Jasprit Bumrah")
    pay_h, pay_b = preset.salary[hardik.person_id], preset.salary[bumrah.person_id]
    before = preset.purse["PBKS"]
    after = apply_trade(preset, Trade("PBKS", "MI", hardik.person_id, bumrah.person_id))
    assert bumrah in after.squads["PBKS"] and hardik not in after.squads["PBKS"]
    assert hardik in after.squads["MI"] and bumrah not in after.squads["MI"]
    assert chahal in after.squads["PBKS"]
    assert after.purse["PBKS"] == preset.purse["PBKS"] + pay_h - pay_b
    assert after.purse["MI"] == preset.purse["MI"] - pay_h + pay_b
    assert after.salary == preset.salary                     # each keeps his salary
    assert preset.purse["PBKS"] == before                    # the original is untouched


def test_a_cash_trade_is_paid_for_at_the_players_salary(preset):
    chahal = by_name(preset, "PBKS", "Yuzvendra Chahal")
    pay = preset.salary[chahal.person_id]
    after = apply_trade(preset, Trade("PBKS", "DC", chahal.person_id))
    assert chahal in after.squads["DC"] and chahal not in after.squads["PBKS"]
    assert after.purse["PBKS"] == preset.purse["PBKS"] + pay
    assert after.purse["DC"] == preset.purse["DC"] - pay
    assert len(after.squads["DC"]) == len(preset.squads["DC"]) + 1


def test_a_player_who_arrived_in_a_trade_cannot_be_traded_on(preset):
    chahal = by_name(preset, "PBKS", "Yuzvendra Chahal")
    with pytest.raises(PreMoveError, match="arrived in a trade"):
        apply_premoves(preset, [Trade("PBKS", "DC", chahal.person_id),
                                Trade("DC", "MI", chahal.person_id)])
    # nor asked for in a swap, from the side that now holds him
    bumrah = by_name(preset, "MI", "Jasprit Bumrah")
    with pytest.raises(PreMoveError, match="arrived in a trade"):
        apply_premoves(preset, [Trade("PBKS", "DC", chahal.person_id),
                                Trade("MI", "DC", bumrah.person_id, chahal.person_id)])


def test_trades_name_real_players_of_two_different_teams(preset):
    chahal = by_name(preset, "PBKS", "Yuzvendra Chahal")
    assert trade_errors(preset, Trade("PBKS", "PBKS", chahal.person_id)) == [
        "a team cannot trade with itself"]
    assert "not in DC's squad" in trade_errors(preset, Trade("DC", "MI", chahal.person_id))[0]
    bumrah = by_name(preset, "MI", "Jasprit Bumrah")
    assert "not in DC's squad" in trade_errors(
        preset, Trade("PBKS", "DC", chahal.person_id, bumrah.person_id))[0]


# ---------------------------------------------------------------- the limits, each where it binds

def small(preset, squads, purse):
    """A preset of the real cards, with squads and purses chosen so one limit binds."""
    return replace(preset, squads=squads, purse=purse,
                   squad_size={s: 25 for s in squads}, overseas_cap={s: 8 for s in squads})


def cards(preset, overseas, n, skip=()):
    pool = [c for cs in preset.squads.values() for c in cs
            if bool(c.overseas) == overseas and c.person_id not in skip]
    return pool[:n]


def test_a_trade_cannot_take_a_squad_past_25(preset):
    full = cards(preset, False, 25)
    mover = cards(preset, False, 1, skip={c.person_id for c in full})
    p = small(preset, {"A": mover + cards(preset, False, 17, skip={c.person_id for c in full + mover}),
                       "B": full}, {"A": 5000, "B": 5000})
    errs = trade_errors(p, Trade("A", "B", mover[0].person_id))
    assert errs == ["B would have 26 players (at most 25)"]
    # the same trade as a swap leaves B at 25, which is allowed
    assert trade_errors(p, Trade("A", "B", mover[0].person_id, full[0].person_id)) == []


def test_a_trade_cannot_take_a_squad_past_eight_overseas(preset):
    eight = cards(preset, True, 8)
    os_mover = cards(preset, True, 1, skip={c.person_id for c in eight})
    home = cards(preset, False, 18)
    p = small(preset, {"A": os_mover + home[:10], "B": eight + home[10:18]},
              {"A": 5000, "B": 5000})
    assert trade_errors(p, Trade("A", "B", os_mover[0].person_id, home[10].person_id)) == [
        "B would have 9 overseas players (at most 8)"]
    # for one of B's overseas players instead, B stays at eight
    assert trade_errors(p, Trade("A", "B", os_mover[0].person_id, eight[0].person_id)) == []


def test_a_trade_must_leave_enough_to_reach_18(preset):
    a_side = cards(preset, False, 10)
    mover = a_side[0]
    pay = preset.salary[mover.person_id]
    b_side = cards(preset, False, 12, skip={c.person_id for c in a_side})
    # after buying him, B has 13 players and must keep 5 x 30 lakh = 150 lakh
    p = small(preset, {"A": a_side, "B": b_side}, {"A": 5000, "B": pay + 149})
    errs = trade_errors(p, Trade("A", "B", mover.person_id))
    assert len(errs) == 1 and errs[0].startswith("B would have ₹1.49 cr left, short of the ₹1.5 cr")
    p = small(preset, {"A": a_side, "B": b_side}, {"A": 5000, "B": pay + 150})
    assert trade_errors(p, Trade("A", "B", mover.person_id)) == []
    assert reserve(13) == 150 and reserve(18) == 0 and reserve(25) == 0


# ---------------------------------------------------------------- retentions

def test_releasing_a_player_refunds_his_salary_and_lists_him(preset):
    bumrah = by_name(preset, "MI", "Jasprit Bumrah")
    pay = preset.salary[bumrah.person_id]
    after = apply_retention(preset, Retention("MI", release=(bumrah.person_id,)))
    assert bumrah not in after.squads["MI"]
    assert after.purse["MI"] == preset.purse["MI"] + pay
    lot = next(l for l in after.lots if l[0].person_id == bumrah.person_id)
    assert lot[1] == au.base_price(bumrah) and lot[2] is True          # capped
    assert lot[0].franchise is None and lot[0].display == bumrah.display
    assert after.notes[bumrah.person_id].startswith("Released by MI before the auction.")
    # in the auction's capped sets
    cat = au.mini_catalogue(after.lots, 7)
    assert not next(l for l in cat if l.card.person_id == bumrah.person_id).set_code.startswith("U")
    assert len(after.lots) == len(preset.lots) + 1


def test_an_uncapped_release_goes_into_the_uncapped_sets(preset):
    kartik = by_name(preset, "CSK", "Kartik Sharma")
    assert kartik.person_id not in preset.capped
    after = apply_retention(preset, Retention("CSK", release=(kartik.person_id,)))
    cat = au.mini_catalogue(after.lots, 7)
    assert next(l for l in cat if l.card.person_id == kartik.person_id).set_code.startswith("U")


def test_re_signing_costs_his_2026_salary_and_takes_him_off_the_list(preset):
    pathirana, pay = released(preset, "KKR", "Matheesha Pathirana")
    on_list = any(l[0].person_id == pathirana.person_id for l in preset.lots)
    after = apply_retention(preset, Retention("KKR", resign=(pathirana.person_id,)))
    assert pathirana in after.squads["KKR"]
    assert after.purse["KKR"] == preset.purse["KKR"] - pay == 4165 - 1800
    assert after.salary[pathirana.person_id] == 1800
    assert not any(l[0].person_id == pathirana.person_id for l in after.lots)
    assert len(after.lots) == len(preset.lots) - on_list
    assert pathirana.person_id not in {c.person_id for c, _ in after.released["KKR"]}


def test_a_retention_names_its_own_players_only(preset):
    bumrah = by_name(preset, "MI", "Jasprit Bumrah")
    pathirana, _ = released(preset, "KKR", "Matheesha Pathirana")
    assert retention_errors(preset, Retention("KKR", release=(bumrah.person_id,))) == [
        "that player is not in KKR's squad"]
    assert retention_errors(preset, Retention("MI", resign=(pathirana.person_id,))) == [
        "that player was not released by MI"]
    assert retention_errors(preset, Retention("MI", release=(bumrah.person_id,) * 2)) == [
        "a player is named twice"]


def test_re_signing_cannot_take_a_squad_past_25(preset):
    # GT kept 22; their six releases cost Rs 6.85 cr of their Rs 8.75 cr, so it is the
    # squad size, not the money, that refuses re-signing all six
    everyone = tuple(c.person_id for c, _ in preset.released["GT"])
    assert len(preset.squads["GT"]) == 22 and len(everyone) == 6
    assert retention_errors(preset, Retention("GT", resign=everyone)) == [
        "GT would have 28 players (at most 25)"]
    assert retention_errors(preset, Retention("GT", resign=everyone[:3])) == []


def test_re_signing_must_leave_enough_to_reach_18(preset):
    pathirana, pay = released(preset, "KKR", "Matheesha Pathirana")
    ten = cards(preset, False, 10)
    # after re-signing him KKR hold 11 and must keep 7 x 30 lakh = 210 lakh
    tight = small(preset, {"KKR": ten}, {"KKR": pay + 209})
    errs = retention_errors(tight, Retention("KKR", resign=(pathirana.person_id,)))
    assert len(errs) == 1 and errs[0].startswith("KKR would have ₹2.09 cr left, short of the ₹2.1 cr")
    enough = small(preset, {"KKR": ten}, {"KKR": pay + 210})
    assert retention_errors(enough, Retention("KKR", resign=(pathirana.person_id,))) == []
    # releasing a player in the same retention pays for it: with one of the ten gone KKR
    # hold 10 after the re-sign, must keep 8 x 30 = 240 lakh, and have 209 + his salary
    dear = next(c for c in ten if tight.salary[c.person_id] >= 100)
    assert retention_errors(tight, Retention("KKR", release=(dear.person_id,),
                                             resign=(pathirana.person_id,))) == []
    cheap = small(preset, {"KKR": ten}, {"KKR": pay + 209 - tight.salary[dear.person_id] + 30})
    errs = retention_errors(cheap, Retention("KKR", release=(dear.person_id,),
                                             resign=(pathirana.person_id,)))
    assert len(errs) == 1 and "short of the ₹2.4 cr" in errs[0]


def test_one_retention_a_team(preset):
    with pytest.raises(PreMoveError, match="already made its retentions"):
        apply_premoves(preset, [], [Retention("MI"), Retention("MI")])


# ---------------------------------------------------------------- the auction runs on the result

def test_the_mini_auction_runs_on_a_preset_with_moves(preset):
    bumrah = by_name(preset, "MI", "Jasprit Bumrah")
    hardik = by_name(preset, "PBKS", "Hardik Pandya")
    pathirana, _ = released(preset, "KKR", "Matheesha Pathirana")
    chahal = by_name(preset, "PBKS", "Yuzvendra Chahal")
    moved = apply_premoves(
        preset,
        [Trade("PBKS", "DC", chahal.person_id)],
        [Retention("MI", release=(bumrah.person_id,)),
         Retention("PBKS", release=(hardik.person_id,)),
         Retention("KKR", resign=(pathirana.person_id,))])
    a = au.run_mini_auction(moved, 7)
    sold = {s.lot.card.person_id: s for s in a.sales if s.winner is not None}
    listed = {s.lot.card.person_id for s in a.sales}
    assert bumrah.person_id in listed and hardik.person_id in listed
    assert pathirana.person_id not in listed
    assert bumrah.person_id in sold                          # a star does not go unsold
    for t in a.teams:
        assert au.MINI_SQUAD_MIN <= len(t.squad) <= t.squad_size
        assert sum(c.overseas is True for c in t.squad) <= t.overseas_cap
        assert t.purse >= 0
    kkr = next(t for t in a.teams if t.short == "KKR")
    assert pathirana in kkr.squad


# ---------------------------------------------------------------- phase 4: measured [A351]

def test_a_team_rebuilt_from_nothing_ends_with_a_legal_twelve(preset):
    """Before A351 a franchise that released everyone could reach exactly 18 players with
    its money gone and no legal twelve -- seed 2 left MI so. Every team now ends legal."""
    from tools.mini_calibration import movers, policy_moves
    for seed in (1, 2, 7, 12, 14):                     # each failed before the fix
        p, released = policy_moves(preset, "everyone", movers(preset, 2, seed), seed)
        assert released
        a = au.run_mini_auction(p, seed)
        assert all(au.twelve_feasible(t.squad, 0) for t in a.teams), seed
        assert all(len(t.squad) >= au.MINI_SQUAD_MIN for t in a.teams)


def test_a_mini_team_counts_only_the_places_it_must_fill(preset):
    """A team that only has to reach 18 cannot count on places past 18 to make a twelve
    legal: at 17, a buy must leave it legal at 18. A legal squad is not held back."""
    pool = [c for cs in preset.squads.values() for c in cs]
    t = next(x for x in au.make_mini_teams(preset, 0) if x.short == "MI")
    # MI's squad without its keepers, made up to 17 with players who cannot keep: short of a
    # legal twelve for want of a keeper and nothing else
    base = [c for c in t.squad if not c.keeper_eligible]
    extra = [c for c in pool if not c.keeper_eligible and not c.overseas and c not in base]
    t.squad = base + extra[:17 - len(base)]
    t.paid = [0] * len(t.squad)
    keeper = next(c for c in pool if c.keeper_eligible and not c.overseas and c not in t.squad)
    other = next(c for c in extra[17 - len(base):] if au.twelve_feasible(t.squad + [c], 7))
    assert len(t.squad) == 17 and t.required_places == 1
    assert not au.twelve_feasible(t.squad, 0) and au.twelve_feasible(t.squad + [keeper], 0)
    # the old bound let him buy `other`, counting on places past 18 to find a keeper later
    assert au.twelve_feasible(t.squad + [other], t.open_places - 1)
    assert not t.may_buy(other)
    assert t.may_buy(keeper)
    # a squad already legal is never held back by the rule
    ok = au.make_mini_teams(preset, 0)[1]
    assert au.twelve_feasible(ok.squad, 0)
    spare = next(c for c in pool if c not in ok.squad and not c.overseas)
    assert ok.may_buy(spare)
