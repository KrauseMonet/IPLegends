"""[A387] Win probability: the models, their calibration on matches they were not fitted on,
and the line every real match gets.

Calibration is judged on the half of the matches the models were not fitted on (`holdout` in the
parameters file, which `tools.winprob_fit --check` keeps current and the first test here
regenerates). The rest are rules a win probability must keep whatever its coefficients, and the
public record: Rinku Singh's five sixes in 2023.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from game import real_match as RM
from game import winprob as WP
from tools import snapshot_matches

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@pytest.fixture(scope="module")
def real():
    raw = snapshot_matches.read()
    if raw is None:
        pytest.skip("no frozen matches")
    return RM.Doc.of(raw)


@pytest.fixture(scope="module")
def p():
    return WP.params()


def test_the_committed_parameters_are_what_the_fit_gives():
    from tools import winprob_fit as F
    assert F.PATH.read_text() == F.encode(F.build())


def _base_loss(bands):
    n = sum(b[0] for b in bands)
    y = sum(b[0] * b[2] for b in bands) / n
    return -(y * math.log(y) + (1 - y) * math.log(1 - y))


def test_on_matches_it_never_saw_the_chase_model_is_calibrated(p):
    h = p["holdout"]["chase"]
    assert h["log_loss"] < _base_loss(h["bands"]) - 0.2
    for n, pred, obs in h["bands"]:
        assert abs(pred - obs) <= 0.05, (n, pred, obs)


def test_on_matches_it_never_saw_the_first_innings_model_is_calibrated_where_it_has_matches(p):
    """The extremes of a first innings rest on a handful of matches and are reported, not held."""
    h = p["holdout"]["first"]
    assert h["log_loss"] < _base_loss(h["bands"])
    for n, pred, obs in h["bands"]:
        if n >= 5000:
            assert abs(pred - obs) <= 0.05, (n, pred, obs)


def test_a_chase_is_likelier_with_more_balls_fewer_runs_and_fewer_wickets_down(p):
    c = lambda bl, w, need: WP.chase(p, 2020, bl, w, need)  # noqa: E731
    assert c(60, 3, 90) > c(48, 3, 90) and c(60, 3, 80) > c(60, 3, 90) and c(60, 2, 90) > c(60, 5, 90)
    f = lambda t, w, r: WP.first_innings(p, 2020, 120, t, w, r)  # noqa: E731
    assert f(60, 2, 90) > f(60, 2, 80) and f(60, 2, 90) > f(60, 5, 90)


def test_a_shortened_first_innings_is_judged_against_a_shortened_par(p):
    """110 for 4 off a rain-cut ten overs is a big score; off twenty it would be a poor one."""
    assert WP.first_innings(p, 2020, 60, 60, 4, 110) > 0.6 > 0.4 > WP.first_innings(p, 2020, 120, 120, 4, 110)


def test_a_chase_that_is_won_lost_or_tied_is_certain(p):
    assert WP.chase(p, 2020, 10, 3, 0) == 1.0 and WP.chase(p, 2020, 10, 3, -4) == 1.0
    assert WP.chase(p, 2020, 0, 3, 5) == 0.0 and WP.chase(p, 2020, 7, 10, 5) == 0.0
    assert WP.chase(p, 2020, 0, 4, 1) == 0.5


def test_the_same_score_is_worth_less_in_a_season_that_scored_more(p):
    """180 in 2009 against 180 in 2025: the season's scoring level is part of the projection."""
    assert p["par"]["2025"] > p["par"]["2009"] + 20
    assert WP.first_innings(p, 2009, 120, 120, 6, 180) > WP.first_innings(p, 2025, 120, 120, 6, 180) + 0.1
    # mid-chase the projection itself is scaled: 90 off the last 60 is easier when sides score more
    assert WP.chase(p, 2025, 60, 3, 90) > WP.chase(p, 2009, 60, 3, 90) + 0.05


