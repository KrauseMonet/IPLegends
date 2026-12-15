"""[A322] The stats explorer: the packed ball file, the rules that add it up, and the browser's
agreement with them.

The rules are tested on a hand-built innings where each one is obvious. The packed file is tested
against the player pages (unfiltered, every player's runs, average, wickets, highest score and
hundreds must be the page's) and against the public record. The browser's `exAggregate` is run
under node on the real file and must give exactly the Python reference's answer for every kind of
question, which is what lets the page's worked examples stand for what the page will show.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import subprocess
from array import array
from pathlib import Path

import pytest

from tools import snapshot_explorer as E

ROOT = Path(__file__).resolve().parent.parent
AL = ROOT / "web" / "static" / "almanack"


@pytest.fixture(scope="module")
def real():
    return E.read()


def person(index, name):
    return next(i for i, p in enumerate(index["people"]) if p[0] == name)


# --------------------------------------------------------------------------- the rules, hand-built

def tiny(balls, styles=(0, 0, 0, 1, 2)):
    """One innings of `balls`: (over, striker, non-striker, bowler, rb, wd, nb, other, kind, who, phase).
    People 0-2 bat, 3 bowls pace, 4 bowls spin. Kinds: 1 caught, 2 run out, 3 retired hurt."""
    index = {"n": len(balls), "kinds": ["caught", "run out", "retired hurt"],
             "people": [[f"P{i}", f"p{i}", s] for i, s in enumerate(styles)],
             "teams": ["A", "B"], "grounds": [["G", "g"]], "matches": [[2020, "2020-04-01", 0, 0, "m"]],
             "innings": [[0, 1, 0, 1, 0, len(balls)]]}
    cols = {name: array("B" if t == "B" else "H", [b[i] for b in balls]) for i, (name, t) in enumerate(E.COLS)}
    return index, cols


def ball(st=0, ns=1, bw=3, rb=0, wd=0, nb=0, other=0, kind=0, who=0, phase=1, over=0):
    return (over, st, ns, bw, rb, wd, nb, other, kind, who, phase)


def test_a_wide_is_not_a_ball_faced_and_a_no_ball_is():
    i, c = tiny([ball(wd=1), ball(rb=4, nb=1), ball(rb=1)])
    r = E.aggregate(i, c, {"mode": "bat", "by": "player"})[0]
    assert (r["runs"], r["balls"], r["fours"]) == (5, 2, 1)


def test_a_bowler_is_charged_wides_and_no_balls_never_byes():
    i, c = tiny([ball(wd=2), ball(nb=1), ball(other=4), ball()])
    r = E.aggregate(i, c, {"mode": "bowl", "by": "player"})[3]
    assert (r["runs"], r["balls"], r["dots"]) == (3, 2, 2)


def test_a_run_out_is_the_batters_dismissal_but_not_the_bowlers_wicket():
    i, c = tiny([ball(kind=2, who=2), ball(st=0, ns=2, kind=1, who=1)])
    bat = E.aggregate(i, c, {"mode": "bat", "by": "player"})
    assert bat[1]["outs"] == 1 and bat[1]["balls"] == 0 and bat[1]["inns"] == 1   # out at the other end
    assert bat[0]["outs"] == 1
    assert E.aggregate(i, c, {"mode": "bowl", "by": "player"})[3]["wkts"] == 1


def test_retired_hurt_is_not_a_dismissal():
    i, c = tiny([ball(kind=3, who=1)])
    assert E.aggregate(i, c, {"mode": "bat", "by": "player"})[0]["outs"] == 0


def test_a_batting_position_is_the_order_of_first_arrival_at_either_end():
    i, c = tiny([ball(st=1, ns=0, rb=1), ball(st=0, ns=1, rb=2), ball(st=2, ns=1, rb=3)])
    by = E.aggregate(i, c, {"mode": "bat", "by": "position"})
    assert by[1]["runs"] == 1 and by[2]["runs"] == 2 and by[3]["runs"] == 3   # P1 opened on strike


def test_filters_by_phase_and_by_the_type_of_bowling():
    i, c = tiny([ball(rb=6, phase=1), ball(rb=4, phase=3, bw=4)])
    assert E.aggregate(i, c, {"mode": "bat", "by": "player", "phase": 3})[0]["runs"] == 4
    assert E.aggregate(i, c, {"mode": "bat", "by": "player", "style": 2})[0]["runs"] == 4
    assert E.aggregate(i, c, {"mode": "bowl", "by": "style"})[1]["runs"] == 6


def test_a_bowlers_team_is_the_side_bowling():
    i, c = tiny([ball(rb=1)])
    assert list(E.aggregate(i, c, {"mode": "bowl", "by": "team"})) == [1]
    assert list(E.aggregate(i, c, {"mode": "bat", "by": "team"})) == [0]
    assert E.aggregate(i, c, {"mode": "bowl", "by": "player", "team": 0}) == {}


def test_a_highest_score_not_out_is_marked_and_fifties_and_hundreds_are_per_innings():
    i, c = tiny([ball(rb=6)] * 9)
    r = E.aggregate(i, c, {"mode": "bat", "by": "player"})[0]
    assert (r["hs"], r["hs_not"], r["fifties"], r["hundreds"]) == (54, True, 1, 0)


# --------------------------------------------------------------------------- [A384] what the charts add

def test_a_second_grouping_keys_each_total_by_the_pair():
    i, c = tiny([ball(rb=4, phase=1), ball(rb=6, phase=3), ball(st=1, ns=0, rb=1, phase=3)])
    r = E.aggregate(i, c, {"mode": "bat", "by": "player", "by2": "phase"})
    # the non-striker of the first ball is at the crease in the powerplay: an innings, no runs
    assert {k: v["runs"] for k, v in r.items()} == {(0, 1): 4, (0, 3): 6, (1, 3): 1, (1, 1): 0}
    assert sum(v["runs"] for v in r.values()) == sum(v["runs"] for v in E.aggregate(i, c, {"mode": "bat"}).values())


def test_a_list_of_players_keeps_any_of_them_and_no_one_else():
    i, c = tiny([ball(rb=4), ball(st=1, ns=2, rb=2), ball(st=2, ns=1, rb=1)])
    assert set(E.aggregate(i, c, {"mode": "bat", "by": "player", "players": [0, 2]})) == {0, 2}
    assert set(E.aggregate(i, c, {"mode": "bowl", "by": "player", "players": [4]})) == set()


def test_how_out_counts_each_dismissal_by_its_kind_and_nothing_else():
    """Kinds: 1 caught, 2 run out, 3 retired hurt. A run out is the batter's dismissal and not
    the bowler's wicket; retired hurt is neither; a ball with no dismissal reaches no group."""
    i, c = tiny([ball(rb=6), ball(kind=1, who=1), ball(st=1, ns=2, kind=2, who=2), ball(st=1, ns=0, kind=3, who=1)])
    bat = E.aggregate(i, c, {"mode": "bat", "by": "howout"})
    assert {k: v["outs"] for k, v in bat.items()} == {0: 1, 1: 1}
    assert E.aggregate(i, c, {"mode": "bat", "by": "player", "by2": "howout"}).keys() == {(0, 0), (2, 1)}
    bowl = E.aggregate(i, c, {"mode": "bowl", "by": "howout"})
    assert {k: v["wkts"] for k, v in bowl.items()} == {0: 1}


