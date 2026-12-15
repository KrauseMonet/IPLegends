"""[A384] The chart builder: its rules, its numbers, its drawing and where it is linked from.

The numbers are tested the way the explorer's are (A322): the browser's `chModel` runs under node
on the real archive file and must give exactly the Python mirror's answer, and the Python mirror
sits on `snapshot_explorer.aggregate`, which the player pages agree with. A chart's wholeness
(a pie's parts add up to the total they split, a stack to its bar) is checked against an
unsplit question, which shares none of the splitting code.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import almanack_charts as C
from tools import snapshot_explorer as E

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
AL = STATIC / "almanack"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@pytest.fixture(scope="module")
def real():
    return E.read()


def run(code: str, tmp: Path, data: bool = False):
    """Runs `code` with explorer.js and charts.js loaded; `data` also opens the real archive as
    IDX and COLS. The last expression's JSON is the result."""
    load = ""
    if data:
        load = f"""
const zlib = require('zlib');
const IDX = JSON.parse(fs.readFileSync({json.dumps(str(E.INDEX))}, 'utf8'));
const raw = zlib.gunzipSync(fs.readFileSync({json.dumps(str(E.DATA))}));
const buf = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
const COLS = {{}};
for (const [name, kind, off] of IDX.cols) COLS[name] = kind === 'u8' ? new Uint8Array(buf, off, IDX.n) : new Uint16Array(buf, off, IDX.n);
const TEAMS = {json.dumps(C.team_colours(json.loads(E.INDEX.read_text())))};
"""
    src = ("const fs = require('fs');\nvar document = {addEventListener(){}};\n"
           + (STATIC / "explorer.js").read_text() + "\n" + (STATIC / "charts.js").read_text() + "\n"
           + load + f"\nconsole.log(JSON.stringify((() => {{ {code} }})()));\n")
    f = tmp / "t.js"
    f.write_text(src)
    return json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)


def ref(r):
    return None if r is None else [r["label"], r["value"]]


def numbers(m: dict) -> dict:
    """A browser model as the Python mirror's shape."""
    if "points" in m:
        return {"points": [[p["label"], p["x"], p["y"]] for p in m["points"]], "refX": ref(m.get("refX")),
                "refY": ref(m.get("refY"))}
    out = {"cats": [c["label"] for c in m["cats"]], "series": [[s["label"], s["values"]] for s in m["series"]]}
    if m["type"] in ("bar", "line", "pie") and len(m["series"]) == 1 and not m.get("by2"):
        out["ref"] = ref(m.get("ref"))
    return out


def mirror(spec: dict, real) -> dict:
    got = C.model(spec, *real)
    if "points" in got:
        return {"points": [list(p) for p in got["points"]], "refX": list(got["refX"]) if got["refX"] else None,
                "refY": list(got["refY"]) if got["refY"] else None}
    out = {"cats": got["cats"], "series": [[n, v] for n, v in got["series"]]}
    if "ref" in got:
        out["ref"] = list(got["ref"]) if got["ref"] else None
    return out


# --------------------------------------------------------------------------- the numbers

SPECS = [spec for _t, _s, spec in C.EXAMPLES] + [
    {"type": "bar", "mode": "bowl", "by": "player", "m": "econ", "phase": 3, "min": 300},
    {"type": "bar", "mode": "bat", "by": "player", "by2": "phase", "m": "sr", "players": ["virat-kohli", "chris-gayle"]},
    {"type": "pie", "mode": "bat", "by": "position", "m": "runs"},
    {"type": "line", "mode": "bowl", "by": "season", "by2": "style", "m": "econ"},
    {"type": "stacked", "mode": "bat", "by": "season", "by2": "position", "m": "runs", "team": "mumbai-indians"},
    {"type": "bar", "mode": "bat", "by": "ground", "m": "sixes", "top": 5, "from": 2020},
    # a scatter marks its players and keeps everyone else: filtering by them would leave two points
    {"type": "scatter", "mode": "bowl", "by": "player", "m": "econ", "x": "sr", "min": 1200,
     "players": ["jasprit-bumrah", "sunil-narine"]},
    # [A385]
    {"type": "heatmap", "mode": "bat", "by": "team", "by2": "season", "m": "sr", "top": 10},
    {"type": "heatmap", "mode": "bowl", "by": "phase", "by2": "style", "m": "wkts"},
    {"type": "strip", "mode": "bowl", "by": "player", "m": "econ", "of": 17, "ot": 20, "min": 120,
     "players": ["jasprit-bumrah"]},
    {"type": "line", "mode": "bowl", "by": "season", "m": "wkts", "cum": 1, "players": ["jasprit-bumrah"]},
    # Raina missed 2020 and 2022: a running total carries through a season he did not play
    {"type": "line", "mode": "bat", "by": "season", "by2": "player", "m": "runs", "cum": 1,
     "players": ["suresh-raina", "virat-kohli"]},
    {"type": "bar", "mode": "bat", "by": "player", "m": "share", "from": 2024, "to": 2024, "min": 150},
    {"type": "bar", "mode": "bat", "by": "player", "m": "bpb", "pf": 5, "pt": 7, "min": 200},
    {"type": "bar", "mode": "bowl", "by": "player", "m": "bdryb", "vs": "virat-kohli", "min": 24},
    {"type": "bar", "mode": "bat", "by": "season", "m": "fifties", "players": ["virat-kohli"]},
]


