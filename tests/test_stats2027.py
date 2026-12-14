"""[A356] Domestic, league and T20I figures for the official 2027 list, the two-key links behind
them, and the mini auction built from the official list."""
from __future__ import annotations

import collections
import csv
import json
import zipfile

import pytest

from etl import stats2027 as S
from etl.derive_people import OVERRIDES, read_override
from game import auction as au
from game import mini2027 as M


# ---------------------------------------------------------------- counting, on built matches

def _ball(batter, bowler, runs=0, *, non="X", extras=None, wicket=None):
    d = {"batter": batter, "bowler": bowler, "non_striker": non,
         "runs": {"batter": runs, "extras": sum((extras or {}).values()), "total": runs}}
    if extras:
        d["extras"] = extras
    if wicket:
        d["wickets"] = [wicket]
    return d


def _match(deliveries, *, season="2026/27", super_over=None, date="2026-11-20"):
    names = ["A", "B", "C", "X", "Y"]
    innings = [{"team": "T1", "overs": [{"over": 0, "deliveries": deliveries}]}]
    if super_over:
        innings.append({"team": "T2", "super_over": True, "overs": [{"over": 0, "deliveries": super_over}]})
    return {"info": {"season": season, "dates": [date], "gender": "male",
                     "teams": ["T1", "T2"], "players": {"T1": ["A", "B", "X"], "T2": ["C", "Y"]},
                     "registry": {"people": {n: f"id{n}" for n in names}}},
            "innings": innings}


def _scan(tmp_path, *matches):
    path = tmp_path / "m.zip"
    with zipfile.ZipFile(path, "w") as z:
        for i, m in enumerate(matches):
            z.writestr(f"{i}.json", json.dumps(m))
    return S.scan(path, "sma")


def test_a_wide_is_no_ball_faced_and_a_no_ball_is(tmp_path):
    lines, _, _ = _scan(tmp_path, _match([
        _ball("A", "C", 0, extras={"wides": 1}), _ball("A", "C", 4, extras={"noballs": 1}),
        _ball("A", "C", 1)]))
    a = lines[("idA", "2026/27")]
    assert (a.runs, a.balls) == (5, 2)


def test_a_bowler_is_charged_wides_and_no_balls_but_never_byes_or_leg_byes(tmp_path):
    lines, _, _ = _scan(tmp_path, _match([
        _ball("A", "C", 0, extras={"wides": 2}), _ball("A", "C", 1, extras={"noballs": 1}),
        _ball("A", "C", 0, extras={"byes": 4}), _ball("A", "C", 0, extras={"legbyes": 1}),
        _ball("A", "C", 2)]))
    c = lines[("idC", "2026/27")]
    assert c.conceded == 2 + 2 + 2          # wides 2, no-ball 1 + 1 off the bat, then 2
    assert c.balls_bowled == 3              # neither the wide nor the no-ball is legal


def test_only_the_bowlers_own_wickets_and_a_retirement_is_no_dismissal(tmp_path):
    lines, _, _ = _scan(tmp_path, _match([
        _ball("A", "C", 0, wicket={"player_out": "A", "kind": "run out"}),
        _ball("B", "C", 0, wicket={"player_out": "B", "kind": "bowled"}),
        _ball("X", "C", 0, wicket={"player_out": "X", "kind": "retired hurt"})]))
    assert lines[("idC", "2026/27")].wickets == 1
    assert lines[("idA", "2026/27")].outs == 1 and lines[("idX", "2026/27")].outs == 0


def test_a_super_over_counts_for_nothing(tmp_path):
    lines, _, _ = _scan(tmp_path, _match([_ball("A", "C", 1)],
                                         super_over=[_ball("C", "A", 6, non="Y")]))
    assert lines[("idC", "2026/27")].runs == 0 and lines[("idA", "2026/27")].conceded == 0


def test_batting_position_is_first_arrival_at_either_end(tmp_path):
    _, _, pos = _scan(tmp_path, _match([_ball("A", "C", 1, non="B"), _ball("B", "C", 0, non="A"),
                                        _ball("X", "C", 0, non="B")]))
    assert pos["idA"][1] == 1 and pos["idB"][2] == 1 and pos["idX"][3] == 1