def test_an_over_range_keeps_both_ends_and_a_band_keeps_its_positions():
    """[A385] Overs are counted from 1; positions in a band from the first to the last, both kept."""
    i, c = tiny([ball(rb=1, over=15), ball(rb=2, over=16), ball(rb=4, over=19), ball(st=2, ns=1, rb=6, over=19)])
    assert E.aggregate(i, c, {"mode": "bat", "by": "player", "of": 17, "ot": 20})[0]["runs"] == 6
    band = E.aggregate(i, c, {"mode": "bat", "by": "player", "pf": 2, "pt": 3})
    assert set(band) == {1, 2} and band[2]["runs"] == 6
    assert set(E.aggregate(i, c, {"mode": "bat", "by": "player", "pf": 1, "pt": 2})) == {0, 1}   # No. 3 left out


def test_against_one_player_keeps_only_the_balls_between_them():
    i, c = tiny([ball(rb=4, bw=3), ball(rb=6, bw=4), ball(st=1, ns=0, rb=1, bw=4)])
    assert E.aggregate(i, c, {"mode": "bat", "by": "player", "vs": 4})[0]["runs"] == 6
    assert set(E.aggregate(i, c, {"mode": "bowl", "by": "player", "vs": 1})) == {4}


def test_a_batters_team_runs_are_his_sides_runs_in_the_innings_he_batted():
    """Extras count to the side; a batter's share is his runs over them, on the balls the filters keep."""
    i, c = tiny([ball(rb=4), ball(other=2), ball(st=1, ns=0, rb=2), ball(wd=1)])
    r = E.aggregate(i, c, {"mode": "bat", "by": "player"})
    assert r[0]["team_runs"] == r[1]["team_runs"] == 4 + 2 + 2 + 1
    assert E.aggregate(i, c, {"mode": "bat", "by": "player", "vs": 3})[0]["team_runs"] == 9   # all bowled by P3


