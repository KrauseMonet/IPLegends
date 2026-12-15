"""[A384] The chart builder's page, `/almanack/charts`, written by `tools.build_almanack`.

The builder itself runs in the browser (`web/static/charts.js`, on top of the explorer's
`exAggregate`). What is written here is what a reader without the script and a crawler get: what
the page does, the rules a chart follows, and each worked example as a plain table of the same
numbers the chart draws.

`model` mirrors charts.js's `chModel` for the numbers a chart shows (categories, series, values,
points), the way `snapshot_explorer.aggregate` mirrors `exAggregate`: a test runs the browser's
model on the real file and requires the same answer for every worked example.
"""

from __future__ import annotations

import hashlib
import json
from urllib.parse import urlencode

from tools import snapshot_explorer as E
from tools.build_history import esc, para, section, table

ORDERED = ("season", "position", "phase", "innings", "stage", "batting")
ADDITIVE = {"bat": ("runs", "balls", "outs", "fours", "sixes"), "bowl": ("runs", "balls", "wkts", "sixes"),
            "team": ("won", "lost", "played", "nr", "tied")}
MAX_PARTS = 8
TOP, TOP_MAX, POINTS, STRIP, HEAT_COLS, HEAT_MIN = 12, 25, 200, 400, 20, 30
HEAT_MIN_MATCHES = 5
PLAYER_MIN = 60
FIELDS = ("type", "mode", "by", "by2", "m", "x", "cum", "players", "vs", "from", "to", "team", "opp", "ground",
          "phase", "of", "ot", "pf", "pt", "style", "inn", "stage", "venue", "bat", "toss", "min", "top", "title")
PHASE = ["Unknown", "Powerplay", "Middle overs", "Death overs"]
STYLE = ["Unknown", "Pace", "Spin"]
STAGE = ["League", "Playoffs", "Final"]

MEASURES = {
    "bat": {"runs": ("Runs", lambda r: r["runs"], 0), "balls": ("Balls faced", lambda r: r["balls"], 0),
            "sr": ("Strike rate", lambda r: 100 * r["runs"] / r["balls"] if r["balls"] else None, 1),
            "avg": ("Average", lambda r: r["runs"] / r["outs"] if r["outs"] else None, 2),
            "outs": ("Dismissals", lambda r: r["outs"], 0), "fours": ("Fours", lambda r: r["fours"], 0),
            "sixes": ("Sixes", lambda r: r["sixes"], 0),
            "dotp": ("Dot ball %", lambda r: 100 * r["dots"] / r["balls"] if r["balls"] else None, 1),
            "bdry": ("Runs in boundaries %",
                     lambda r: 100 * (4 * r["fours"] + 6 * r["sixes"]) / r["runs"] if r["runs"] else None, 1),
            "fifties": ("Fifties", lambda r: r["fifties"], 0), "hundreds": ("Hundreds", lambda r: r["hundreds"], 0),
            "inns": ("Innings", lambda r: r["inns"], 0),
            # [A385]
            "bdryb": ("Boundary %", lambda r: 100 * (r["fours"] + r["sixes"]) / r["balls"] if r["balls"] else None, 1),
            "bpb": ("Balls per boundary", lambda r: r["balls"] / (r["fours"] + r["sixes"]) if r["fours"] + r["sixes"] else None, 1),
            "bp6": ("Balls per six", lambda r: r["balls"] / r["sixes"] if r["sixes"] else None, 1),
            "share": ("Share of team runs %", lambda r: 100 * r["runs"] / r["team_runs"] if r["team_runs"] else None, 1)},
    "bowl": {"wkts": ("Wickets", lambda r: r["wkts"], 0), "runs": ("Runs conceded", lambda r: r["runs"], 0),
             "balls": ("Balls bowled", lambda r: r["balls"], 0),
             "econ": ("Economy", lambda r: 6 * r["runs"] / r["balls"] if r["balls"] else None, 2),
             "avg": ("Average", lambda r: r["runs"] / r["wkts"] if r["wkts"] else None, 2),
             "sr": ("Strike rate", lambda r: r["balls"] / r["wkts"] if r["wkts"] else None, 1),
             "dotp": ("Dot ball %", lambda r: 100 * r["dots"] / r["balls"] if r["balls"] else None, 1),
             "sixes": ("Sixes conceded", lambda r: r["sixes"], 0), "w4": ("Four-wicket hauls", lambda r: r["w4"], 0),
             "inns": ("Innings", lambda r: r["inns"], 0),
             "bdryb": ("Boundary %", lambda r: 100 * (r["fours"] + r["sixes"]) / r["balls"] if r["balls"] else None, 1),
             "bpb": ("Balls per boundary", lambda r: r["balls"] / (r["fours"] + r["sixes"]) if r["fours"] + r["sixes"] else None, 1)},
    # [A386] Team results, counted in matches.
    "team": {"winp": ("Win %", lambda r: 100 * r["won"] / (r["won"] + r["lost"]) if r["won"] + r["lost"] else None, 1),
             "won": ("Won", lambda r: r["won"], 0), "lost": ("Lost", lambda r: r["lost"], 0),
             "played": ("Played", lambda r: r["played"], 0), "nr": ("No result", lambda r: r["nr"], 0),
             "tied": ("Tied", lambda r: r["tied"], 0)},
}
LOW_BETTER = {("bowl", "econ"), ("bowl", "avg"), ("bowl", "sr"), ("bowl", "bdryb"), ("bat", "bpb"), ("bat", "bp6")}
SUMMED = ("inns", "runs", "balls", "outs", "fours", "sixes", "dots", "wkts", "fifties", "hundreds", "w4", "team_runs",
          "played", "won", "lost", "nr", "tied")
