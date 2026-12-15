"""The four charts ESPNcricinfo shows for a match, from a real match's balls [A386].

    worm         each side's running total, over by over, with every wicket where it fell
    manhattan    the runs in each over, side by side, with the wickets that fell in it
    run rate     each side's runs an over so far, and the rate a chasing side then needed
    partnerships every stand, its runs and balls, and what each batter and the extras made of it

Worked out on the server from the same ball rows `game.real_match` rebuilds a match from, by
the project's counting rules: a legal ball is neither a wide nor a no-ball; a batter's runs are
runs off the bat and his balls every ball that was not a wide (A22); a wicket is any dismissal
but retired hurt; a partnership is every ball the same two batters were together, extras
included (A316's rule, so the match's stands agree with the records page). Unlike the
scoreboard's over log, an over the innings ended partway through IS counted: a chart of a match
ends where the match did.

The rate a chasing side needed is the archive's own target (`innings.target`, A386), so a
rain-revised or DLS target is the real one, over the balls the chase was scheduled for. With no
target (a no result before the chase, or a target the archive does not record) there is no line.

Pure: no database, no deck.
"""

from __future__ import annotations

from game.real_match import (BOWLER, BYES, KIND, LEGBYES, NOBALLS, NON_STRIKER, OUT, OVER, PENALTY, RUNS,
                             STRIKER, WIDES, Doc, NOT_OUT)


def _overs(balls: int) -> str:
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def innings(doc: Doc, raw: dict) -> dict:
    pids = raw["p"]
    name = lambda i: doc.people.get(pids[i], pids[i])
    runs = wkts = legal = 0
    overs: list[dict] = []
    wickets: list[dict] = []
    stands: list[dict] = []
    arrived: list[int] = []
    stand = None
    for b in raw["b"]:
        for who in (b[STRIKER], b[NON_STRIKER]):
            if who not in arrived:
                arrived.append(who)
        if not overs or overs[-1]["over"] != b[OVER] + 1:
            overs.append({"over": b[OVER] + 1, "runs": 0, "wickets": 0, "balls": 0, "bowler": name(b[BOWLER]),
                          "falls": []})
        o = overs[-1]
        pair = {b[STRIKER], b[NON_STRIKER]}
        if stand is None or {stand["a"], stand["b"]} != pair:
            if stand is not None and stand["end"] == "unbroken":
                stand["end"] = "retired"            # the same wicket, a new pair: a retirement (A316)
            first, second = sorted(pair, key=arrived.index)
            stand = {"wicket": wkts + 1, "a": first, "b": second, "runs": 0, "balls": 0,
                     "a_runs": 0, "a_balls": 0, "b_runs": 0, "b_balls": 0, "extras": 0, "end": "unbroken"}
            stands.append(stand)
        total = b[RUNS] + b[WIDES] + b[NOBALLS] + b[BYES] + b[LEGBYES] + b[PENALTY]
        is_legal = b[WIDES] == 0 and b[NOBALLS] == 0
        runs += total
        legal += is_legal
        o["runs"] += total
        o["balls"] += is_legal
        stand["runs"] += total
        stand["balls"] += is_legal
        stand["extras"] += total - b[RUNS]
        side = "a" if b[STRIKER] == stand["a"] else "b"
        stand[side + "_runs"] += b[RUNS]
        stand[side + "_balls"] += b[WIDES] == 0
        kind = doc.kinds[b[KIND]] if b[KIND] >= 0 else None
        if kind is not None and kind not in NOT_OUT:
            wkts += 1
            o["wickets"] += 1
            gone = b[OUT]
            # Where on the over axis it fell: the over it fell in, plus the legal balls of that
            # over bowled by then, so a wicket in an over the umpire miscounted (A14) stays in it.
            fall = {"n": wkts, "runs": runs, "balls": legal, "over": _overs(legal), "who": name(gone),
                    "x": round(o["over"] - 1 + min(o["balls"], 6) / 6, 4),
                    "how": kind, "bowler": name(b[BOWLER]) if kind not in {"run out", "retired out",
                                                                          "obstructing the field"} else None}
            wickets.append(fall)
            o["falls"].append(wkts)
            stand["end"] = "wicket"
            stand["out"] = name(gone)
    cum_r = cum_w = cum_b = 0
    for o in overs:
        cum_r += o["runs"]
        cum_w += o["wickets"]
        cum_b += o["balls"]
        o["total"], o["down"], o["legal"] = cum_r, cum_w, cum_b
    # The worm's x for the end of each over: a whole over at its number, the over an innings
    # ended in at the balls of it bowled.
    for i, o in enumerate(overs):
        o["x"] = o["over"] if i + 1 < len(overs) or o["balls"] >= 6 else round(o["over"] - 1 + o["balls"] / 6, 4)
    for s in stands:
        s["a"], s["b"] = name(s["a"]), name(s["b"])
    return {"fs": raw["fs"], "scheduled": raw.get("sb"), "runs": runs, "wickets": wkts, "balls": legal,
            "overs": overs, "wickets_fell": wickets, "partnerships": stands}


def charts(doc: Doc, match_id: str) -> dict:
    """Both main innings' charts (super overs are the result's, not the match's run of play)."""
    m = doc.matches[match_id]
    main = [i for i in m["inns"] if not i["so"]]
    out = {"innings": [innings(doc, raw) for raw in main], "target": None}
    t = m.get("target")
    if t and len(main) == 2:
        out["target"] = {"runs": t["runs"], "balls": t.get("balls") or main[1].get("sb")}
    return out


def required_rate(target: dict, total: int, legal: int) -> float | None:
    """Runs an over still needed after `legal` balls of a chase on `total`; None once it is won
    or no balls are left."""
    need, left = target["runs"] - total, (target["balls"] or 0) - legal
    if need <= 0 or left <= 0:
        return None
    return 6 * need / left