# --------------------------------------------------------------------------- the real file

def test_unfiltered_every_player_is_the_player_pages_player(real):
    index, cols = real
    bat = E.aggregate(index, cols, {"mode": "bat", "by": "player"})
    bowl = E.aggregate(index, cols, {"mode": "bowl", "by": "player"})
    cmp = json.loads((AL / "compare.json").read_text())["players"]
    checked = 0
    for i, (_name, slug, _s) in enumerate(index["people"]):
        if slug not in cmp:
            continue
        p, b, w = cmp[slug], bat.get(i), bowl.get(i)
        assert (b["runs"] if b else 0) == p["runs"], slug
        assert (round(b["runs"] / b["outs"], 2) if b and b["outs"] else None) == p["avg"], slug
        assert (w["wkts"] if w else 0) == p["wkts"], slug
        assert (b["hundreds"] if b else 0) == p["h100"], slug
        checked += 1
    assert checked > 800


def test_kohli_2016_and_gayles_175_are_the_public_record(real):
    index, cols = real
    k = E.aggregate(index, cols, {"mode": "bat", "by": "season", "player": person(index, "Virat Kohli")})[2016]
    assert (k["runs"], k["balls"], k["hundreds"], k["hs"]) == (973, 640, 4, 113)
    g = E.aggregate(index, cols, {"mode": "bat", "by": "player", "from": 2013, "to": 2013})[person(index, "Chris Gayle")]
    assert (g["hs"], g["hs_not"]) == (175, True)


def test_the_file_holds_every_ball_but_super_overs(real):
    index, cols = real
    assert index["n"] == sum(i[5] for i in index["innings"]) == len(cols["over"]) == 295557


# --------------------------------------------------------------------------- the browser agrees

QUERIES = [
    {"mode": "bat", "by": "player"},
    {"mode": "bowl", "by": "player"},
    {"mode": "bat", "by": "season", "phase": 3},
    {"mode": "bowl", "by": "team", "style": 2},
    {"mode": "bat", "by": "opponent", "from": 2018, "to": 2022},
    {"mode": "bowl", "by": "ground", "inn": 2},
    {"mode": "bat", "by": "position", "stage": 2},
    {"mode": "bowl", "by": "position"},
    {"mode": "bat", "by": "style", "team": 3},
    {"mode": "bowl", "by": "innings", "opp": 5},
    {"mode": "bat", "by": "stage", "pos": 3},
    {"mode": "bowl", "by": "phase", "stage": 1},
    # [A384] the chart builder's additions
    {"mode": "bat", "by": "season", "by2": "player", "players": [2, 40, 500]},
    {"mode": "bowl", "by": "team", "by2": "phase"},
    {"mode": "bat", "by": "howout", "players": [7]},
    {"mode": "bowl", "by": "season", "by2": "howout", "from": 2020},
    {"mode": "bat", "by": "position", "by2": "style", "team": 1},
    # [A385] over range, position band, one opponent
    {"mode": "bat", "by": "player", "of": 17, "ot": 20, "from": 2020},
    {"mode": "bowl", "by": "season", "pf": 4, "pt": 7},
    {"mode": "bat", "by": "player", "vs": 37},
    {"mode": "bowl", "by": "player", "vs": 2, "by2": "phase"},
]