def test_high_score_keeps_the_not_out_and_best_is_most_wickets_then_fewest_runs(tmp_path):
    big = [_ball("A", "C", 6, non="B") for _ in range(9)]            # 54*, never out
    m1 = _match(big + [_ball("B", "C", 0, non="A", wicket={"player_out": "B", "kind": "bowled"})])
    m2 = _match([_ball("A", "C", 0, wicket={"player_out": "A", "kind": "bowled"})])
    lines, _, _ = _scan(tmp_path, m1, m2)
    a, c = lines[("idA", "2026/27")], lines[("idC", "2026/27")]
    assert (a.high, a.high_not_out, a.fifties) == (54, True, 1)
    assert c.best == (1, 0)                 # 1/0 in the second match beats 1/54 in the first


# ---------------------------------------------------------------- linking, on built archives

def _comps(**teams):
    """comps keyed like `load`: each (pid, season) a Line with that team."""
    out = {k: {} for k in S.COMPETITIONS}
    for comp, rows in teams.items():
        for pid, team in rows:
            ln = S.Line()
            ln.team = team
            out[comp][(pid, "2026/27")] = ln
    return out


def _row(name, country="India", state="KSCA", caps=""):
    return {"name": name, "country": country, "state": state, "t20i_caps": caps,
            "person_id": "", "person_id_checked": ""}


def test_an_indian_is_matched_only_within_his_state_associations_smat_team():
    comps = _comps(sma=[("k1", "Karnataka"), ("d1", "Delhi")])
    names = {"k1": {"R Kumar"}, "d1": {"Rohit Kumar"}}
    assert S.link_row(_row("Rohit Kumar", state="KSCA"), comps, names) == ("k1", "name+smat team")
    assert S.link_row(_row("Rohit Kumar", state="DDCA"), comps, names) == ("d1", "name+smat team")
    assert S.link_row(_row("Rohit Kumar", state="TNCA"), comps, names) == ("", "not found")


def test_one_player_under_two_archive_names_is_one_candidate():
    comps = _comps(sma=[("s1", "Saurashtra")])
    names = {"s1": {"S Gajjar", "Sammar Gajjar"}}
    assert S.link_row(_row("Sammar Gajjar", state="SCA"), comps, names)[0] == "s1"


def test_of_two_that_fit_the_one_spelled_out_in_full_is_him():
    comps = _comps(sma=[("a1", "Haryana"), ("a2", "Haryana"), ("a3", "Haryana")])
    names = {"a1": {"Ankit Kumar"}, "a2": {"AS Kumar"}, "a3": {"AK Kumar"}}
    assert S.link_row(_row("Ankit Kumar", state="HCA"), comps, names)[0] == "a1"
    names = {"a2": {"AS Kumar"}, "a3": {"AK Kumar"}}           # nobody spelled out: no link
    assert S.link_row(_row("Ankit Kumar", state="HCA"), comps, names)[0] == ""


def test_an_overseas_player_is_matched_within_his_own_countrys_t20i_players():
    comps = _comps(t20i=[("n1", "New Zealand"), ("e1", "England")])
    names = {"n1": {"J Smith"}, "e1": {"J Smith"}}
    assert S.link_row(_row("Jason Smith", "New Zealand", "", "3"), comps, names) == ("n1", "name+t20i country")


def test_with_no_t20i_an_overseas_link_is_name_only_and_counts_only_once_confirmed():
    comps = _comps(bbl=[("b1", "Sydney Sixers")])
    pid, how = S.link_row(_row("Will Sutherland", "Australia", "", ""), comps, {"b1": {"W Sutherland"}})
    assert (pid, how) == ("b1", "name only")
    assert M.link_id({"cricsheet_id": pid, "how": how}) == ""
    assert M.link_id({"cricsheet_id": pid, "how": how, "cricsheet_checked": "b1"}) == "b1"
    assert M.link_id({"cricsheet_id": "x", "how": "name+smat team", "cricsheet_checked": "none"}) == ""


