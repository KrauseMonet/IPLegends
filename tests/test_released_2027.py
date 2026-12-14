"""[A346] Phase 1 of pre-auction moves in Pro mini rooms: who each franchise released after
2026, with his 2026 salary, and every retained player's salary.

The parsing rules are tested on hand-built wikitext, where each rule has somewhere to go
wrong; the real data is tested for the facts a reader can check against the record.
"""
from __future__ import annotations

import pytest

from etl import mini2027 as m
from game.mini2027 import resignable, stretch
from tools.snapshot_mini import build, load_preset


WITHDRAWN = """
== Withdrawn players ==
{| class="wikitable"
|+ Withdrawn players from the 2026 Indian Premier League
! scope="col" | Player
|-
! scope="row" | {{sortname|Mustafizur|Rahman}}
| [[Kolkata Knight Riders]] || {{INRConvert|9.2|c|lk=on}} || BCCI request || 3 January 2026 || {{sortname|Blessing|Muzarabani}} || {{INRConvert|75|l|lk=on}} || 13 March 2026 || <ref>x</ref>
|-
! scope="row" | {{sortname|Nathan|Ellis}}
| [[Chennai Super Kings]] || {{INRConvert|2|c|lk=on}} || Hamstring injury || 19 March 2026 || {{sortname|Spencer|Johnson|dab=cricketer}} || {{INR convert|1.5|c|lk=on}} || 24 March 2026 || <ref>y</ref>
|-
! scope="row" | {{sortname|Yash|Dayal}}
| [[Royal Challengers Bengaluru]] || {{INRConvert|5|c|lk=on}} || Personal reasons || 24 March 2026 || colspan="3" {{N/A}} || <ref>z</ref>
|}
== References ==
"""

SOLD = """
== Auction ==
{| class="wikitable"
|+ Set 8: uncapped wicket-keepers (UWK1)
! scope="col" | No.
! scope="col" | Name
! scope="col" | Country
|-
| 3
! scope="row" | {{sortname|Daksh|Kamra}}
| {{cr|IND}} || 0 || 30 || [[Kolkata Knight Riders]] || 30 || {{N/A}}
|}
{| class="wikitable"
|+ Accelerated round
! scope="col" | No.
! scope="col" | Name
! scope="col" | Country
! scope="col" | Role
! scope="col" | No. of IPL matches
! scope="col" | Category
|-
| 82
! scope="row" | {{sortname|Zak|Foulkes}}
| {{cr|NZ}} || All-rounder || {{N/A}} || Capped || 75 || [[Chennai Super Kings]] || 75 || {{N/A}}
|}
== Support staff changes ==
"""


def test_lakh_reads_both_spellings_of_the_template():
    assert m.lakh("{{INRConvert|14.2|c|lk=on}}") == 1420
    assert m.lakh("{{INR convert|1.5|c|lk=on}}") == 150
    assert m.lakh("{{INRConvert|75|l|lk=on}}") == 75


def test_withdrawn_rows_carry_the_replacement_and_his_price():
    rows = {r["name"]: r for r in m.parse_withdrawn(WITHDRAWN)}
    assert rows["Mustafizur Rahman"]["reason"] == "BCCI request"
    assert rows["Mustafizur Rahman"]["replacement_name"] == "Blessing Muzarabani"
    assert rows["Mustafizur Rahman"]["replacement_salary_lakh"] == 75
    assert rows["Nathan Ellis"]["short"] == "CSK" and rows["Nathan Ellis"]["salary_lakh"] == 200
    assert rows["Nathan Ellis"]["replacement_salary_lakh"] == 150
    assert rows["Yash Dayal"]["replacement_name"] == ""          # no replacement signed


def test_sold_roles_come_from_the_set_or_from_the_role_column():
    rows = {r["name"]: r for r in m.parse_sold_roles(SOLD)}
    assert rows["Daksh Kamra"] == dict(wikipedia="Daksh Kamra", name="Daksh Kamra",
                                       role="Wicketkeeper", country="IND", capped="no")
    # the accelerated round's caption names no role: the Role column does, and its
    # Category column says capped [A348]
    assert rows["Zak Foulkes"]["role"] == "All-Rounder" and rows["Zak Foulkes"]["country"] == "NZ"
    assert rows["Zak Foulkes"]["capped"] == "yes"


