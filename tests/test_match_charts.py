"""[A386] A real match's charts: the worm, the Manhattan, the run rate and the partnerships.

The counting rules are tested on hand-built balls, where each is obvious. The real matches are
checked against the public record (Kohli and de Villiers' 229 in 2016) and against the same
match rebuilt by `game.real_match`, which counts the same balls with different code. The page's
rate arithmetic runs under node and must agree with the Python rule.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from game import match_charts as MC
from game import real_match as RM
from tools import snapshot_matches

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def ball(over, st, ns, bw, runs=0, wd=0, nb=0, by=0, lb=0, out=-1, kind=-1):
    return [over, st, ns, bw, runs, wd, nb, by, lb, 0, out, kind]


def doc_of(balls, kinds=("caught", "retired hurt", "run out")):
    people = ["a", "b", "c", "d", "e", "f"]
    m = {"id": "m", "a": 1, "b": 2, "inns": [{"fs": 1, "so": 0, "sb": 120, "p": people, "b": balls}], "target": None}
    return RM.Doc(list(kinds), {"1": ["X", 2020, "X Team"], "2": ["Y", 2020, "Y Team"]},
                  {p: p.upper() for p in people}, {"m": m})


def one(balls, **kw):
    d = doc_of(balls, **kw)
    return MC.innings(d, d.matches["m"]["inns"][0])


@pytest.fixture(scope="module")
def real():
    raw = snapshot_matches.read()
    if raw is None:
        pytest.skip("no frozen matches")
    return RM.Doc.of(raw)


# --------------------------------------------------------------------------- the rules, by hand

def test_a_partnership_counts_every_ball_the_two_were_together_extras_included():
    i = one([ball(0, 0, 1, 4, runs=4), ball(0, 0, 1, 4, wd=1), ball(0, 1, 0, 4, runs=1),
             ball(0, 0, 1, 4, lb=2), ball(0, 0, 1, 4, out=0, kind=0), ball(0, 2, 1, 4, runs=6)])
    first, second = i["partnerships"]
    assert (first["runs"], first["balls"], first["extras"]) == (8, 4, 3)
    assert (first["a"], first["a_runs"], first["a_balls"]) == ("A", 4, 3)      # the wide is not a ball faced
    assert (first["b"], first["b_runs"], first["b_balls"]) == ("B", 1, 1)
    assert first["end"] == "wicket" and first["out"] == "A"
    assert (second["wicket"], second["a"], second["b"], second["end"]) == (2, "B", "C", "unbroken")


def test_a_retirement_starts_a_new_stand_at_the_same_wicket():
    i = one([ball(0, 0, 1, 4, runs=1), ball(0, 1, 0, 4, out=1, kind=1), ball(0, 2, 0, 4, runs=2)])
    a, b = i["partnerships"]
    assert a["end"] == "retired" and b["wicket"] == a["wicket"] == 1
    assert i["wickets"] == 0 and i["wickets_fell"] == []


def test_the_batter_who_came_in_first_is_on_the_left_whoever_is_on_strike():
    i = one([ball(0, 0, 1, 4), ball(0, 0, 1, 4, out=0, kind=0), ball(0, 1, 2, 4, runs=3)])
    assert (i["partnerships"][1]["a"], i["partnerships"][1]["b"]) == ("B", "C")
    i = one([ball(0, 0, 1, 4), ball(0, 1, 0, 4, out=1, kind=0), ball(0, 2, 0, 4, runs=3)])
    assert (i["partnerships"][1]["a"], i["partnerships"][1]["a_runs"]) == ("A", 0)
    assert (i["partnerships"][1]["b"], i["partnerships"][1]["b_runs"]) == ("C", 3)


def test_an_over_carries_its_runs_wickets_and_the_running_score():
    balls = [ball(0, 0, 1, 4, runs=1)] * 6 + [ball(1, 0, 1, 5, runs=4), ball(1, 0, 1, 5, nb=1, runs=2),
                                              ball(1, 0, 1, 5, out=0, kind=0)]
    i = one(balls)
    o1, o2 = i["overs"]
    assert (o1["over"], o1["runs"], o1["total"], o1["x"], o1["bowler"]) == (1, 6, 6, 1, "E")
    assert (o2["runs"], o2["wickets"], o2["total"], o2["down"], o2["balls"]) == (7, 1, 13, 1, 2)
    assert o2["x"] == pytest.approx(1 + 2 / 6, abs=1e-4)        # the innings ended two legal balls in
    w = i["wickets_fell"][0]
    assert (w["runs"], w["balls"], w["over"], w["x"], w["bowler"]) == (13, 8, "1.2", pytest.approx(1 + 2 / 6, abs=1e-4), "F")


def test_a_run_out_names_no_bowler():
    i = one([ball(0, 0, 1, 4, out=1, kind=2)])
    assert i["wickets_fell"][0]["bowler"] is None and i["wickets_fell"][0]["who"] == "B"


def test_the_required_rate_is_what_is_left_over_the_balls_left():
    t = {"runs": 150, "balls": 120}
    assert MC.required_rate(t, 0, 0) == pytest.approx(7.5)
    assert MC.required_rate(t, 100, 90) == pytest.approx(10.0)
    assert MC.required_rate(t, 150, 100) is None and MC.required_rate(t, 120, 120) is None


# --------------------------------------------------------------------------- the real matches

def test_kohli_and_de_villiers_229_reads_as_the_public_record(real):
    c = MC.charts(real, "980987")
    stand = c["innings"][0]["partnerships"][1]
    assert (stand["a"], stand["a_runs"], stand["a_balls"]) == ("Virat Kohli", 97, 45)
    assert (stand["b"], stand["b_runs"], stand["b_balls"]) == ("AB de Villiers", 129, 52)
    assert (stand["runs"], stand["wicket"]) == (229, 2)
    assert c["target"] == {"runs": 249, "balls": 120}


def test_every_match_agrees_with_the_match_rebuilt_another_way(real):
    """Totals, wickets, legal balls; overs and stands summing to the innings; each batter's part."""
    for mid, m in real.matches.items():
        r = RM.result(real, mid)
        c = MC.charts(real, mid)
        built = [x for x in (r.home_innings, r.away_innings) if x is not None]
        assert len(c["innings"]) == len(built), mid
        for ch, inn in zip(c["innings"], built):
            assert (ch["runs"], ch["wickets"], ch["balls"]) == (inn.runs, inn.wickets, inn.balls), mid
            assert sum(o["runs"] for o in ch["overs"]) == ch["runs"] == ch["overs"][-1]["total"], mid
            assert sum(p["runs"] for p in ch["partnerships"]) == ch["runs"], mid
            assert sum(p["a_runs"] + p["b_runs"] + p["extras"] for p in ch["partnerships"]) == ch["runs"], mid
            assert len(ch["wickets_fell"]) == ch["wickets"], mid
            faced = {b.player.name: b.balls for b in inn.batting}
            mine: dict = {}
            for p in ch["partnerships"]:
                mine[p["a"]] = mine.get(p["a"], 0) + p["a_balls"]
                mine[p["b"]] = mine.get(p["b"], 0) + p["b_balls"]
            assert all(faced[n] == v for n, v in mine.items()), mid
            xs = [o["x"] for o in ch["overs"]]
            assert xs == sorted(xs) and all(0 < x <= 20 for x in xs), mid


