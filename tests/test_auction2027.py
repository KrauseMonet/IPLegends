"""The official IPL 2027 auction list (A355): the transcription against the BCCI's own totals,
and the two-key rule that links each player to the archive."""
from __future__ import annotations

import collections

import pytest

from etl import auction2027 as A
from etl.derive_people import OVERRIDES, read_override


@pytest.fixture(scope="module")
def rows():
    rs = read_override(A.OFFICIAL_CSV)
    if not rs:
        pytest.skip("the official list is not transcribed")
    return rs


def test_the_transcription_reproduces_the_releases_own_totals(rows):
    assert A.check(rows) == []
    # The totals are stated here as the release prints them, not read from the module.
    assert len(rows) == 282
    assert sum(r["country"] == "India" for r in rows) == 208
    assert collections.Counter(int(r["reserve_lakh"]) for r in rows) == {
        200: 25, 150: 7, 125: 2, 100: 16, 75: 26, 50: 6, 40: 4, 30: 196}


@pytest.mark.parametrize("field, value", [("reserve_lakh", "150"), ("country", "India"),
                                          ("status", "Uncapped"), ("set_no", "39")])
def test_a_single_wrong_cell_is_caught(rows, field, value):
    broken = [dict(r) for r in rows]
    first = broken[0]
    assert first[field] != value
    first[field] = value
    assert A.check(broken)


def test_a_player_with_ipl_caps_and_no_link_is_caught(rows):
    broken = [dict(r) for r in rows]
    r = next(r for r in broken if r["ipl_caps"] not in ("", "0"))
    r["person_id"] = ""
    assert any(r["name"] in b for b in A.check(broken))


def test_every_linked_players_date_of_birth_agrees_where_we_hold_one(rows):
    births = {r["person_id"]: r["birth_date"] for r in read_override(OVERRIDES / "birth_dates.csv")
              if r["birth_date"]}
    linked = [r for r in rows if A.decided(r)]
    assert len(linked) >= 89
    for r in linked:
        if A.decided(r) in births:
            assert births[A.decided(r)] == r["birth_date"], r["name"]


def test_a_2026_team_on_the_list_is_the_team_that_released_him(rows):
    # An external check: the PDF's '2026 Team' against our released list, which was built
    # from Wikipedia's 2026 rosters (A346) and shares no code with this import.
    released = {r["person_id"]: r["short"] for r in read_override(OVERRIDES / "released_2027.csv")}
    checked = 0
    for r in rows:
        pid = A.decided(r)
        if r["team_2026"] and pid and pid in released:
            assert released[pid] == r["team_2026"], r["name"]
            checked += 1
    assert checked >= 40


def test_nobody_on_the_list_is_in_a_retained_squad(rows):
    kept = {r["person_id"] for r in read_override(OVERRIDES / "retained_2027.csv")}
    assert not kept & {A.decided(r) for r in rows if A.decided(r)}


def _row(name, dob, caps=""):
    return {"name": name, "birth_date": dob, "ipl_caps": caps}


PEOPLE = [("p1", "Asha Rao", "A Rao"), ("p2", "Ben Iyer", "B Iyer"), ("p3", "Dev Kumar", "D Kumar")]
BIRTHS = {"p1": "2000-01-01", "p3": "1990-05-05"}


def test_link_by_name_and_date_of_birth():
    rs = [_row("Asha Rao", "2000-01-01")]
    A.link(rs, PEOPLE, BIRTHS)
    assert (rs[0]["person_id"], rs[0]["how"]) == ("p1", "name+dob")


def test_with_no_date_on_file_ipl_appearances_are_the_second_key():
    played, never = _row("Ben Iyer", "1999-09-09", "12"), _row("Ben Iyer", "1999-09-09", "")
    A.link([played, never], PEOPLE, BIRTHS)
    assert played["person_id"] == "p2"
    assert never["person_id"] == ""                 # a name alone never links


def test_a_namesake_born_on_another_date_is_not_linked():
    rs = [_row("Dev Kumar", "2004-02-02"), _row("Dev Kumar", "2004-02-02", "7")]
    A.link(rs, PEOPLE, BIRTHS)
    assert rs[0]["person_id"] == "" and "namesake" in rs[0]["how"]
    assert rs[1]["person_id"] == "" and rs[1]["how"].startswith("unlinked")


def test_ipl_caps_with_no_archive_match_is_reported_not_guessed():
    rs = [_row("Nobody Known", "2001-01-01", "3")]
    A.link(rs, PEOPLE, BIRTHS)
    assert rs[0]["person_id"] == "" and rs[0]["how"].startswith("unlinked")


def test_names_match_without_accents_dots_or_case():
    rs = [_row("asha RAO", "2000-01-01"), _row("A. Rao", "2000-01-01"), _row("Ásha Rao", "2000-01-01")]
    A.link(rs, PEOPLE, BIRTHS)
    assert [r["person_id"] for r in rs] == ["p1", "p1", "p1"]


def test_a_hand_decision_overrides_the_rule():
    assert A.decided({"person_id": "p1", "person_id_checked": ""}) == "p1"
    assert A.decided({"person_id": "p1", "person_id_checked": "p9"}) == "p9"
    assert A.decided({"person_id": "p1", "person_id_checked": "none"}) == ""