def test_a_roster_keeps_the_injured_and_their_replacements_but_not_a_released_withdrawal():
    retained = [dict(team="Chennai Super Kings", short="CSK", wikipedia="Nathan Ellis",
                     name="Nathan Ellis", salary_lakh=200),
                dict(team="Kolkata Knight Riders", short="KKR", wikipedia="Ajinkya Rahane",
                     name="Ajinkya Rahane", salary_lakh=150)]
    sold = [dict(year="2026", team="Kolkata Knight Riders", title="Mustafizur Rahman",
                 name="Mustafizur Rahman", price="920", price_checked="", person_id="",
                 person_id_checked=""),
            dict(year="2026", team="Kolkata Knight Riders", title="Cameron Green",
                 name="Cameron Green", price="2520", price_checked="2525", person_id="g",
                 person_id_checked="")]
    roster = m.roster_2026(retained, sold, m.parse_withdrawn(WITHDRAWN))
    names = {(r["short"], r["name"]): r for r in roster}
    assert ("CSK", "Nathan Ellis") in names                # withdrawn injured: still contracted
    assert ("CSK", "Spencer Johnson") in names             # his replacement joined
    assert names[("CSK", "Spencer Johnson")]["joined"] == "replacement"
    assert ("KKR", "Mustafizur Rahman") not in names       # released at the BCCI's request
    assert ("KKR", "Blessing Muzarabani") in names
    assert names[("KKR", "Cameron Green")]["salary_lakh"] == 2525   # a hand price wins


def test_released_is_the_roster_less_anyone_kept_anywhere_or_retired():
    roster = [dict(short="KKR", name="Kept Here", wikipedia="Kept Here", person_id="k1"),
              dict(short="KKR", name="Traded Away", wikipedia="Traded Away", person_id="t1"),
              dict(short="KKR", name="Retired Man", wikipedia="Retired Man", person_id="r1"),
              dict(short="KKR", name="Let Go", wikipedia="Let Go", person_id="l1"),
              dict(short="KKR", name="Spelled Apart", wikipedia="Spelled Apart", person_id="")]
    kept = [dict(short="KKR", name="Kept Here", wikipedia="", person_id="k1"),
            dict(short="DC", name="Somebody Else", wikipedia="", person_id="t1"),   # by id
            dict(short="MI", name="Apart Spelled", wikipedia="", person_id="")]     # by name order
    retired = [dict(wikipedia="Retired Man", name="Retired Man")]
    out = [r["name"] for r in m.released_from(roster, kept, retired)]
    assert out == ["Let Go"]


def test_a_list_page_title_never_makes_two_players_one():
    page = "List of Gloucestershire County Cricket Club players"
    assert not m.same_name(dict(wikipedia=page, name="Aman Rao"),
                           dict(wikipedia=page, name="Somebody Else"))
    assert m.same_name(dict(wikipedia="Abishek Porel", name="Abhishek Porel"),
                       dict(wikipedia="Abishek Porel", name="Abishek Porel"))


def _rel(**kw):
    base = dict(team="Delhi Capitals", short="DC", name="Somebody", person_id="p1",
                salary_lakh="400", role="Batter", overseas="no", include="", salary_checked="",
                role_checked="", overseas_checked="", person_id_checked="")
    return dict(base, **kw)