@needs_node
def test_the_browser_draws_exactly_the_numbers_the_python_mirror_works_out(real, tmp_path):
    got = run(f"return {json.dumps(SPECS)}.map(s => chModel(s, IDX, COLS, {{teamColours: TEAMS}}));", tmp_path, data=True)
    for spec, m in zip(SPECS, got):
        assert "refused" not in m, (spec, m.get("refused"))
        assert numbers(m) == mirror(spec, real), spec


@needs_node
def test_a_pie_and_a_stack_add_up_to_the_total_they_split(real, tmp_path):
    index, cols = real
    got = run("""
      const kohli = chModel({type: 'pie', mode: 'bat', by: 'phase', m: 'runs', players: ['virat-kohli']}, IDX, COLS);
      const pos = chModel({type: 'pie', mode: 'bat', by: 'position', m: 'runs'}, IDX, COLS);
      const stack = chModel({type: 'stacked', mode: 'bat', by: 'team', by2: 'phase', m: 'runs', top: 15}, IDX, COLS);
      return {kohli, pos, stack};""", tmp_path, data=True)
    k = next(i for i, p in enumerate(index["people"]) if p[1] == "virat-kohli")
    total = E.aggregate(index, cols, {"mode": "bat", "by": "player"})[k]["runs"]
    assert sum(got["kohli"]["series"][0]["values"]) == total
    all_runs = sum(r["runs"] for r in E.aggregate(index, cols, {"mode": "bat", "by": "player"}).values())
    pos = got["pos"]
    assert len(pos["cats"]) == C.MAX_PARTS and pos["cats"][-1]["label"].startswith("Other (")   # 11 places, 7 + Other
    assert sum(pos["series"][0]["values"]) == all_runs
    teams = E.aggregate(index, cols, {"mode": "bat", "by": "team"})
    names = {index["teams"][k]: r["runs"] for k, r in teams.items()}
    for i, c in enumerate(got["stack"]["cats"]):
        assert sum(s["values"][i] for s in got["stack"]["series"]) == names[c["label"]], c["label"]


@needs_node
def test_every_colour_in_a_chart_is_its_own(tmp_path):
    got = run("""
      const specs = [{type: 'stacked', mode: 'bat', by: 'team', by2: 'phase', m: 'runs', top: 15},
                     {type: 'stacked', mode: 'bat', by: 'season', by2: 'position', m: 'runs'},
                     {type: 'bar', mode: 'bat', by: 'season', by2: 'position', m: 'sr'},
                     {type: 'pie', mode: 'bat', by: 'howout', m: 'outs'},
                     {type: 'pie', mode: 'bowl', by: 'style', m: 'wkts'},
                     {type: 'line', mode: 'bat', by: 'season', by2: 'player', m: 'runs',
                      players: ['virat-kohli', 'rohit-sharma', 'ms-dhoni', 'chris-gayle', 'ab-de-villiers', 'david-warner', 'suresh-raina', 'shikhar-dhawan']}];
      return specs.map(s => { const m = chModel(s, IDX, COLS, {teamColours: TEAMS});
        return m.series.length > 1 ? m.series.map(x => x.colour) : m.series[0].colours; });""", tmp_path, data=True)
    for colours in got:
        assert len(colours) >= 2 and len(set(colours)) == len(colours), colours
        assert all(isinstance(c, str) and re.fullmatch(r"#[0-9a-f]{6}", c) for c in colours), colours