def test_an_ipl_link_is_kept_as_it_is():
    row = dict(_row("Anyone"), person_id="abc12345")
    assert S.link_row(row, _comps(), {}) == ("abc12345", "ipl record")


# ---------------------------------------------------------------- the committed files

@pytest.fixture(scope="module")
def links():
    rows = read_override(S.LINKS_CSV)
    if not rows:
        pytest.skip("the links are not built")
    return rows


def test_no_linked_player_has_more_t20is_than_the_bcci_credits_him(links):
    # An external check: the PDF's T20I caps against what this module counted. Cricsheet misses
    # matches (and withholds Afghanistan's, A30), so ours may be lower -- never higher.
    checked = 0
    for l in links:
        if M.link_id(l) and l["t20i_caps"]:
            assert int(l["t20i_counted"] or 0) <= int(l["t20i_caps"]), l["name"]
            checked += 1
    close = sum(1 for l in links if M.link_id(l) and l["t20i_caps"]
                and int(l["t20i_caps"]) - int(l["t20i_counted"] or 0) <= 2)
    assert checked >= 60 and close >= 0.75 * checked


def test_every_stat_line_belongs_to_its_players_decided_link(links):
    decided = {l["sr"]: M.link_id(l) for l in links}
    stats = read_override(S.STATS_CSV)
    assert stats and all(s["cricsheet_id"] == decided[s["sr"]] for s in stats)


# ---------------------------------------------------------------- words

def test_stat_words_read_as_a_fan_reads_them():
    row = {"label": "SMAT", "season": "2026-27", "matches": "6", "balls": "142", "runs": "214",
           "high": "71", "high_not_out": "yes", "balls_bowled": "48", "wickets": "3",
           "conceded": "63", "best": "2/11", "comp": "sma"}
    assert M.stat_words(row) == ("SMAT 2026-27: 6 matches, 214 runs at a strike rate of 151 "
                                 "(HS 71*), 3 wickets at 7.88 an over (best 2/11).")
    t20i = dict(row, season="career", label="T20I", balls="0", balls_bowled="0", matches="1")
    assert M.stat_words(t20i) == "T20I career: 1 match."


def test_lines_run_smat_then_leagues_latest_first_then_t20i():
    rows = [{"comp": "t20i", "label": "T20I", "season": "career", "matches": "1"},
            {"comp": "bbl", "label": "Big Bash", "season": "2025-26", "matches": "1", "last": "2026-01-20"},
            {"comp": "ilt", "label": "ILT20", "season": "2026-27", "matches": "1", "last": "2026-12-01"},
            {"comp": "sma", "label": "SMAT", "season": "2026-27", "matches": "1"}]
    assert [l.split(":")[0] for l in M.stats_lines(rows)] == [
        "SMAT 2026-27", "ILT20 2026-27", "Big Bash 2025-26", "T20I career"]


@pytest.mark.parametrize("text,style", [("RIGHT ARM Off Spin", "spin"), ("LEFT ARM Slow Orthodox", "spin"),
                                        ("LEFT ARM Wrist Spin", "spin"), ("RIGHT ARM Fast Medium", "pace"),
                                        ("RIGHT ARM Medium", "pace"), ("", None)])
def test_bowling_style_from_the_official_list(text, style):
    assert M.bowling_style_of(text) == style


# ---------------------------------------------------------------- the preset and its catalogue

@pytest.fixture(scope="module")
def preset():
    import tools.snapshot_mini as sm
    return sm.build()


def test_the_lots_are_the_official_list_in_order_at_its_reserve_prices(preset):
    rows = sorted((r for r in read_override(OVERRIDES / "auction_2027_official.csv") if M.on_list(r)),
                  key=lambda r: int(r["sr"]))
    assert len(preset.lots) == len(rows) == 280          # 282 less the two who withdrew [A381]
    assert [b for _c, b, _cap in preset.lots] == [int(r["reserve_lakh"]) for r in rows]
    assert [preset.sets[c.person_id] for c, _b, _cap in preset.lots] == [r["set"] for r in rows]
    assert [cap for *_x, cap in preset.lots] == [r["status"] == "Capped" for r in rows]