def test_a_target_is_the_first_innings_plus_one_unless_it_was_revised(real):
    for mid, m in real.matches.items():
        c = MC.charts(real, mid)
        if c["target"] is None:
            assert len(c["innings"]) < 2, mid
            continue
        first = c["innings"][0]["runs"]
        if m["by"] != "dls" and c["target"]["balls"] == 120 and c["innings"][0]["scheduled"] == 120:
            assert c["target"]["runs"] == first + 1, mid


def test_a_revised_target_is_the_archives_own(real):
    c = MC.charts(real, "392186")
    assert c["target"] == {"runs": 69, "balls": 56}


# --------------------------------------------------------------------------- the route and the page

def test_the_match_route_carries_the_charts_in_each_sides_colour():
    from fastapi.testclient import TestClient
    from web.app import app
    from web.crests import COLOURS
    with TestClient(app) as client:
        j = client.get("/api/almanack/match/980987").json()
    inns = j["charts"]["innings"]
    assert [i["short"] for i in inns] == ["RCB 2016", "GL 2016"]
    assert [i["colour"] for i in inns] == [COLOURS["RCB"], COLOURS["GL"]]


def node(code: str, tmp: Path):
    src = ("var document = {addEventListener(){}, getElementById(){ return null; }};\nvar window = {addEventListener(){}};\n"
           + (STATIC / "charts.js").read_text() + "\n" + (STATIC / "matchcharts.js").read_text()
           + f"\nconsole.log(JSON.stringify((() => {{ {code} }})()));\n")
    f = tmp / "t.js"
    f.write_text(src)
    return json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)