@needs_node
def test_an_unknown_phase_is_grey_and_never_a_named_colour(tmp_path):
    got = run("""const m = chModel({type: 'stacked', mode: 'bat', by: 'team', by2: 'phase', m: 'runs'}, IDX, COLS);
      return [m.series.map(s => [s.label, s.colour]), CH_OTHER];""", tmp_path, data=True)
    colours, grey = dict(got[0]), got[1]
    assert colours["Unknown"] == grey and grey not in [c for n, c in colours.items() if n != "Unknown"]


@needs_node
def test_a_results_colours_are_fixed_whichever_parts_a_chart_shows(tmp_path):
    """[A386] Won, lost and no result keep their colours, in a team that has had a no result and
    one that has not."""
    got = run("""const one = team => Object.fromEntries(chModel({type: 'stacked', mode: 'team', by: 'season', by2: 'outcome',
        m: 'played', team}, IDX, COLS).series.map(s => [s.label, s.colour]));
      return [one('mumbai-indians'), one('delhi-capitals'), CH_PALETTE, CH_OTHER];""", tmp_path, data=True)
    mi, dc, pal, grey = got
    assert "No result" not in mi and dc["No result"] == grey
    assert mi["Won"] == dc["Won"] == pal[0] and mi["Lost"] == dc["Lost"] == pal[1]


@needs_node
def test_a_picked_player_keeps_his_colour_whoever_else_is_picked(tmp_path):
    got = run("""
      const a = chModel({type: 'line', mode: 'bat', by: 'season', by2: 'player', m: 'runs', players: ['virat-kohli', 'ms-dhoni']}, IDX, COLS);
      const b = chModel({type: 'line', mode: 'bat', by: 'season', by2: 'player', m: 'runs', players: ['virat-kohli', 'rohit-sharma', 'ms-dhoni']}, IDX, COLS);
      return [a.series.map(s => [s.label, s.colour]), b.series.map(s => [s.label, s.colour])];""", tmp_path, data=True)
    assert got[0][0] == got[1][0]                                    # the first pick keeps slot 1
    assert got[1] == [[n, C.PALETTE[i]] for i, (n, _c) in enumerate(got[1])]


@needs_node
def test_a_line_leaves_a_gap_where_a_player_did_not_play_and_a_stack_counts_none(tmp_path):
    got = run("""
      // Kohli played 2008, Gill did not: the season is on the axis, and Gill's line has a gap there.
      const p = ['shubman-gill', 'virat-kohli'];
      const line = chModel({type: 'line', mode: 'bat', by: 'season', by2: 'player', m: 'runs', players: p}, IDX, COLS);
      const bar = chModel({type: 'stacked', mode: 'bat', by: 'season', by2: 'player', m: 'runs', players: p}, IDX, COLS);
      return [line.cats.map(c => c.label), line.series[0].values, bar.series[0].values];""", tmp_path, data=True)
    seasons, line, bar = got
    assert line[seasons.index("2008")] is None and bar[seasons.index("2008")] == 0


@needs_node
def test_a_reference_line_is_the_leagues_own_figure_from_every_ball_it_covers(real, tmp_path):
    """An "Overall" strike rate is the runs over the balls of every qualifying batter, not an
    average of their strike rates, and it counts those beyond the top twelve shown too."""
    index, cols = real
    got = run("""return chModel({type: 'bar', mode: 'bat', by: 'player', m: 'sr', vs: 'jasprit-bumrah', min: 30}, IDX, COLS).ref;""",
              tmp_path, data=True)
    vs = next(i for i, p in enumerate(index["people"]) if p[1] == "jasprit-bumrah")
    rows = [r for r in E.aggregate(index, cols, {"mode": "bat", "by": "player", "vs": vs}).values() if r["balls"] >= 30]
    assert len(rows) > 12
    assert got["label"] == "Overall" and abs(got["value"] - 100 * sum(r["runs"] for r in rows) / sum(r["balls"] for r in rows)) < 1e-9


