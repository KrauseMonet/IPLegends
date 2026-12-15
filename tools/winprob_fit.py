"""Fit the win-probability models the match charts draw [A387].

    uv run python -m tools.winprob_fit            # fit on every match, write game/winprob_params.json
    uv run python -m tools.winprob_fit --holdout  # fit on half the matches, report on the other half
    uv run python -m tools.winprob_fit --check    # exit 1 if the committed parameters are stale

Two logistic models, fitted on every real IPL match since 2008 in the frozen match file
(`tools.snapshot_matches`), so no database is read. Both read a situation only, never who is
playing: "a side in this position, in this season, wins this often" (A387 says why).

THE PROJECTION. What a side can still be expected to add from a state is the engine's own
chain over the state model (`etl.impact.Costs.remaining`, A160): expected runs off the bat from
this ball with these wickets down, worked backwards to the end of the innings, plus the archive's
extras per legal ball. It is a league-wide figure, so it is scaled by the season's own level: a
season's mean full-length first-innings total over the mean of every season (`scale`). 180 was a
big total in 2009 and an ordinary one in 2025, and a model without this reads every recent match
as a run-fest.

THE CHASE: logit P(chase wins) = a + b * surplus / sqrt(balls left + 1) + c * surplus / (balls left
+ 1), surplus being the projected runs still to come less the runs needed. Balls left are the
chase's own (a rain-reduced chase reads the state with that many balls to go, A5).

THE FIRST INNINGS: logit P(side batting first wins) = a + b * d + c * d * (balls bowled / 120),
d being the projected total less the season's mean first-innings total. The slope grows through
the innings because a projection made at the start is mostly guesswork.

FITTED ON matches that went the distance: a result by runs or wickets (no ties, no results, no
DLS) with both innings scheduled for twenty overs. Every legal ball is a row, and so is the start
of each innings. Newton's method on the log loss, in plain Python (no numpy here).
"""

from __future__ import annotations

import json
import math
import pathlib
import sys
import zlib

from tools import snapshot_matches

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATH = ROOT / "game" / "winprob_params.json"
BALLS = 120


def states(doc: dict, table: list[list[float]], extras: float, scale: dict, par: dict, keep=lambda m: True):
    """(first-innings rows, chase rows): each (features, label) from every match fit to use."""
    first, chase = [], []
    for m in doc["matches"]:
        main = [i for i in m["inns"] if not i["so"]]
        if (m["result"] not in ("runs", "wickets") or m["by"] == "dls" or len(main) != 2
                or main[0]["sb"] != BALLS or main[1]["sb"] != BALLS or not keep(m)):
            continue
        y = m["year"]
        won_first = 1 if m["winner"] == main[0]["fs"] else 0
        total = sum(b[4] + b[5] + b[6] + b[7] + b[8] + b[9] for b in main[0]["b"])
        target = (m.get("target") or {}).get("runs") or total + 1
        for n, inn in enumerate(main):
            runs = wkts = legal = 0
            rows = [(0, 0, 0)]
            for b in inn["b"]:
                runs += b[4] + b[5] + b[6] + b[7] + b[8] + b[9]
                legal += b[5] == 0 and b[6] == 0
                wkts += b[11] >= 0 and doc["kinds"][b[11]] != "retired hurt"
                rows.append((legal, min(wkts, 10), runs))
            for t, w, r in rows:
                if t > BALLS or w >= 10 and n == 1:
                    continue
                if n == 0:
                    first.append((first_features(table, extras, scale[y], par[y], t, w, r), won_first))
                elif r < target:
                    chase.append((chase_features(table, extras, scale[y], BALLS - t, w, target - r), 1 - won_first))
    return first, chase


def ahead(table, extras, scale, balls_left, w):
    """Runs a side can be expected to add with `balls_left` to go and `w` down, in its season."""
    if w >= 10 or balls_left <= 0:
        return 0.0
    t = BALLS - min(balls_left, BALLS)
    return scale * (table[t][w] + extras * balls_left)


def first_features(table, extras, scale, par, t, w, r):
    d = r + ahead(table, extras, scale, BALLS - t, w) - par
    return (1.0, d / 10, d / 10 * t / BALLS)


def chase_features(table, extras, scale, balls_left, w, need):
    s = ahead(table, extras, scale, balls_left, w) - need
    return (1.0, s / math.sqrt(balls_left + 1), s / (balls_left + 1))