def test_resignable_honours_every_hand_decision_and_refuses_a_missing_salary():
    rows = [_rel(name="Plain"),
            _rel(name="Marked off", person_id="p2", include="n"),
            _rel(name="Opted out", person_id="p3"),
            _rel(name="Kept after all", person_id="p4"),
            _rel(name="No salary", person_id="p5", salary_lakh=""),
            _rel(name="Hand fixed", person_id="p6", salary_lakh="", salary_checked="250",
                 role_checked="Bowler", overseas_checked="yes")]
    list_rows = [dict(person_id="p3", person_id_checked="", include="n"),
                 dict(person_id="p1", person_id_checked="", include="")]
    out = {r["name"]: r for r in resignable(rows, list_rows, retained={"p4"})}
    assert set(out) == {"Plain", "Hand fixed"}
    assert out["Hand fixed"]["salary"] == "250"
    assert out["Hand fixed"]["role"] == "Bowler" and out["Hand fixed"]["overseas"] == "yes"


def test_an_extra_player_goes_through_the_line_fitted_without_him():
    raw = {"a": 70.0, "b": 80.0, "c": 90.0}
    alone = stretch(raw, 80.0, 6.0)
    with_extra = stretch(raw, 80.0, 6.0, {"x": 95.0})
    assert {k: with_extra[k] for k in raw} == alone
    # the line through a, b, c: mean 80, spread 8.165, so 95 maps to 80 + 15 * 6 / 8.165 = 91
    assert with_extra["x"] == 91


# ---------------------------------------------------------------- the real data

@pytest.fixture(scope="module")
def preset():
    p = load_preset()
    if p is None:
        pytest.skip("the 2027 mini preset is not built")
    return p


def test_adding_released_players_moves_nothing_already_in_the_preset():
    import tools.snapshot_mini as sm
    without = sm.build(with_released=False)
    full = sm.build()
    assert full.squads == without.squads and full.lots == without.lots
    assert full.sets == without.sets
    assert (full.purse, full.squad_size, full.overseas_cap) == (without.purse, without.squad_size,
                                                                without.overseas_cap)
    for p in without.status:
        assert full.status[p] == without.status[p] and full.notes[p] == without.notes[p]
    assert not without.released and full.released


def test_every_retained_player_has_a_salary_and_the_purses_add_up(preset):
    retained = [c for cs in preset.squads.values() for c in cs]
    assert all(c.person_id in preset.salary for c in retained)
    full = {t: preset.purse[t] + sum(preset.salary[c.person_id] for c in preset.squads[t])
            for t in preset.purse}
    # The purses are the BCCI's own (media advisory, 25 November 2026), stated here by hand
    # rather than read from the file the preset is built from. Punjab's adds Marco Jansen's
    # Rs 7 cr, returned when he retired (A347). [A352] The Shedge-Brar trade of 9 December
    # moves GT by Brar's Rs 1.3 cr less Shedge's Rs 1 cr, and PBKS by Shedge's Rs 30 lakh less
    # Brar's Rs 1.3 cr. [A368] Lucknow's adds Mitchell Marsh's Rs 3.40 cr after he withdrew. [A381]
    assert preset.purse == {"CSK": 2805, "DC": 3950, "GT": 875 + 130 - 100, "KKR": 4165,
                            "LSG": 4745 + 340, "MI": 3025, "PBKS": 1860 + 700 + 30 - 130,
                            "RCB": 1415, "RR": 2705,
                            "SRH": 4015}
    # An external check on Wikipedia's salaries: with those purses they come to the IPL's
    # Rs 130 cr exactly for five teams. KKR, DC, CSK, LSG and MI are off by 25 lakh to
    # Rs 6 cr (MI by Rs 2.35 cr: the BCCI says it spent Rs 99.75 cr), never more.
    assert sum(v == 13000 for v in full.values()) >= 5
    assert all(12400 <= v <= 13025 for v in full.values())