@needs_node
def test_a_running_total_ends_at_the_total_and_a_heatmap_keeps_only_cells_with_enough_balls(real, tmp_path):
    index, cols = real
    got = run("""return [chModel({type: 'line', mode: 'bat', by: 'season', m: 'runs', cum: 1, players: ['virat-kohli']}, IDX, COLS),
                         chModel({type: 'heatmap', mode: 'bowl', by: 'team', by2: 'phase', m: 'econ', top: 15}, IDX, COLS)];""",
              tmp_path, data=True)
    line, heat = got
    k = next(i for i, p in enumerate(index["people"]) if p[1] == "virat-kohli")
    vals = line["series"][0]["values"]
    assert vals[-1] == E.aggregate(index, cols, {"mode": "bat", "by": "player"})[k]["runs"] and vals == sorted(vals)
    assert "Unknown" not in [s["label"] for s in heat["series"]]                  # a gap in the record, left out
    cells = E.aggregate(index, cols, {"mode": "bowl", "by": "team", "by2": "phase"})
    names = {t: i for i, t in enumerate(index["teams"])}
    for s in heat["series"]:
        ph = ["Unknown", "Powerplay", "Middle overs", "Death overs"].index(s["label"])
        for c, v in zip(heat["cats"], s["values"]):
            r = cells.get((names[c["label"]], ph))
            assert (v is None) == (r is None or r["balls"] < 30), (c["label"], s["label"])
    assert heat["lo"] == min(v for s in heat["series"] for v in s["values"] if v is not None)


@needs_node
def test_a_heatmap_shades_a_cell_only_from_thirty_balls(real, tmp_path):
    """Kochi's lower order faced a handful of balls in some phases: those cells stay unshaded."""
    index, cols = real
    got = run("""return chModel({type: 'heatmap', mode: 'bat', by: 'position', by2: 'phase', m: 'sr', team: 'kochi-tuskers-kerala'}, IDX, COLS);""",
              tmp_path, data=True)
    team = index["teams"].index("Kochi Tuskers Kerala")
    cells = E.aggregate(index, cols, {"mode": "bat", "by": "position", "by2": "phase", "team": team})
    thin = 0
    for s in got["series"]:
        ph = ["Unknown", "Powerplay", "Middle overs", "Death overs"].index(s["label"])
        for c, v in zip(got["cats"], s["values"]):
            r = cells.get((int(c["label"].split()[-1]), ph))
            thin += r is not None and r["balls"] < 30
            assert (v is None) == (r is None or r["balls"] < 30), (c["label"], s["label"])
    assert thin >= 3                                                      # the rule has cells to act on


@needs_node
def test_a_heatmaps_shade_rises_with_its_value(tmp_path):
    got = run("""const m = chModel({type: 'heatmap', mode: 'bat', by: 'team', by2: 'season', m: 'sr', top: 15}, IDX, COLS);
      return chSvg(m, 900, 520);""", tmp_path, data=True)
    cells = [(int(st), float(v.replace(",", ""))) for st, v in
             re.findall(r'data-step="(\d)" data-tip="[^"]*: ([\d.,]+) strike rate"', got)]
    assert len(cells) > 100
    cells.sort(key=lambda c: c[1])
    assert all(a[0] <= b[0] for a, b in zip(cells, cells[1:]))
    assert cells[0][0] == 0 and cells[-1][0] == 6


@needs_node
def test_no_two_dots_of_a_strip_sit_on_each_other(tmp_path):
    got = run("""const xs = Array.from({length: 120}, (_, i) => 300 + (i * 37) % 90);
      return [xs, chSwarm(xs, 4, 400)];""", tmp_path)
    xs, ys = got
    for i in range(len(xs)):
        for j in range(i):
            assert abs(xs[i] - xs[j]) >= 9 or abs(ys[i] - ys[j]) >= 9, (i, j)


# --------------------------------------------------------------------------- the rules