def test_a_player_with_no_ipl_record_takes_his_role_and_style_from_the_list(preset):
    rows = sorted((r for r in read_override(OVERRIDES / "auction_2027_official.csv") if M.on_list(r)),
                  key=lambda r: int(r["sr"]))
    checked = 0
    for (c, _b, _cap), r in zip(preset.lots, rows):
        if c.person_id in preset.debutants:
            assert c.role == M.SPECIALISM[r["specialism"]], r["name"]
            assert c.bowling_style == M.bowling_style_of(r["bowling"]), r["name"]
            assert c.overseas == (r["country"] != "India")
            checked += 1
    assert checked >= 190


def test_every_player_without_a_2026_season_is_described_and_nothing_rates_him(preset):
    words = ("rating", "rated", "card ", "above par")
    for c, _b, _cap in preset.lots:
        note = preset.notes[c.person_id]
        assert not any(w in note.lower() for w in words), (c.name, note)
        if preset.status[c.person_id] != "played":
            assert len(note.split("\n")) >= 2, c.name                 # a lead and figures
    assert collections.Counter(preset.status[c.person_id] for c, _b, _cap in preset.lots) == {
        "new": 134, "unsold": 83, "idle": 34, "played": 29}   # both who withdrew were unsold in 2026 [A381]


def test_the_catalogue_keeps_the_official_sets_and_their_order(preset):
    lots = au.mini_catalogue(preset.lots, 7, preset.sets)
    codes = [l.set_code for l in lots]
    first = list(dict.fromkeys(codes))
    assert first == list(dict.fromkeys(preset.sets[c.person_id] for c, _b, _cap in preset.lots))
    assert len(first) == 39 and len(lots) == 280
    assert all(codes.index(c) + codes.count(c) - 1 == len(codes) - 1 - codes[::-1].index(c) for c in first)


def test_a_player_released_into_the_auction_joins_the_first_official_set_of_his_kind(preset):
    batter = next(c for cs in preset.squads.values() for c in cs
                  if au._category(c) == "BA")
    lots = au.mini_catalogue(preset.lots + [(batter, 200, True)], 7, preset.sets)
    mine = next(l for l in lots if l.card.person_id == batter.person_id)
    assert mine.set_code == "BA1"
    keeper_uncapped = next(c for c, _b, cap in preset.lots if not cap and au._category(c) == "WK")
    odd = (keeper_uncapped.__class__(**{**keeper_uncapped.__dict__, "person_id": "zz-new"}), 30, False)
    lots = au.mini_catalogue(preset.lots + [odd], 7, preset.sets)
    assert next(l for l in lots if l.card.person_id == "zz-new").set_code == "UWK1"


def test_without_official_sets_the_catalogue_cuts_its_own(preset):
    lots = au.mini_catalogue(preset.lots, 7)
    assert {l.set_code for l in lots} != set(preset.sets.values())


# ---------------------------------------------------------------- withdrawals [A381]

def test_a_withdrawn_player_is_not_a_lot_and_his_row_stays_in_the_file(preset):
    """Fraser-McGurk (14 December) and Kusal Mendis (13 December) withdrew after the list came
    out. Their rows stay, so the list still matches the release's 282; neither is auctioned."""
    rows = read_override(OVERRIDES / "auction_2027_official.csv")
    assert len(rows) == 282
    gone = {r["name"]: r["person_id"] for r in rows if (r.get("withdrawn") or "").strip()}
    assert gone == {"Jake Fraser-McGurk": "9b6e1b3f", "Kusal Mendis": "5d1e7582"}
    lots = {c.person_id for c, _b, _cap in preset.lots}
    assert not lots & set(gone.values())
    assert len(lots) == 282 - len(gone)


def test_on_list_reads_only_the_withdrawn_column():
    assert M.on_list({"name": "A"}) and M.on_list({"withdrawn": ""}) and M.on_list({"withdrawn": "  "})
    assert not M.on_list({"withdrawn": "2026-12-14: PSL"})