def keyed(res: dict) -> dict:
    return {(f"{k[0]}~{k[1]}" if isinstance(k, tuple) else str(k)): v for k, v in res.items()}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_browser_adds_up_exactly_as_the_reference_does(real, tmp_path):
    index, cols = real
    js = (ROOT / "web" / "static" / "explorer.js").read_text()
    import re
    fns = "\n".join(re.search(rf"function {n}\([\s\S]*?\n}}\n", js).group(0) for n in ("exAggregate", "exFinish"))
    consts = "\n".join(l for l in js.splitlines() if l.startswith(("const EX_NOT_OUT", "const EX_NOT_BOWLERS")))
    (tmp_path / "q.json").write_text(json.dumps(QUERIES))
    script = f"""
const fs = require('fs'), zlib = require('zlib');
{consts}
{fns}
const idx = JSON.parse(fs.readFileSync({json.dumps(str(E.INDEX))}, 'utf8'));
const raw = zlib.gunzipSync(fs.readFileSync({json.dumps(str(E.DATA))}));
const buf = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
const c = {{}};
for (const [name, kind, off] of idx.cols) c[name] = kind === 'u8' ? new Uint8Array(buf, off, idx.n) : new Uint16Array(buf, off, idx.n);
const qs = JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'q.json'))}, 'utf8'));
console.log(JSON.stringify(qs.map(q => exAggregate(idx, c, q))));
"""
    got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    for q, js_res in zip(QUERIES, got):
        want = keyed(E.aggregate(index, cols, q))
        assert js_res == want, q
        assert want, q                                  # every question has an answer to compare


# --------------------------------------------------------------------------- team results [A386]