OK = {"type": "bar", "mode": "bat", "by": "season", "m": "runs"}
REFUSED = [
    ({"type": "pie", "m": "sr", "by": "phase"}, "doesn't add up"),
    ({"type": "stacked", "m": "avg", "by2": "phase"}, "doesn't add up"),
    ({"type": "pie", "by": "phase", "by2": "style"}, "one set of parts"),
    ({"type": "pie", "by": "season"}, "can't be read as slices"),
    ({"type": "pie", "by": "ground"}, "can't be read as slices"),
    ({"type": "line", "by": "player"}, "needs an order"),
    ({"type": "stacked", "by": "season"}, "needs something to split"),
    ({"type": "scatter", "by": "player", "x": "runs"}, "second, different measure"),
    ({"by": "howout", "m": "runs"}, "only show dismissals"),
    ({"mode": "bowl", "by": "howout", "m": "econ"}, "only show wickets"),
    ({"by": "phase", "by2": "phase"}, "other than"),
    ({"by": "phase", "by2": "season"}, "too many"),
    ({"by2": "ground"}, "too many"),
    ({"by2": "player"}, "Pick the players"),
    ({"players": [f"p{i}" for i in range(9)]}, "at most 8"),
    ({"m": "hs"}, "Pick something to measure"),
    ({"m": "share", "by": "team"}, "player's own figure"),
    ({"type": "line", "m": "sr", "cum": 1}, "running total"),
    ({"type": "bar", "cum": 1}, "running total"),
    ({"type": "heatmap"}, "second grouping"),
    ({"type": "strip", "by": "player", "by2": "phase"}, "one set of dots"),
    ({"type": "strip", "by": "howout", "m": "outs"}, "too few parts"),
    ({"type": "heatmap", "by2": "ground"}, "too many"),
    ({"of": 18, "ot": 16}, "first over"),
    ({"pf": 7, "pt": 4}, "first batting position"),
    # [A386] team results count matches, so nothing that reads a ball; and the other way round
    ({"mode": "team", "by": "team", "m": "winp", "players": ["virat-kohli"]}, "whole matches"),
    ({"mode": "team", "by": "team", "m": "winp", "phase": 3}, "whole matches"),
    ({"mode": "team", "by": "team", "m": "winp", "inn": 1}, "whole matches"),
    ({"mode": "team", "by": "phase", "m": "winp"}, "Pick what to show"),
    ({"mode": "team", "by": "team", "by2": "style", "m": "winp"}, "Pick a split"),
    ({"by": "venue"}, "Pick what to show"),
    ({"venue": 1}, "filters for team results"),
    ({"mode": "bowl", "m": "wkts", "toss": 2}, "filters for team results"),
    ({"mode": "team", "type": "pie", "by": "outcome", "m": "winp"}, "doesn't add up"),
]
ALLOWED = [
    {}, {"type": "line"}, {"type": "pie", "by": "phase"}, {"type": "pie", "by": "howout", "m": "outs"},
    {"type": "stacked", "by2": "style"}, {"type": "scatter", "by": "player", "m": "sr", "x": "avg"},
    {"type": "bar", "by": "player", "m": "sr"}, {"type": "line", "by": "position", "m": "avg", "by2": "innings"},
    {"type": "pie", "mode": "bowl", "by": "team", "m": "wkts"},
    {"type": "heatmap", "by": "team", "by2": "season", "m": "sr"}, {"type": "strip", "by": "player", "m": "sr"},
    {"type": "line", "cum": 1}, {"type": "bar", "by": "player", "m": "share"},
    {"type": "line", "by": "season", "by2": "player", "m": "share", "players": ["virat-kohli"]},
    {"vs": "jasprit-bumrah", "of": 16, "ot": 20, "pf": 1, "pt": 3},
    {"mode": "team", "by": "team", "m": "winp"}, {"mode": "team", "type": "pie", "by": "outcome", "m": "played"},
    {"mode": "team", "type": "heatmap", "by": "team", "by2": "venue", "m": "winp"},
    {"mode": "team", "type": "line", "by": "season", "by2": "batting", "m": "winp", "toss": 1, "venue": 2},
    {"mode": "team", "type": "stacked", "by": "season", "by2": "outcome", "m": "played", "team": "mumbai-indians"},
    {"mode": "team", "type": "scatter", "by": "team", "m": "winp", "x": "played"},
]


@needs_node
def test_the_rules_refuse_what_cannot_be_drawn_honestly_and_their_fix_draws_it(tmp_path):
    specs = [{**OK, **d} for d, _w in REFUSED]
    got = run(f"""return {json.dumps(specs)}.map(s => {{ const r = chRefusal(s);
        return [r && r.msg, r && r.fix ? chRefusal({{...s, ...r.fix}}) : 'nofix']; }});""", tmp_path)
    for (d, words), (msg, after) in zip(REFUSED, got):
        assert msg and words in msg, (d, msg)
        # the offered fix leads somewhere drawable, or to the next thing to choose
        assert after is None or after == "nofix" or after["msg"] != msg, (d, msg, after)


