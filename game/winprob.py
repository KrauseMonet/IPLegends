"""Win probability, ball by ball, for a real match [A387].

How likely the side batting first was to win after every delivery, from two logistic models
fitted on every real IPL match since 2008 (`tools.winprob_fit`, parameters frozen in
`game/winprob_params.json`). The models read the situation only -- score, balls left, wickets
down, the target and the season's scoring level -- never who is playing, so a value reads "an
average side in this position, in this season, wins this often". The ratings come from the same
seasons as these matches, so using them would count each result partly twice.

The first innings and the chase are two models, so the line can step at the innings break: by
2.5 points on average and 4.5 at most across every full match (measured when the models were
fitted). The chart draws the break.

A rain-reduced innings reads its states with the balls it had to go; the chase reads the archive's
own target (A386), so a revised target is the real one. A first innings of unknown length (A17)
has no line at all.

Pure: no database, no deck; the parameters file is read once.
"""

from __future__ import annotations

import json
import math
import pathlib
from functools import cache

from game.real_match import (BOWLER, BYES, KIND, LEGBYES, NOBALLS, OVER, PENALTY, RUNS, STRIKER, WIDES, Doc,
                             NOT_OUT)

PATH = pathlib.Path(__file__).resolve().parent / "winprob_params.json"
SWINGS = 3          # the overs that moved the match most, named under the chart


@cache
def params() -> dict | None:
    try:
        p = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return None
    return p if p.get("version") == 1 else None


def _sig(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def ahead(p: dict, year: int, balls_left: int, wickets: int) -> float:
    """Runs a side can be expected to add with `balls_left` to go and `wickets` down."""
    if wickets >= 10 or balls_left <= 0:
        return 0.0
    t = p["balls"] - min(balls_left, p["balls"])
    return p["scale"][str(year)] * (p["table"][t][wickets] + p["extras"] * balls_left)


def first_innings(p: dict, year: int, scheduled: int, legal: int, wickets: int, runs: int) -> float:
    """P(the side batting first wins), during its own innings."""
    par = p["par"][str(year)] * scheduled / p["balls"]
    d = runs + ahead(p, year, scheduled - legal, wickets) - par
    a, b, c = p["first"]
    return _sig(a + b * d / 10 + c * d / 10 * legal / scheduled)


def chase(p: dict, year: int, balls_left: int, wickets: int, need: int) -> float:
    """P(the chasing side wins), with `need` runs still wanted."""
    if need <= 0:
        return 1.0
    if balls_left <= 0 or wickets >= 10:
        return 0.5 if need == 1 else 0.0          # one short at the end is a tie
    s = ahead(p, year, balls_left, wickets) - need
    a, b, c = p["chase"]
    return _sig(a + b * s / math.sqrt(balls_left + 1) + c * s / (balls_left + 1))


def series(doc: Doc, match_id: str) -> dict | None:
    """Every delivery's win probability for the side batting first, the overs that swung it,
    and how it ended. None when there is nothing to draw (no parameters, an innings of unknown
    length, a match abandoned before a ball)."""
    p = params()
    m = doc.matches[match_id]
    main = [i for i in m["inns"] if not i["so"]]
    if p is None or not main or str(m["year"]) not in p["par"] or main[0].get("sb") is None:
        return None
    year = m["year"]
    first_runs = sum(b[RUNS] + b[WIDES] + b[NOBALLS] + b[BYES] + b[LEGBYES] + b[PENALTY] for b in main[0]["b"])
    target = m.get("target") or ({"runs": first_runs + 1, "balls": main[1].get("sb") or p["balls"]}
                                 if len(main) == 2 else None)
    points = [{"x": 0.0, "p": round(first_innings(p, year, main[0]["sb"], 0, 0, 0), 4), "inn": 0}]
    overs: list[dict] = []
    for n, inn in enumerate(main):
        if n == 1 and (target is None or not target.get("balls")):
            break
        pids = inn["p"]
        runs = wkts = legal = 0
        if n == 1:          # the chase before its first ball: where the line steps at the break
            points.append({"x": 20.0, "p": round(1 - chase(p, year, target["balls"], 0, target["runs"]), 4), "inn": 1})
        over_start = points[-1]["p"]
        for i, b in enumerate(inn["b"]):
            runs += b[RUNS] + b[WIDES] + b[NOBALLS] + b[BYES] + b[LEGBYES] + b[PENALTY]
            legal += b[WIDES] == 0 and b[NOBALLS] == 0
            if b[KIND] >= 0 and doc.kinds[b[KIND]] not in NOT_OUT:
                wkts += 1
            if n == 0:
                v = first_innings(p, year, inn["sb"], min(legal, inn["sb"]), min(wkts, 10), runs)
            else:
                v = 1 - chase(p, year, target["balls"] - legal, min(wkts, 10), target["runs"] - runs)
            balls_in_over = sum(1 for x in inn["b"][:i + 1] if x[OVER] == b[OVER] and x[WIDES] == 0 and x[NOBALLS] == 0)
            points.append({"x": round(20 * n + b[OVER] + min(balls_in_over, 6) / 6, 4), "p": round(v, 4), "inn": n})
            last = i + 1 == len(inn["b"]) or inn["b"][i + 1][OVER] != b[OVER]
            if last:
                ov = [x for x in inn["b"] if x[OVER] == b[OVER]]
                scorer: dict[int, int] = {}
                for x in ov:
                    scorer[x[STRIKER]] = scorer.get(x[STRIKER], 0) + x[RUNS]
                top = max(scorer.items(), key=lambda kv: kv[1])
                overs.append({"inn": n, "over": b[OVER] + 1, "fs": inn["fs"], "from": over_start, "to": round(v, 4),
                              "runs": sum(x[RUNS] + x[WIDES] + x[NOBALLS] + x[BYES] + x[LEGBYES] + x[PENALTY] for x in ov),
                              "wickets": sum(1 for x in ov if x[KIND] >= 0 and doc.kinds[x[KIND]] not in NOT_OUT),
                              "bowler": doc.people.get(pids[b[BOWLER]], pids[b[BOWLER]]),
                              "batter": doc.people.get(pids[top[0]], pids[top[0]]), "batter_runs": top[1]})
                over_start = round(v, 4)
    # The last ball is the result, whatever the models make of it: a chase can stop short of ten
    # wickets when a batter cannot bat (392197 ended at 95 for 9), which no state shows.
    if m["result"] in ("runs", "wickets") and len(main) == 2 and points[-1]["inn"] == 1:
        points[-1]["p"] = 1.0 if m["winner"] == main[0]["fs"] else 0.0
        if overs:
            overs[-1]["to"] = points[-1]["p"]
    swings = sorted(overs, key=lambda o: -abs(o["to"] - o["from"]))[:SWINGS]
    return {"first_fs": main[0]["fs"], "points": points, "swings": swings,
            "low": _lowest(points, m, main), "target": target}


def _lowest(points: list[dict], m: dict, main: list[dict]) -> dict | None:
    """The winner's lowest chance during the match, for "came back from X%"."""
    if not m.get("winner") or not points:
        return None
    first_won = m["winner"] == main[0]["fs"]
    low = min(points, key=lambda q: q["p"] if first_won else 1 - q["p"])
    return {"fs": m["winner"], "p": round(low["p"] if first_won else 1 - low["p"], 4), "x": low["x"]}