def fit(rows: list, iters: int = 25) -> list[float]:
    """Logistic regression by Newton's method; a small ridge keeps a flat start well behaved."""
    k = len(rows[0][0])
    beta = [0.0] * k
    for _ in range(iters):
        g = [0.0] * k
        h = [[1e-6 if i == j else 0.0 for j in range(k)] for i in range(k)]
        for x, y in rows:
            z = sum(bi * xi for bi, xi in zip(beta, x))
            p = 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))
            for i in range(k):
                g[i] += (y - p) * x[i]
                for j in range(k):
                    h[i][j] += p * (1 - p) * x[i] * x[j]
        step = solve(h, g)
        beta = [b + s for b, s in zip(beta, step)]
        if max(abs(s) for s in step) < 1e-10:
            break
    return beta


def solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def prob(beta, x) -> float:
    z = sum(bi * xi for bi, xi in zip(beta, x))
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def report(beta, rows) -> dict:
    """Log loss, and observed against predicted in ten bands of predicted probability."""
    loss, bands = 0.0, [[0, 0.0, 0] for _ in range(10)]
    for x, y in rows:
        p = min(max(prob(beta, x), 1e-9), 1 - 1e-9)
        loss -= y * math.log(p) + (1 - y) * math.log(1 - p)
        b = bands[min(int(p * 10), 9)]
        b[0] += 1
        b[1] += p
        b[2] += y
    return {"log_loss": round(loss / len(rows), 4), "rows": len(rows),
            "bands": [[n, round(sp / n, 3), round(sy / n, 3)] for n, sp, sy in bands if n]}


def inputs(doc: dict) -> tuple[list, float, dict, dict]:
    """The engine's remaining-runs table, extras a legal ball, and each season's scale and par."""
    from etl.impact import Costs
    from tools import snapshot_deck
    model = snapshot_deck.model_from(snapshot_deck.read_document())
    table = [[round(v, 4) for v in row] for row in Costs(model.grid).remaining]
    totals: dict[int, list[int]] = {}
    extra = legal = 0
    for m in doc["matches"]:
        main = [i for i in m["inns"] if not i["so"]]
        for n, inn in enumerate(main):
            if inn["sb"] != BALLS:
                continue
            for b in inn["b"]:
                extra += b[5] + b[6] + b[7] + b[8] + b[9]
                legal += b[5] == 0 and b[6] == 0
            if n == 0:
                totals.setdefault(m["year"], []).append(sum(b[4] + b[5] + b[6] + b[7] + b[8] + b[9] for b in inn["b"]))
    mean = sum(sum(v) for v in totals.values()) / sum(len(v) for v in totals.values())
    par = {y: round(sum(v) / len(v), 2) for y, v in sorted(totals.items())}
    scale = {y: round(p / mean, 4) for y, p in par.items()}
    return table, round(extra / legal, 4), scale, par


def build() -> dict:
    doc = snapshot_matches.read()
    table, extras, scale, par = inputs(doc)
    first, chase = states(doc, table, extras, scale, par)
    bf, bc = fit(first), fit(chase)
    # Held out: fitted on the matches with an even archive id, judged on the odd ones.
    even = lambda m: int(m["id"]) % 2 == 0  # noqa: E731
    f_in, c_in = states(doc, table, extras, scale, par, even)
    f_out, c_out = states(doc, table, extras, scale, par, lambda m: not even(m))
    hf, hc = fit(f_in), fit(c_in)
    return {"version": 1, "balls": BALLS, "extras": extras, "scale": {str(k): v for k, v in scale.items()},
            "par": {str(k): v for k, v in par.items()}, "first": [round(b, 6) for b in bf],
            "chase": [round(b, 6) for b in bc], "table": table,
            "holdout": {"first": report(hf, f_out), "chase": report(hc, c_out)}}


def encode(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n"


def main(argv) -> int:
    doc = build()
    text = encode(doc)
    if "--check" in argv:
        same = PATH.exists() and PATH.read_text() == text
        print("win probability parameters current" if same else "win probability parameters STALE (run tools.winprob_fit)")
        return 0 if same else 1
    if "--holdout" in argv:
        print(json.dumps(doc["holdout"], indent=1))
        return 0
    PATH.write_text(text)
    print(f"wrote {PATH.name}: first {doc['first']}, chase {doc['chase']}, {len(text) // 1024} kB")
    print(json.dumps(doc["holdout"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