@needs_node
def test_the_rules_allow_every_honest_chart(tmp_path):
    specs = [{**OK, **d} for d in ALLOWED]
    assert run(f"return {json.dumps(specs)}.map(chRefusal);", tmp_path) == [None] * len(ALLOWED)


@needs_node
def test_the_pie_rule_matches_what_is_additive(tmp_path):
    """A pie is offered for exactly the totals that add up, in both disciplines and in team results."""
    got = run("""return Object.fromEntries([['bat', 'phase'], ['bowl', 'phase'], ['team', 'outcome']].map(([mode, by]) => [mode,
        CH_MEASURES[mode].filter(([k]) => !chRefusal({type: 'pie', mode, by, m: k})).map(([k]) => k)]));""", tmp_path)
    assert got == {"bat": ["runs", "balls", "outs", "fours", "sixes"], "bowl": ["wkts", "runs", "balls", "sixes"],
                   "team": ["won", "lost", "played", "nr", "tied"]}
    assert {m: sorted(v) for m, v in got.items()} == {m: sorted(v) for m, v in C.ADDITIVE.items()}


# --------------------------------------------------------------------------- the address, the drawing

@needs_node
def test_a_chart_survives_its_own_link_and_the_pages_links(tmp_path):
    specs = SPECS + [{"type": "bar", "mode": "bat", "by": "team", "m": "runs", "title": "Mine & yours <b>?</b>", "opp": "mumbai-indians"},
                     {"type": "bar", "mode": "bat", "by": "player", "m": "sr", "vs": "jasprit-bumrah", "of": 1, "ot": 6, "pf": 1, "pt": 2}]
    urls = [C.url(s) for s in specs]
    got = run(f"""return [{json.dumps(specs)}.map(s => chFromUrl(chToUrl(s).split('?')[1])),
                          {json.dumps(urls)}.map(u => chFromUrl(u.split('?')[1]))];""", tmp_path)
    for s, a, b in zip(specs, *got):
        assert a == s == b, s


@needs_node
def test_an_older_link_naming_one_batting_position_opens_as_a_band_of_one(tmp_path):
    assert run("return chFromUrl('?type=bar&mode=bat&by=player&m=sr&pos=4');", tmp_path) == \
        {"type": "bar", "mode": "bat", "by": "player", "m": "sr", "pf": 4, "pt": 4}


@needs_node
def test_ticks_cover_the_range_in_round_steps(tmp_path):
    got = run("return [[0, 973], [0, 7.3], [-2.4, 11], [0, 45163], [130, 178]].map(([a, b]) => chTicks(a, b));", tmp_path)
    for (lo, hi), t in zip([(0, 973), (0, 7.3), (-2.4, 11), (0, 45163), (130, 178)], got):
        assert t[0] <= lo and t[-1] >= hi and 3 <= len(t) <= 9
        steps = {round(b - a, 9) for a, b in zip(t, t[1:])}
        assert len(steps) == 1
        step = steps.pop()
        mant = step / 10 ** (len(str(int(step))) - 1) if step >= 1 else step * 10 ** len(str(step).split(".")[1].rstrip("0"))
        assert round(mant, 6) in (1, 2, 2.5, 5, 10), step


@needs_node
def test_the_drawing_shows_every_number_the_model_holds(tmp_path):
    """Each mark carries its value in its tip, a pie's slices sweep the whole circle in proportion,
    and nothing the chart shows is only in its colours: the table holds every value too."""
    got = run("""
      const out = [];
      for (const s of [{type: 'pie', mode: 'bowl', by: 'phase', m: 'wkts', players: ['jasprit-bumrah']},
                       {type: 'line', mode: 'bat', by: 'season', by2: 'player', m: 'runs', players: ['virat-kohli', 'rohit-sharma']},
                       {type: 'stacked', mode: 'bat', by: 'season', by2: 'style', m: 'sixes'},
                       {type: 'bar', mode: 'bowl', by: 'player', m: 'econ', phase: 3, min: 300},
                       {type: 'heatmap', mode: 'bowl', by: 'team', by2: 'phase', m: 'econ', top: 15}]){
        const m = chModel(s, IDX, COLS);
        out.push({type: s.type, svg: chSvg(m, 900, 520), table: chTableHtml(m), model: m});
      }
      return out;""", tmp_path, data=True)
    for g in got:
        m = g["model"]
        tips = re.findall(r'data-tip="([^"]+)"', g["svg"])
        cells = re.findall(r'<td class="n">([^<]+)</td>', g["table"])
        values = [v for s in m["series"] for v in s["values"] if v is not None]
        places = m["places"]
        shown = [f"{v:,.{places}f}" if places else f"{round(v):,}" for v in values]
        for s in shown:
            assert any(s in t for t in tips), (g["type"], s)
            assert s in cells, (g["type"], s)
        if g["type"] == "pie":
            sweeps = [float(x) for x in re.findall(r'data-sweep="([\d.]+)"', g["svg"])]
            assert abs(sum(sweeps) - 360) < 0.01
            total = sum(values)
            assert all(abs(sw - 360 * v / total) < 0.01 for sw, v in zip(sweeps, values))