@needs_node
def test_the_pages_rates_are_the_rule_and_every_chart_draws(real, tmp_path):
    from web.replay_routes import match_charts
    for mid in ("980987", "392186", "1216517"):
        c = match_charts(real, mid)
        got = node(f"const c = {json.dumps(c)}; const r = mcRates(c); "
                   "return {r, svgs: MC_KINDS.map(([k]) => mcSvg(k, c, 900, 500).length), "
                   "tables: MC_KINDS.map(([k]) => mcTable(k, c).length)};", tmp_path)
        for n, inn in enumerate(c["innings"]):
            want = [6 * o["total"] / o["legal"] for o in inn["overs"]]
            assert got["r"][n]["rate"] == pytest.approx(want), mid
        if c["target"]:
            ch = c["innings"][1]
            want = [MC.required_rate(c["target"], o["total"], o["legal"]) for o in ch["overs"]]
            assert got["r"][1]["need"] == pytest.approx(want), mid
        assert all(n > 400 for n in got["svgs"] + got["tables"]), mid


@needs_node
def test_a_required_rate_past_six_sixes_an_over_is_not_drawn(real, tmp_path):
    from web.replay_routes import match_charts
    c = match_charts(real, "980987")
    svg = node(f"return mcSvg('rate', {json.dumps(c)}, 900, 500);", tmp_path)
    assert "past 36 an over from here" in svg
    import re
    ticks = [float(t.replace(",", "")) for t in re.findall(r'text-anchor="end" fill="#8392b0" font-size="12">([\d.,]+)<', svg)]
    assert ticks and max(ticks) <= 40   # the axis stops near the cap: no point past six sixes an over


@needs_node
def test_names_in_a_chart_are_escaped(tmp_path):
    c = {"innings": [{"fs": 1, "short": "X 2020", "name": "<b>X</b>", "colour": "#338ced", "scheduled": 120,
                      "runs": 4, "wickets": 1, "balls": 1,
                      "overs": [{"over": 1, "runs": 4, "wickets": 1, "balls": 1, "bowler": "<i>", "falls": [1],
                                 "total": 4, "down": 1, "legal": 1, "x": 0.1667}],
                      "wickets_fell": [{"n": 1, "runs": 4, "balls": 1, "over": "0.1", "x": 0.1667, "who": "<s>",
                                        "how": "caught", "bowler": "<i>"}],
                      "partnerships": [{"wicket": 1, "a": "<u>", "b": "<em>", "runs": 4, "balls": 1, "a_runs": 4,
                                        "a_balls": 1, "b_runs": 0, "b_balls": 0, "extras": 0, "end": "wicket"}]}],
         "target": None}
    out = node(f"const c = {json.dumps(c)}; return MC_KINDS.map(([k]) => mcSvg(k, c, 900, 500) + mcTable(k, c)).join('');",
               tmp_path)
    for tag in ("<b>", "<i>", "<s>", "<u>", "<em>"):
        assert tag not in out