def test_the_real_released_lists(preset):
    rel = {t: {c.name: (c, pay) for c, pay in cs} for t, cs in preset.released.items()}
    everyone = [c.person_id for cs in preset.released.values() for c, _ in cs]
    assert len(everyone) == len(set(everyone))                       # nobody released twice
    kept = {c.person_id for cs in preset.squads.values() for c in cs}
    assert not kept & set(everyone)                                  # nobody both kept and released
    assert rel["DC"]["Abishek Porel"][1] == 400          # found through a redirect
    assert rel["KKR"]["Matheesha Pathirana"][1] == 1800
    # [A357] Wikipedia's 'Sahil Parekh', linked by hand: the real player, not a second card
    assert rel["DC"]["Sahil Parakh"][0].person_id == "926c7443" and rel["DC"]["Sahil Parakh"][1] == 30
    assert "Sahil Parekh" not in rel["DC"]
    names = {n for t in rel.values() for n in t}
    assert "Aman Rao" not in names                  # he is Aman Rao Perla, kept by RR
    assert not {"Mitchell Starc", "Travis Head"} & names   # opted out of 2027 (A325)
    assert not {"Ajinkya Rahane", "MS Dhoni"} & names    # retired, so not re-signable
    assert all(pay > 0 for cs in preset.released.values() for _, pay in cs)
    assert all(c.person_id in preset.status for cs in preset.released.values() for c, _ in cs)


def test_a_retired_player_leaves_both_retained_sources_so_the_team_keeps_its_source():
    """[A347] Jansen retired after the retention lists. Dropped from one source only, the
    other would list more PBKS players and win, bringing him back."""
    def row(name, source):
        return dict(team="Punjab Kings", short="PBKS", wikipedia=name if source == "wiki" else "",
                    name=name, country="", overseas="no", salary_lakh=100 if source == "wiki" else None,
                    person_id="", how="")
    names = ["Shreyas Iyer", "Marco Jansen", "Yuzvendra Chahal"]
    retired = [dict(wikipedia="Marco Jansen", name="Marco Jansen")]
    wiki = m.not_retired([row(n, "wiki") for n in names], retired)
    listed = m.not_retired([row(n, "list") for n in names], retired)
    rows, _ = m.choose_rows(wiki, listed)
    assert [r["name"] for r in rows] == ["Shreyas Iyer", "Yuzvendra Chahal"]
    assert {r["source"] for r in rows} == {"wikipedia"}      # salaries kept


def test_the_retired_jansen_is_out_and_pbks_have_his_place_and_purse(preset):
    assert "Marco Jansen" not in {c.name for c in preset.squads["PBKS"]}
    assert len(preset.squads["PBKS"]) == 18 and preset.squad_size["PBKS"] == 25
    assert preset.purse["PBKS"] == 2460            # after the Shedge-Brar trade [A368]
    full = preset.purse["PBKS"] + sum(preset.salary[c.person_id] for c in preset.squads["PBKS"])
    assert full == 13000            # the Rs 130 cr every complete team comes to


RETAINED_PAGE = """
==Pre-auction==
{| class="wikitable plainrowheaders"
|+ Retired players
! scope="col" | Date
|-
| 30 November 2026
! scope="row" | {{sortname|Marco|Jansen}}
| [[Punjab Kings]] || 26 || <ref>x</ref>
|}
==Player retention==
{| class="wikitable plainrowheaders"
|+ style="background:#fff" | [[Punjab Kings|<span>Punjab Kings</span>]]
|-
! scope="col" | No.
|-
| 1
! scope="row" | {{sortname|Shreyas|Iyer}}
| {{cr|IND}} || {{INRConvert|26.75|c|lk=on}}
|-
| 2
! scope="row" | {{sortname|Marco|Jansen}}
| {{cr|SA}} || {{INRConvert|7|c|lk=on}}
|}
==Auction==
"""


def test_the_retained_import_drops_a_retired_player_from_both_sources(tmp_path, monkeypatch):
    out = tmp_path / "retained.csv"
    lst = tmp_path / "list.txt"
    lst.write_text("PBKS|Shreyas Iyer||\nPBKS|Marco Jansen|O|\nPBKS|Somebody Else||\n")
    monkeypatch.setattr(m, "fetch", lambda params: {"parse": {"wikitext": RETAINED_PAGE}})
    monkeypatch.setattr(m, "RETAINED_CSV", out)
    monkeypatch.setattr(m, "RETAINED_LIST", lst)
    monkeypatch.setattr(m, "ipl_overseas", lambda: {})
    monkeypatch.setattr(m, "print_summary", lambda rows: None)
    monkeypatch.setattr(m, "report_merge", lambda *a: None)
    m.do_retained()
    from etl.derive_people import read_override
    names = [r["name"] for r in read_override(out)]
    assert "Marco Jansen" not in names
    assert names == ["Shreyas Iyer", "Somebody Else"]       # the transcription, less Jansen