@needs_node
def test_text_is_escaped_everywhere_it_is_drawn(tmp_path):
    """Archive names are drawn into the SVG and the table; a reader's title is set as text by the
    page (never markup), and a name read from the address goes into the player chips, escaped."""
    bad = '<img src=x onerror=alert(1)>'
    got = run(f"""const b = {json.dumps(bad)};
      const m = {{type: 'bar', mode: 'bat', by: 'player', m: 'runs', measure: b, places: 0, min: 0, note: '',
                 cats: [{{key: 1, label: b}}, {{key: 2, label: 'x'}}], series: [{{key: 'a', label: b, colour: '#338ced', values: [5, 3]}},
                 {{key: 'b', label: 'y', colour: '#e76624', values: [1, 2]}}]}};
      const pie = {{...m, type: 'pie', series: [{{...m.series[0], colours: ['#338ced', '#e76624']}}]}};
      const heat = {{...m, type: 'heatmap', lo: 1, hi: 5}};
      const strip = {{...m, type: 'strip', points: [{{key: 1, label: b, x: 3, y: 3, mark: true}}, {{key: 2, label: 'z', x: 5, y: 5}}],
                      refX: {{label: 'Overall', value: 4, places: 1}}}};
      return [chSvg(m), chSvg(pie), chTableHtml(m), chEsc(b), chSvg(heat), chSvg(strip), chTableHtml(strip)];""", tmp_path)
    for out in got:
        assert "<img" not in out, out[:200]
    js = (STATIC / "charts.js").read_text()
    chips = re.search(r"chById\('chPicked'\)\.innerHTML = .*?\.join\(''\);", js, re.S).group(0)
    assert "chEsc(slug)" in chips and "chEsc(p ? p[0] : slug)" in chips
    assert "chById('chTitleOut').textContent = chTitle(" in js          # the title is never markup


# --------------------------------------------------------------------------- the page and its links

def test_the_page_is_served_routed_and_in_the_sitemap():
    from fastapi.testclient import TestClient
    from web.app import app
    assert TestClient(app).get("/almanack/charts").status_code == 200
    routes = json.loads((ROOT / "vercel.json").read_text())["routes"]
    assert any(re.fullmatch(r["src"], "/almanack/charts") and r.get("dest", "").endswith("$1.html") for r in routes)
    assert "<loc>https://fineleg.app/almanack/charts</loc>" in (STATIC / "sitemap.xml").read_text()
    assert 'href="/almanack/charts"' in (ROOT / "web" / "partials" / "almanacknav.html").read_text()


def test_the_page_loads_the_archive_by_its_hash_and_its_scripts_in_order():
    page = (AL / "charts.html").read_text()
    import hashlib
    assert f'data-index="/static/almanack/explorer.json?v={hashlib.sha256(E.INDEX.read_text().encode()).hexdigest()[:10]}"' in page
    assert f'data-data="/static/almanack/explorer.bin.gz?v={hashlib.sha256(E.DATA.read_bytes()).hexdigest()[:10]}"' in page
    order = [page.index(f'/static/{s}.js') for s in ("explorer", "statcard", "charts")]
    assert order == sorted(order)


def test_every_worked_example_is_on_the_page_with_its_numbers_and_a_link(real):
    page = (AL / "charts.html").read_text()
    for title, _s, spec in C.EXAMPLES:
        assert f"<h3>{C.esc(title)}</h3>" in page
        assert C.url(spec).replace("&", "&amp;") in page
    first = C.EXAMPLES[0][2]
    assert f'data-start="?{C.url(first).split("?", 1)[1].replace("&", "&amp;")}"' in page