# charts.js's CH_PALETTE: the dataviz reference palette's dark steps (a test holds the two equal).
PALETTE = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]

# The worked examples, each a chart the page draws and a table it prints. The first is what the
# builder opens on.
EXAMPLES = [
    ("Kohli, Rohit and Dhoni, season by season",
     "Runs in each IPL season for three of its longest careers.",
     {"type": "line", "mode": "bat", "by": "season", "by2": "player", "m": "runs",
      "players": ["virat-kohli", "rohit-sharma", "ms-dhoni"]}),
    ("When Bumrah takes his wickets",
     "Every IPL wicket of Jasprit Bumrah's, by the phase of the innings it fell in.",
     {"type": "pie", "mode": "bowl", "by": "phase", "m": "wkts", "players": ["jasprit-bumrah"]}),
    ("How Kohli gets out",
     "Every IPL dismissal of Virat Kohli's, by how it happened.",
     {"type": "pie", "mode": "bat", "by": "howout", "m": "outs", "players": ["virat-kohli"]}),
    ("Every franchise's runs, phase by phase",
     "All the runs each franchise's batters have made, split into powerplay, middle overs and death.",
     {"type": "stacked", "mode": "bat", "by": "team", "by2": "phase", "m": "runs", "top": 15}),
    ("Sixes off pace and spin, season by season",
     "How many sixes were hit each season, and off which kind of bowling.",
     {"type": "stacked", "mode": "bat", "by": "season", "by2": "style", "m": "sixes"}),
    ("Strike rate against average",
     "Every batter with at least 1,500 balls faced: how fast against how long, with the league's own figures as lines.",
     {"type": "scatter", "mode": "bat", "by": "player", "m": "sr", "x": "avg", "min": 1500}),
    # [A385]
    ("The race to the most IPL runs",
     "A running total of runs, season by season, for four of the IPL's heaviest scorers.",
     {"type": "line", "mode": "bat", "by": "season", "by2": "player", "m": "runs", "cum": 1,
      "players": ["virat-kohli", "rohit-sharma", "david-warner", "shikhar-dhawan"]}),
    ("Economy, franchise by phase",
     "Every franchise's bowling economy in each phase: one row a franchise, lighter for more runs an over.",
     {"type": "heatmap", "mode": "bowl", "by": "team", "by2": "phase", "m": "econ", "top": 15}),
    ("Hitting in overs 17 to 20 since 2020",
     "Strike rate in the last four overs since the 2020 season, every batter with at least 100 balls there as a dot.",
     {"type": "strip", "mode": "bat", "by": "player", "m": "sr", "from": 2020, "of": 17, "ot": 20, "min": 100,
      "players": ["andre-russell", "heinrich-klaasen"]}),
    ("Who scores off Bumrah",
     "Strike rate against Jasprit Bumrah, for every batter who faced at least 30 balls from him.",
     {"type": "bar", "mode": "bat", "by": "player", "m": "sr", "vs": "jasprit-bumrah", "min": 30}),
    ("Share of their team's runs in 2025",
     "The batters who made the biggest share of their side's runs in the innings they batted, 2025, 150+ balls.",
     {"type": "bar", "mode": "bat", "by": "player", "m": "share", "from": 2025, "to": 2025, "min": 150}),
    # [A386] Team results.
    ("Every franchise's win percentage",
     "Matches won as a share of those with a result, every franchise since 2008; a super over counts as won or lost.",
     {"type": "bar", "mode": "team", "by": "team", "m": "winp", "top": 15}),
    ("At home, away and on neutral grounds",
     "Each franchise's win percentage on its own grounds, on its opponents' and on grounds neither calls home.",
     {"type": "heatmap", "mode": "team", "by": "team", "by2": "venue", "m": "winp", "top": 15}),
    ("Batting first or chasing, season by season",
     "How often the side batting first won, and how often the chasing side did, each season.",
     {"type": "line", "mode": "team", "by": "season", "by2": "batting", "m": "winp"}),
    ("Playoff and final records",
     "Win percentage in the league, the playoffs and finals; a cell needs five matches to be shaded.",
     {"type": "heatmap", "mode": "team", "by": "team", "by2": "stage", "m": "winp", "top": 15}),
    ("Mumbai Indians, season by season",
     "Every Mumbai Indians season's matches, split into won, lost and no result.",
     {"type": "stacked", "mode": "team", "by": "season", "by2": "outcome", "m": "played", "team": "mumbai-indians"}),
]