def test_every_match_line_ends_at_its_result_and_steps_little_at_the_break(real):
    gaps, none = [], []
    for mid, m in real.matches.items():
        s = WP.series(real, mid)
        if s is None:
            none.append(mid)
            continue
        pts = s["points"]
        assert all(0 <= q["p"] <= 1 for q in pts) and [q["x"] for q in pts] == sorted(q["x"] for q in pts), mid
        first_won = m["winner"] == s["first_fs"]
        if m["result"] in ("runs", "wickets") and len([i for i in m["inns"] if not i["so"]]) == 2:
            assert pts[-1]["p"] == (1.0 if first_won else 0.0), mid
            inn1 = [q for q in pts if q["inn"] == 0][-1]
            inn2 = next(q for q in pts if q["inn"] == 1)
            assert inn2["x"] == 20.0, mid
            full = s["target"]["balls"] == 120 and [i for i in m["inns"] if not i["so"]][0]["sb"] == 120
            if full and s["target"]["runs"] == sum(b[4] + b[5] + b[6] + b[7] + b[8] + b[9]
                                                   for b in [i for i in m["inns"] if not i["so"]][0]["b"]) + 1:
                gaps.append(abs(inn2["p"] - inn1["p"]))
    assert len(none) == 6                     # the six innings of unknown length (A17), nothing more
    assert len(gaps) > 1100 and max(gaps) <= 0.05 and sum(gaps) / len(gaps) <= 0.03


def test_rinku_singhs_last_over_is_the_swing_and_kolkata_came_back_from_under_one_percent(real):
    mid = next(i for i, m in real.matches.items() if m["day"] == "2023-04-09"
               and {RM.side(real, m["a"]).short, RM.side(real, m["b"]).short} == {"GT 2023", "KKR 2023"})
    s = WP.series(real, mid)
    top = s["swings"][0]
    assert (top["inn"], top["over"], top["batter"], top["batter_runs"]) == (1, 20, "Rinku Singh", 30)
    assert top["from"] > 0.99 and top["to"] == 0.0
    assert s["low"]["p"] < 0.01 and RM.side(real, s["low"]["fs"]).short == "KKR 2023"
    at = next(q for q in s["points"] if q["x"] == s["low"]["x"])
    assert s["low"]["x"] < s["points"][-1]["x"] and s["low"]["p"] == round(1 - at["p"], 4)


def test_a_rain_revised_chase_reads_its_own_target(real):
    s = WP.series(real, "392186")
    assert s["target"] == {"runs": 69, "balls": 56}
    assert s["points"][-1]["p"] == 0.0           # KKR passed the revised 69


def test_the_route_and_the_page_carry_it(real):
    from fastapi.testclient import TestClient
    from web.app import app
    with TestClient(app) as client:
        j = client.get("/api/almanack/match/980987?c=2").json()
    assert j["charts"]["winprob"]["points"][-1]["p"] == 1.0      # RCB batted first and won
    js = (STATIC / "replay.js").read_text()
    assert "?c=${RP_MATCH_SHAPE}" in js


def node(code: str, tmp: Path):
    src = ("var document = {addEventListener(){}, getElementById(){ return null; }};\nvar window = {addEventListener(){}};\n"
           + (STATIC / "charts.js").read_text() + "\n" + (STATIC / "matchcharts.js").read_text()
           + f"\nconsole.log(JSON.stringify((() => {{ {code} }})()));\n")
    f = tmp / "t.js"
    f.write_text(src)
    return json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)


@needs_node
def test_a_chance_is_never_rounded_to_a_certainty(tmp_path):
    got = node("return [0, 0.004, 0.5, 0.996, 1].map(mcPct);", tmp_path)
    assert got == ["0%", "under 1%", "50%", "over 99%", "100%"]


@needs_node
def test_the_chart_draws_numbers_its_swings_and_escapes_names(real, tmp_path):
    from web.replay_routes import match_charts
    c = match_charts(real, "980987")
    c["winprob"]["swings"][0]["batter"] = "<b>X</b>"
    c["winprob"]["swings"][0]["wickets"] = 0
    out = node(f"const c = {json.dumps(c)}; return [mcSvg('win', c, 900, 560), mcSvg('win', c, 360, 520), mcTable('win', c)];",
               tmp_path)
    for svg in out[:2]:
        assert "<b>" not in svg and "&lt;b&gt;X" in svg
        assert all(f">{k}</text>" in svg for k in ("1", "2", "3"))
    assert out[2].count("<tr>") > 30
    none = node(f"const c = {json.dumps({**c, 'winprob': None})}; return mcSvg('win', c, 900, 500);", tmp_path)
    assert "unknown length" in none