def test_the_palette_and_the_team_colours_are_the_sites_own():
    from web.crests import COLOURS, franchise_code
    js = (STATIC / "charts.js").read_text()
    pal = re.search(r"const CH_PALETTE = \[([^\]]+)\]", js).group(1)
    assert re.findall(r"'(#[0-9a-f]{6})'", pal) == C.PALETTE
    page = (AL / "charts.html").read_text()
    teams = json.loads(re.search(r'<script type="application/json" id="chTeamColours">(.*?)</script>', page).group(1))
    assert teams and all(c == COLOURS[franchise_code(t)] for t, c in teams.items())


@needs_node
def test_every_chart_this_link_on_a_player_page_draws(tmp_path):
    links = []
    for p in sorted((AL / "players").glob("*.html")):
        for href in re.findall(r'<p class="al-chartit">(.*?)</p>', p.read_text()):
            links += [(p.stem, h.replace("&amp;", "&")) for h in re.findall(r'href="([^"]+)"', href)]
    assert len(links) > 2000
    got = run(f"""return {json.dumps([u for _p, u in links])}.map(u => {{ const s = chFromUrl(u.split('?')[1]);
        return [chRefusal(s), s.players, IDX.people.some(p => p[1] === s.players[0])]; }});""", tmp_path, data=True)
    for (page, _u), (refused, players, known) in zip(links, got):
        assert refused is None and players == [page] and known, page


def test_bumrahs_page_links_his_wickets_and_a_pure_batter_gets_no_bowling_chart():
    bumrah = (AL / "players" / "jasprit-bumrah.html").read_text()
    for spec in ({"type": "line", "mode": "bowl", "by": "season", "m": "wkts"},
                 {"type": "pie", "mode": "bowl", "by": "phase", "m": "wkts"},
                 {"type": "pie", "mode": "bowl", "by": "howout", "m": "wkts"}):
        assert C.url({**spec, "players": ["jasprit-bumrah"]}).replace("&", "&amp;") in bumrah, spec
    gill = (AL / "players" / "shubman-gill.html").read_text()
    assert "mode=bat&amp;by=season&amp;m=runs" in gill and "mode=bowl" not in gill


@needs_node
def test_the_explorers_question_becomes_a_chart_that_draws(tmp_path):
    got = run("""
      const qs = [[{mode: 'bat', by: 'season', phase: 3, player: 0, pos: 3}, 'sr'], [{mode: 'bowl', by: 'player', team: 2, min: 300}, 'econ'],
                  [{mode: 'bat', by: 'ground', ground: 4}, 'hs'], [{mode: 'bowl', by: 'phase'}, 'best']];
      return qs.map(([q, sort]) => { const s = chFromExplorer(q, sort, IDX); return [s, chRefusal(s)]; });""", tmp_path, data=True)
    (a, ra), (b, rb), (c, rc), (d, rd) = got
    assert all(r is None for r in (ra, rb, rc, rd))
    assert a["type"] == "line" and a["m"] == "sr" and a["phase"] == 3 and len(a["players"]) == 1
    assert a["pf"] == a["pt"] == 3 and "pos" not in a
    assert b["type"] == "bar" and b["m"] == "econ" and b["team"] == "delhi-capitals" and b["min"] == 300
    assert c["m"] == "runs" and d["m"] == "wkts"                      # a best figure is not a measure; the first is


def test_the_hub_leads_with_the_chart_its_charts_tile_draws(real):
    hub = (STATIC / "almanack.html").read_text()
    tile = hub.split('<a class="al-tool" href="', 1)[1].split("</a>", 1)[0]
    assert tile.startswith(C.url(C.EXAMPLES[0][2]).replace("&", "&amp;"))
    want = mirror(C.EXAMPLES[0][2], real)
    keys = re.findall(r'<span><i style="background:(#[0-9a-f]{6})"></i>([^<]+)</span>', tile)
    assert [n for _c, n in keys] == [s[0] for s in want["series"]]
    assert [c for c, _n in keys] == C.PALETTE[:len(keys)]
    assert tile.count("<polyline") == len(want["series"])
    assert re.findall(r'<polyline fill="none" stroke="(#[0-9a-f]{6})"', tile) == [c for c, _n in keys]