def url(spec: dict) -> str:
    pairs = []
    for f in FIELDS:
        v = spec.get(f)
        if v is None or v == "" or v == []:
            continue
        pairs.append((f, ",".join(v) if isinstance(v, list) else str(v)))
    return "/almanack/charts?" + urlencode(pairs).replace("%2C", ",")


def text(index: dict, by: str, k: int) -> str:
    if by == "player":
        return index["people"][k][0]
    if by in ("team", "opponent"):
        return index["teams"][k]
    if by == "ground":
        return index["grounds"][k][0]
    if by == "phase":
        return PHASE[k]
    if by == "position":
        return f"No. {k}"
    if by == "style":
        return STYLE[k]
    if by == "innings":
        return "Batting first" if k == 1 else "Batting second"
    if by == "stage":
        return STAGE[k]
    if by == "howout":
        t = index["kinds"][k]
        return "LBW" if t == "lbw" else t[:1].upper() + t[1:]
    if by == "venue":
        return ["Unknown", "Home", "Away", "Neutral"][k]
    if by == "batting":
        return {1: "Batting first", 2: "Chasing"}.get(k, "Unknown")
    if by == "toss":
        return {1: "Won the toss", 2: "Lost the toss"}.get(k, "Unknown")
    if by == "outcome":
        return ["Unknown", "Won", "Lost", "No result"][k]
    return str(k)