def test_capped_reads_the_archives_but_an_afghans_absence_proves_nothing():
    """[A348] Cricsheet withholds Afghanistan's matches (A30), so the archive rule alone
    would make Rashid Khan uncapped."""
    archived = {"in-archives": "England"}
    sets = [dict(wikipedia="Noor Ahmad", name="Noor Ahmad", capped="yes"),
            dict(wikipedia="New Kid", name="New Kid", capped="no")]
    assert m.capped_of(dict(person_id="in-archives", country="ENG"), archived, sets) == "yes"
    assert m.capped_of(dict(person_id="ind-domestic", country="IND", name="X"), archived, sets) == "no"
    assert m.capped_of(dict(person_id="noor", country="AFG", name="Noor Ahmad",
                            wikipedia="Noor Ahmad"), archived, sets) == "yes"
    # [A349] the user's rule: every Afghan player is capped, with or without a person id
    assert m.capped_of(dict(person_id="rashid", country="AFG", name="Rashid Khan",
                            wikipedia="Rashid Khan"), archived, sets) == "yes"
    assert m.capped_of(dict(person_id="", country="AFG", name="Unlinked Afghan"), archived, []) == "yes"
    # an unlinked player of any other nation with no auction set stays unknown, for a hand
    assert m.capped_of(dict(person_id="", country="IND", name="Nobody Known"), archived, []) == ""
    assert m.capped_of(dict(person_id="", country="IND", name="New Kid",
                            wikipedia="New Kid"), archived, sets) == "no"


def test_the_real_capped_flags(preset):
    by = {c.name: c.person_id for cs in preset.squads.values() for c in cs}
    for name in ("Rashid Khan", "Noor Ahmad", "Brydon Carse", "Jasprit Bumrah"):
        assert by[name] in preset.capped, name
    for name in ("Kartik Sharma", "Shreyas Gopal", "Aman Rao Perla", "Harnoor Pannu"):
        assert by[name] not in preset.capped, name
    # every Afghan on the list is capped too [A349], Ghazanfar among them
    from etl.derive_people import OVERRIDES, read_override
    afghan = {r["person_id"] for r in read_override(OVERRIDES / "nationality.csv")
              if r.get("nationality") == "Afghanistan"}
    on_list = {c.name: capped for c, _, capped in preset.lots if c.person_id in afghan}
    assert "Allah Ghazanfar" in on_list and len(on_list) >= 3
    assert all(on_list.values()), on_list


def test_mitchell_marsh_has_left_lucknow_and_cannot_be_re_signed(preset):
    """[A381] Marsh withdrew from IPL 2027 on 13 December: out of Lucknow's squad, his place
    and overseas place back, and not on the released list a Pro room may re-sign from."""
    marsh = "3d8feaf8"
    assert all(c.person_id != marsh for cs in preset.squads.values() for c in cs)
    assert all(c.person_id != marsh for cs in preset.released.values() for c, _s in cs)
    lsg = preset.squads["LSG"]
    assert preset.squad_size["LSG"] - len(lsg) == 8                       # the BCCI's 7, plus his
    assert preset.overseas_cap["LSG"] - sum(c.overseas is True for c in lsg) == 4


def test_a_withdrawal_is_kept_out_by_the_import_like_a_retirement():
    """A re-run of `--retained` must not bring Marsh back while Wikipedia still lists him."""
    rows = [dict(wikipedia="Mitchell Marsh", name="Mitchell Marsh", short="LSG"),
            dict(wikipedia="Aiden Markram", name="Aiden Markram", short="LSG")]
    kept = m.not_retired(rows, list(m.WITHDRAWN_2027))
    assert [r["name"] for r in kept] == ["Aiden Markram"]