RESULT_QUERIES = [
    {"by": "team"}, {"by": "team", "by2": "venue"}, {"by": "season", "by2": "batting"},
    {"by": "toss", "from": 2015}, {"by": "outcome", "team": 8}, {"by": "opponent", "team": 0, "stage": 2},
    {"by": "team", "venue": 1, "bat": 2}, {"by": "ground", "toss": 1}, {"by": "stage", "by2": "outcome", "opp": 6},
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_browser_counts_results_exactly_as_the_reference_does(real, tmp_path):
    index, _cols = real
    import re
    js = (ROOT / "web" / "static" / "explorer.js").read_text()
    fn = re.search(r"function exResults\([\s\S]*?\n}\n", js).group(0)
    (tmp_path / "q.json").write_text(json.dumps(RESULT_QUERIES))
    script = f"""
const fs = require('fs');
{fn}
const idx = JSON.parse(fs.readFileSync({json.dumps(str(E.INDEX))}, 'utf8'));
const qs = JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'q.json'))}, 'utf8'));
console.log(JSON.stringify(qs.map(q => exResults(idx, q))));
"""
    got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    for q, js_res in zip(RESULT_QUERIES, got):
        want = keyed(E.results(index, q))
        assert js_res == want and want, q


def _team(index, name):
    return index["teams"].index(name)


def test_results_read_as_the_public_record(real):
    """Finals: Mumbai won five of six, Chennai five of ten. Mumbai's 2008 was seven and seven."""
    index, _cols = real
    mi, csk = _team(index, "Mumbai Indians"), _team(index, "Chennai Super Kings")
    finals = E.results(index, {"by": "team", "stage": 2})
    assert (finals[mi]["played"], finals[mi]["won"]) == (6, 5)
    assert (finals[csk]["played"], finals[csk]["won"]) == (10, 5)
    mi08 = E.results(index, {"by": "season", "team": mi, "from": 2008, "to": 2008, "stage": 0})[2008]
    assert (mi08["won"], mi08["lost"]) == (7, 7)


def test_every_match_counts_once_for_each_side(real):
    index, _cols = real
    all_ = E.results(index, {"by": "outcome"})
    n = len(index["matches"])
    nr = sum(1 for m in index["matches"] if m[8] == 2)
    assert all_[1]["played"] == all_[2]["played"] == n - nr and all_[3]["played"] == 2 * nr
    ties = sum(1 for m in index["matches"] if m[8] == 1)
    assert all_[1]["tied"] == all_[2]["tied"] == ties == 16
    by_team = E.results(index, {"by": "team"})
    assert sum(r["played"] for r in by_team.values()) == 2 * n
    assert sum(r["won"] for r in by_team.values()) == sum(r["lost"] for r in by_team.values()) == n - nr


def test_a_home_ground_is_in_the_franchises_own_city_and_never_abroad_or_in_an_away_season(real):
    from collections import Counter, defaultdict
    from etl.franchise_map import canonical
    from game import press as P
    from tools.almanack_records import read_venues
    index, _cols = real
    city = {}
    for r in read_venues().values():
        city[r["ground"]] = r["ground_city"]
    alias = {"Mohali": {"Chandigarh", "Mohali", "New Chandigarh"}, "Bengaluru": {"Bangalore", "Bengaluru"}}
    homes = defaultdict(Counter)
    for m in index["matches"]:
        year, _d, g, _st, _id, ta, tb, _w, _r, _f, _t, home = m
        if home < 0:
            continue
        assert home in (ta, tb)
        assert year not in E.AWAY_SEASONS
        ground = index["grounds"][g][0]
        assert city.get(ground) not in E.ABROAD, ground
        homes[index["teams"][home]][ground] += 1
    for team, c in homes.items():
        top = c.most_common(1)[0][0]
        want = P.HOME_CITY[canonical(team)]
        assert city[top] in alias.get(want, {want}), (team, top)


def test_a_second_home_and_a_moved_season_count_as_home(real):
    index, _cols = real
    g = {x[0]: i for i, x in enumerate(index["grounds"])}
    rr, pbks = _team(index, "Rajasthan Royals"), _team(index, "Punjab Kings")
    rr10 = [m for m in index["matches"] if m[0] == 2010 and m[2] == g["Narendra Modi Stadium"] and rr in (m[5], m[6])]
    assert rr10 and all(m[11] == rr for m in rr10)
    dharamsala = [m for m in index["matches"] if m[2] == g["HPCA Stadium"] and pbks in (m[5], m[6]) and not m[3]]
    assert dharamsala and all(m[11] == pbks for m in dharamsala if m[0] not in E.AWAY_SEASONS)


def _home_case(rows):
    """home_grounds on hand-built matches: (year, stage, venue, city, team a, team b)."""
    from types import SimpleNamespace as NS
    fs = {}
    matches = {}
    for i, (year, stage, venue, city, a, b) in enumerate(rows):
        for t in (a, b):
            fs.setdefault((t, year), len(fs) + 1)
        matches[str(i)] = NS(year=year, stage=stage, venue=venue, city=city, a=fs[(a, year)], b=fs[(b, year)])
    arch = NS(matches=matches, fs={v: (t, y, t) for (t, y), v in fs.items()})
    venues = {(v, c): {"ground": v, "ground_city": c} for _y, _s, v, c, _a, _b in rows}
    return E.home_grounds(arch, venues)


def test_a_home_ground_needs_more_league_matches_there_than_anyone_else():
    two = [(2015, None, "G", "Pune", "X", "Y"), (2015, None, "G", "Pune", "X", "Z")]
    assert _home_case(two) == {(2015, "X"): {"G"}}
    assert _home_case(two[:1]) == {}                                     # one match is not a home
    level = two + [(2015, None, "G", "Pune", "Y", "Z")]                  # X 2, Y 2: nobody's
    assert _home_case(level) == {}
    assert _home_case(two + [(2015, "Final", "G", "Pune", "Z", "Y")] * 3) == {(2015, "X"): {"G"}}  # playoffs don't count


def test_no_home_abroad_or_in_a_season_played_away():
    abroad = [(2014, None, "D", "Dubai", "X", "Y"), (2014, None, "D", "Dubai", "X", "Z")]
    assert _home_case(abroad) == {}
    away = [(2021, None, "G", "Chennai", "X", "Y"), (2021, None, "G", "Chennai", "X", "Z")]
    assert _home_case(away) == {}


# --------------------------------------------------------------------------- the page

def test_the_page_loads_both_files_by_their_own_hash():
    page = (AL / "explorer.html").read_text()
    ih = hashlib.sha256(E.INDEX.read_text().encode()).hexdigest()[:10]
    dh = hashlib.sha256(E.DATA.read_bytes()).hexdigest()[:10]
    assert f'data-index="/static/almanack/explorer.json?v={ih}"' in page
    assert f'data-data="/static/almanack/explorer.bin.gz?v={dh}"' in page


def test_each_worked_example_is_on_the_page_with_a_button_that_asks_the_same_question():
    from tools import almanack_explorer as X
    page = (AL / "explorer.html").read_text()
    for title, _s, q, _n in X.EXAMPLES:
        assert f"<h3>{title}</h3>" in page
        assert json.dumps(q, separators=(",", ":")).replace('"', "&quot;") in page


def test_the_explorer_is_routed_linked_and_in_the_sitemap():
    from fastapi.testclient import TestClient
    from web.app import app
    assert TestClient(app).get("/almanack/explorer").status_code == 200
    assert "<loc>https://fineleg.app/almanack/explorer</loc>" in (ROOT / "web" / "static" / "sitemap.xml").read_text()
    assert 'href="/almanack/explorer"' in (ROOT / "web" / "static" / "almanack.html").read_text()


def test_the_data_file_is_small_enough_to_load_on_a_phone():
    assert E.DATA.stat().st_size < 1_000_000 and E.INDEX.stat().st_size < 300_000
    assert gzip.decompress(E.DATA.read_bytes())                 # and it is a gzip the browser can open