def ex_slug(t: str) -> str:
    """explorer.js's `exSlug`: accents dropped, lower case, runs of anything else one hyphen."""
    import re
    import unicodedata
    t = "".join(ch for ch in unicodedata.normalize("NFKD", t) if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def rank(by: str, k: int) -> int:
    if by in ("phase", "style", "batting", "toss", "venue", "outcome"):
        return 99 if k == 0 else k
    return k


def query(spec: dict, index: dict) -> tuple[dict, list[int]]:
    q = {"mode": spec["mode"], "by": spec["by"], "by2": spec.get("by2")}
    for f in ("from", "to", "phase", "of", "ot", "pf", "pt", "style", "inn", "stage", "venue", "bat", "toss"):
        q[f] = spec.get(f)
    slug = ex_slug
    for f, lst, of in (("team", index["teams"], slug), ("opp", index["teams"], slug), ("ground", index["grounds"], lambda g: g[1])):
        q[f] = next(i for i, x in enumerate(lst) if of(x) == spec[f]) if spec.get(f) else None
    ids = [next(i for i, p in enumerate(index["people"]) if p[1] == s) for s in spec.get("players", [])]
    q["vs"] = next(i for i, p in enumerate(index["people"]) if p[1] == spec["vs"]) if spec.get("vs") else None
    q["players"] = None if spec["type"] in ("scatter", "strip") else ids
    return q, ids


def summed(rows: list) -> dict:
    out: dict = {}
    for r in rows:
        for f in SUMMED:
            if f in r:
                out[f] = out.get(f, 0) + r[f]
    return out


def ref(mode: str, m: str, raws: list):
    """charts.js's chRef: a rate over every qualifying group's summed counts ("Overall"), or the
    mean group for a count ("Average")."""
    if not raws:
        return None
    if MEASURES[mode][m][2]:
        v = value(mode, m, summed(raws))
        return None if v is None else ("Overall", v)
    vals = [v for v in (value(mode, m, r) for r in raws) if v is not None]
    return ("Average", sum(vals) / len(vals)) if vals else None


def cumulative(values: list) -> list:
    run, out = None, []
    for v in values:
        if v is not None:
            run = (run or 0) + v
        out.append(run)
    return out


def value(mode: str, m: str, r: dict | None):
    if r is None:
        return None
    return MEASURES[mode][m][1](r)


def agg(mode: str, index: dict, cols: dict, q: dict) -> dict:
    return E.results(index, q) if mode == "team" else E.aggregate(index, cols, q)


def vol(mode: str, r: dict) -> int:
    """A group's size: balls, or matches for team results."""
    return r["played"] if mode == "team" else r["balls"]


def model(spec: dict, index: dict, cols: dict) -> dict:
    """The numbers charts.js draws for `spec`: {cats, series: [(label, values)]} or {points}."""
    mode, m, by, by2 = spec["mode"], spec["m"], spec["by"], spec.get("by2")
    q, ids = query(spec, index)
    how = "howout" in (by, by2)
    mn = 0 if how else spec.get("min", PLAYER_MIN if by == "player" else 0)
    top = min(max(1, spec.get("top") or TOP), TOP_MAX)
    low = (mode, m) in LOW_BETTER
    additive = m in ADDITIVE[mode]
    if spec["type"] in ("scatter", "strip"):
        res = agg(mode, index, cols, {**q, "by2": None})
        xm = m if spec["type"] == "strip" else spec["x"]
        quali = [(k, r) for k, r in res.items() if vol(mode, r) >= mn]
        pts = [(k, text(index, by, k), value(mode, xm, r), value(mode, m, r), vol(mode, r)) for k, r in quali]
        pts = [p for p in pts if p[2] is not None and p[3] is not None]
        pts.sort(key=lambda p: (-p[4], p[0]))
        raws = [r for _k, r in quali]
        cap = STRIP if spec["type"] == "strip" else POINTS
        return {"points": [(p[1], p[2], p[3]) for p in pts[:cap]], "refX": ref(mode, xm, raws),
                "refY": ref(mode, m, raws) if spec["type"] == "scatter" else None}
    whole = agg(mode, index, cols, {**q, "by2": None})
    cats = [k for k in whole if vol(mode, whole[k]) >= mn or how]
    if not by2:
        rows = [(k, text(index, by, k), value(mode, m, whole[k])) for k in cats]
        rows = [r for r in rows if r[2] is not None]
        bar_ref = ref(mode, m, [whole[r[0]] for r in rows]) if spec["type"] == "bar" else None
        if spec["type"] == "pie":
            rows = sorted((r for r in rows if r[2] > 0), key=lambda r: (-r[2], rank(by, r[0])))
            if len(rows) > MAX_PARTS:
                rest = rows[MAX_PARTS - 1:]
                rows = rows[:MAX_PARTS - 1] + [("other", f"Other ({len(rest)})", sum(r[2] for r in rest))]
        elif by in ORDERED:
            rows = sorted(rows, key=lambda r: rank(by, r[0]))[:TOP_MAX]
        else:
            rows = sorted(rows, key=lambda r: (r[2] if low else -r[2], r[0]))[:top]
        vals = [r[2] for r in rows]
        if spec.get("cum"):
            vals = cumulative(vals)
        return {"cats": [r[1] for r in rows], "series": [(MEASURES[mode][m][0], vals)], "ref": bar_ref}
    res = agg(mode, index, cols, q)
    cells, totals = {}, {}
    for (a, b), r in res.items():
        if a not in cats:
            continue
        cells[(a, b)] = r
        t = totals.setdefault(b, {})
        for f in SUMMED:
            if f in r:
                t[f] = t.get(f, 0) + r[f]
    if by in ORDERED:
        cats.sort(key=lambda k: rank(by, k))
    else:
        cats = sorted((k for k in cats if value(mode, m, whole[k]) is not None),
                      key=lambda k: (value(mode, m, whole[k]) if low else -value(mode, m, whole[k]), k))[:top]
    keys = [i for i in ids if i in totals] if by2 == "player" else sorted(totals, key=lambda k: rank(by2, k))
    other = None
    if spec["type"] == "heatmap":
        known = lambda g, k: not (g in ("phase", "style") and k == 0)  # noqa: E731
        keys = [k for k in keys if known(by2, k)]
        cats = [k for k in cats if known(by, k)]
        if len(keys) > HEAT_COLS:
            keep = set(sorted(keys, key=lambda k: (-vol(mode, totals[k]), k))[:HEAT_COLS])
            keys = [k for k in keys if k in keep]
        hmin = HEAT_MIN_MATCHES if mode == "team" else HEAT_MIN
        return {"cats": [text(index, by, k) for k in cats],
                "series": [(text(index, by2, b), [value(mode, m, cells[(a, b)]) if (a, b) in cells and vol(mode, cells[(a, b)]) >= hmin
                                                  else None for a in cats]) for b in keys]}
    if len(keys) > MAX_PARTS:
        big = sorted(keys, key=lambda k: (-vol(mode, totals[k]), k))
        if additive:
            keep = set(big[:MAX_PARTS - 1])
            other = [k for k in keys if k not in keep]
            keys = [k for k in keys if k in keep]
        else:
            keep = set(big[:MAX_PARTS])
            keys = [k for k in keys if k in keep]

    def cell(a, b):
        v = value(mode, m, cells.get((a, b)))
        return 0 if v is None and additive and spec["type"] != "line" else v

    series = [(text(index, by2, b), [cell(a, b) for a in cats]) for b in keys]
    if other:
        series.append((f"Other ({len(other)})", [sum(value(mode, m, cells.get((a, b))) or 0 for b in other) for a in cats]))
    if spec.get("cum"):
        series = [(n, cumulative(v)) for n, v in series]
    return {"cats": [text(index, by, k) for k in cats], "series": series}


def shown(v, places: int) -> str:
    if v is None:
        return "-"
    return f"{v:,.{places}f}" if places else f"{round(v):,}"


def example(index: dict, cols: dict, title: str, sentence: str, spec: dict) -> str:
    mode, m = spec["mode"], spec["m"]
    places = MEASURES[mode][m][2]
    got = model(spec, index, cols)
    if "points" in got and spec["type"] == "strip":
        rows = sorted(got["points"], key=lambda p: -p[1])[:15]
        tbl = table(["Player", MEASURES[mode][m][0]], [[esc(n), shown(x, places)] for n, x, _y in rows])
        tbl += para(f"The fifteen highest of the {len(got['points'])} shown.")
    elif "points" in got:
        xl, xp = MEASURES[mode][spec["x"]][0], MEASURES[mode][spec["x"]][2]
        rows = sorted(got["points"], key=lambda p: -p[2])[:15]
        tbl = table(["Player", xl, MEASURES[mode][m][0]], [[esc(n), shown(x, xp), shown(y, places)] for n, x, y in rows])
        tbl += para(f"The fifteen fastest of the {len(got['points'])} shown.")
    else:
        series = got["series"]
        head = ["", *(esc(s[0]) for s in series)] if len(series) > 1 else ["", esc(series[0][0])]
        rows = [[esc(c), *(shown(s[1][i], places) for s in series)] for i, c in enumerate(got["cats"])]
        tbl = table(head, rows)
    return (f"<h3>{esc(title)}</h3>" + para(esc(sentence)) + tbl
            + f'<p class="ch-open"><a class="act ch-example" href="{esc(url(spec))}">Draw this chart</a></p>')


TYPES = (("bar", "Bars"), ("line", "Line"), ("pie", "Pie"), ("stacked", "Stacked"), ("scatter", "Scatter"),
         ("strip", "Dot strip"), ("heatmap", "Heatmap"))
GROUPS = (("season", "Season"), ("player", "Player"), ("team", "Team"), ("opponent", "Opponent"), ("ground", "Ground"),
          ("phase", "Phase"), ("position", "Batting position"), ("style", "Pace or spin"), ("innings", "Innings"),
          ("stage", "Stage"), ("howout", "How out"))
SPLITS = ("player", "team", "opponent", "phase", "position", "style", "innings", "stage", "howout",
          "venue", "batting", "toss", "outcome")


def form() -> str:
    opt = lambda items: "".join(f'<option value="{k}">{esc(t)}</option>' for k, t in items)  # noqa: E731
    field = lambda lab, inner, cls="": f'<label class="ex-f{cls}"><span>{lab}</span>{inner}</label>'  # noqa: E731
    sel = lambda id, any, opts="": f'<select id="{id}" class="room-input"><option value="">{any}</option>{opts}</select>'  # noqa: E731
    types = "".join(f'<button type="button" data-type="{k}" aria-pressed="{str(k == "bar").lower()}">{t}</button>' for k, t in TYPES)
    splits = '<option value="">No split</option>' + opt((k, t) for k, t in GROUPS if k in SPLITS)
    return ('<div class="ex-form ch-form">'
            f'<div class="ex-row"><div class="al-switch ch-types" role="group" aria-label="Chart type">{types}</div>'
            '<div class="al-switch ch-mode" role="group" aria-label="Figures">'
            '<button type="button" data-mode="bat" aria-pressed="true">Batting</button>'
            '<button type="button" data-mode="bowl" aria-pressed="false">Bowling</button>'
            '<button type="button" data-mode="team" aria-pressed="false">Team results</button></div></div>'
            '<div class="ex-row">'
            + field("Measure", '<select id="chM" class="room-input"></select>')
            + f'<label class="ex-f" id="chXWrap"><span>Along the bottom</span><select id="chX" class="room-input"></select></label>'
            + '<label class="ex-f ch-cum hide" id="chCumWrap"><span>Running total</span><input id="chCum" type="checkbox"></label>'
            + field("By", f'<select id="chBy" class="room-input">{opt(GROUPS)}</select>')
            + field("Split by", f'<select id="chBy2" class="room-input">{splits}</select>') + "</div>"
            '<div class="ex-row ch-players ch-ball-only">'
            + field("Players", '<input id="chPlayer" class="room-input" list="chPlayers" autocomplete="off" '
                               'placeholder="Add a player"><datalist id="chPlayers"></datalist>')
            + '<button type="button" class="act" id="chPlayerAdd">Add</button>'
            '<div id="chPicked" class="ch-picked" aria-live="polite"></div><span id="chPlayerNote" class="ch-pnote"></span></div>'
            '<details class="ch-more"><summary>Filters</summary><div class="ex-row">'
            + field("From", sel("chFrom", "First season")) + field("To", sel("chTo", "Last season"))
            + field("For", sel("chTeam", "Any team")) + field("Against", sel("chOpp", "Any opponent"))
            + field("Ground", sel("chGround", "Any ground"))
            + field("Stage", sel("chStage", "Every match", '<option value="0">League</option><option value="1">Playoffs</option><option value="2">Final</option>'))
            + "</div><div class=\"ex-row ch-team-only hide\">"
            + field("Home or away", sel("chVenue", "Anywhere", '<option value="1">At home</option><option value="2">Away</option><option value="3">Neutral ground</option>'))
            + field("Batting", sel("chBat", "First or chasing", '<option value="1">Batting first</option><option value="2">Chasing</option>'))
            + field("Toss", sel("chToss", "Won or lost", '<option value="1">Won the toss</option><option value="2">Lost the toss</option>'))
            + "</div><div class=\"ex-row ch-ball-only\">"
            + field("Phase", sel("chPhase", "Every phase", '<option value="1">Powerplay</option><option value="2">Middle overs</option><option value="3">Death overs</option>'))
            + field("Overs from", sel("chOf", "1", "".join(f'<option value="{i}">{i}</option>' for i in range(1, 21))))
            + field("to", sel("chOt", "20", "".join(f'<option value="{i}">{i}</option>' for i in range(1, 21))))
            + field("Batting at", sel("chPf", "No. 1", "".join(f'<option value="{i}">No. {i}</option>' for i in range(1, 12))))
            + field("to", sel("chPt", "No. 11", "".join(f'<option value="{i}">No. {i}</option>' for i in range(1, 12))))
            + field("Bowling", sel("chStyle", "Pace or spin", '<option value="1">Pace</option><option value="2">Spin</option>'))
            + field("Innings", sel("chInn", "Either", '<option value="1">Batting first</option><option value="2">Batting second</option>'))
            + '<label class="ex-f"><span id="chVsLabel">Against bowler</span><input id="chVs" class="room-input" list="chPlayers" '
              'autocomplete="off" placeholder="Anyone"></label>'
            + "</div><div class=\"ex-row\">"
            + '<label class="ex-f"><span id="chMinLabel">Min balls</span><input id="chMin" class="room-input" type="number" min="0" '
              'step="1" placeholder="60 for players"></label>'
            + field("How many", f'<input id="chTop" class="room-input" type="number" min="1" max="{TOP_MAX}" placeholder="{TOP}">')
            + field("Your title", '<input id="chTitleIn" class="room-input" maxlength="80" placeholder="Written for you">')
            + "</div></details></div>")


def team_colours(index: dict) -> dict:
    from web.crests import COLOURS, franchise_code
    return {t: COLOURS[franchise_code(t)] for t in index["teams"] if franchise_code(t) in COLOURS}


def page_body(a) -> str:
    index, cols = E.read()
    idx_url = "/static/almanack/explorer.json?v=" + hashlib.sha256(E.INDEX.read_text().encode()).hexdigest()[:10]
    data_url = "/static/almanack/explorer.bin.gz?v=" + hashlib.sha256(E.DATA.read_bytes()).hexdigest()[:10]
    start = url(EXAMPLES[0][2]).split("?", 1)[1]
    intro = para("Draw any chart from every ball bowled in the IPL since 2008: a player's runs season by season, "
                 "how a bowler takes his wickets, which phase each franchise scores in, strike rate against "
                 "average, or every franchise's results at home and away. Pick what to measure, what to show it by, and the chart type; add up to eight players "
                 "to follow.",
                 "Everything is worked out in this page from the same archive as the stats explorer, so nothing is "
                 "waiting on a server. The chart lives in the address: copy the link and anyone opens the same "
                 "chart, or share it as an image.")
    out = ('<p id="chStatus" class="ex-count" aria-live="polite"></p>'
           '<div id="chNote" class="ch-note hide" role="status"></div>'
           '<div class="ch-card"><h3 id="chTitleOut" class="ch-title"></h3><p id="chSub" class="ch-sub"></p>'
           '<div id="chFigWrap" class="ch-fig-wrap"><div id="chFig" class="ch-fig"></div>'
           '<div id="chTip" class="ch-tip hide" role="tooltip"></div></div>'
           '<div id="chActions" class="actions ch-actions hide">'
           '<button type="button" class="act lead" id="chShare">Share as image</button>'
           '<button type="button" class="act" id="chCopy">Copy link</button>'
           '<a class="act" id="chExplore" href="/almanack/explorer">Open in the explorer</a></div>'
           '<details class="ch-numbers"><summary>The numbers</summary><div id="chTable" class="hx-scroll"></div></details></div>')
    box = (f'<div id="chBox" class="ex-box ch-box" data-index="{idx_url}" data-data="{data_url}" data-start="?{esc(start)}">'
           f"{form()}{out}</div>"
           f'<script type="application/json" id="chTeamColours">{json.dumps(team_colours(index), sort_keys=True)}</script>')
    examples = "".join(example(index, cols, t, s, spec) for t, s, spec in EXAMPLES)
    rules = para(
        "A chart only draws what the numbers can honestly say. A pie, or a stack of bars, shows the parts of a "
        "whole, so it is only offered for a total that adds up, like runs, balls, wickets or sixes, and never "
        "for a strike rate or an average; it has at most eight parts, and anything past seven is folded into "
        "Other. A line needs an order along the bottom: seasons, batting positions, phases, innings or stages. "
        "A split is shown by colour, so it is only offered for things a colour can name, and a franchise "
        "always wears its own colours. A heatmap names its columns in words instead, so it is the one way to "
        "split a rate like economy two ways (a cell is shaded only from 30 balls, so a handful cannot set its colours); a dot strip shows every player along one measure; a line can "
        "be a running total. Bars, strips and scatters carry the league's own figure as a dashed line: for a "
        "rate, worked out from every ball the chart covers (not an average of averages), and for a count, the "
        "average group.",
        "The counting is the explorer's: a ball faced is any ball that was not a wide; a bowler is charged runs "
        "off the bat, wides and no-balls, never byes or leg-byes, and credited only the wickets that are the "
        "bowler's own; super overs are left out. A player needs 60 balls to appear when the chart is by player, "
        "unless you set another floor.",
        "Team results count whole matches instead of balls: played, won, lost, no result, and the win "
        "percentage of the matches with a result. A match level after twenty overs counts as won or lost by "
        "its super over, as the league table counts it, and as tied too. A team is at home on a ground where "
        "it played more league matches that season than any other team, so a second home "
        "like Dharamsala, or a season moved like Rajasthan's to Ahmedabad in 2010, counts. Grounds outside "
        "India are never home, and 2009, 2020, 2021 and 2022, played away from the teams' own grounds, "
        "are neutral throughout.")
    return (section("Draw a chart", intro + box) + section("Worked examples", examples)
            + section("How a chart is drawn", rules)
            + '    <p class="hx-pager actions"><a class="go ghost" href="/almanack">The Almanack</a></p>\n'
            + '    <script src="/static/explorer.js"></script>\n    <script src="/static/statcard.js"></script>\n'
            + '    <script src="/static/charts.js"></script>\n')


def preview(index: dict, cols: dict, w: int = 240, h: int = 86) -> str:
    """[A384] The hub's Charts tile: the first worked example as a small line chart, drawn from
    `model`, so the tile shows the chart the builder opens on."""
    title, _s, spec = EXAMPLES[0]
    got = model(spec, index, cols)
    top = max(v for _n, vals in got["series"] for v in vals if v is not None) or 1
    n = len(got["cats"])
    x = lambda i: round(4 + i * (w - 8) / max(1, n - 1), 1)  # noqa: E731
    y = lambda v: round(h - 4 - v / top * (h - 8), 1)  # noqa: E731
    lines = "".join(
        f'<polyline fill="none" stroke="{PALETTE[i]}" stroke-width="2" stroke-linejoin="round" '
        f'points="{" ".join(f"{x(j)},{y(v)}" for j, v in enumerate(vals) if v is not None)}"/>'
        for i, (_n, vals) in enumerate(got["series"]))
    keys = "".join(f'<span><i style="background:{PALETTE[i]}"></i>{esc(n)}</span>' for i, (n, _v) in enumerate(got["series"]))
    return (f'<div class="al-pv"><em>{esc(title)}</em><svg class="al-pv-chart" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{esc(title)}">{lines}</svg><div class="al-pv-keys">{keys}</div></div>')
