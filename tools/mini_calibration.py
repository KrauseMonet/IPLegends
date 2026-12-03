"""Measure the 2027 mini auction's computer market against the real 2024 and 2026 minis.

    uv run python -m tools.mini_calibration [--seeds 20] [NAME=VALUE ...]
    uv run python -m tools.mini_calibration --moves stars [--humans 2] [--passive]   # [A351]

Plays the mini auction with no human `--seeds` times from the committed preset and prints
what the constants in `game.auction`'s mini section are tuned against [A297]: the share of
the purses spent, the top prices, how many players went for Rs 10 cr and Rs 5 cr or more,
the share of debutants bought, and the share bought by age. NAME=VALUE overrides a constant
for one run (e.g. `AGE_FACTOR=0.75`). Database-free.

[A351] `--moves` first applies a policy of pre-auction moves (A348's rules, `game.premoves`)
for `--humans` franchises -- a different set each seed, so every franchise takes a turn --
and then plays the auction on the preset they leave:

    none      no moves (the baseline)
    stars     each releases its two highest-paid players
    everyone  each releases its whole squad
    resign    each re-signs every 2026 release that still fits, dearest first
    sell      each sells its highest-paid player it can to the next for his salary
    mixed     each picks one of the above at random, then may sell

`--passive` makes the first of them a person who bids on nothing and takes the fill round's
best option: the shape that strands a squad if anything can. Every run also counts the
teams left without a legal twelve, and what each released player fetched against his
salary.
"""
from __future__ import annotations

import argparse
import random
import statistics
from collections import defaultdict

from game import auction as au
from game import premoves as pm
from tools.snapshot_mini import load_preset

AGE_BINS = ((26, "<26"), (30, "26-30"), (33, "30-33"), (36, "33-36"), (200, "36+"))
POLICIES = ("none", "stars", "everyone", "resign", "sell", "mixed")


def movers(preset, humans: int, seed: int) -> list[str]:
    """`humans` franchises, a different run of them each seed."""
    shorts = sorted(preset.purse)
    return [shorts[(seed * humans + i) % len(shorts)] for i in range(humans)]


def _resign_all(preset, short: str, release: tuple = ()) -> pm.Retention:
    chosen: list[str] = []
    for c, _ in sorted(preset.released.get(short, []), key=lambda cp: -cp[1]):
        r = pm.Retention(short, release, tuple(chosen + [c.person_id]))
        if not pm.retention_errors(preset, r):
            chosen.append(c.person_id)
    return pm.Retention(short, release, tuple(chosen))


def _sell(preset, a: str, b: str) -> pm.Trade | None:
    for c in sorted(preset.squads[a], key=lambda c: -preset.salary.get(c.person_id, 0)):
        t = pm.Trade(a, b, c.person_id)
        if not pm.trade_errors(preset, t):
            return t
    return None


def policy_moves(preset, policy: str, shorts: list[str], seed: int):
    """(the adjusted preset, the people released by a policy): trades first, then
    retentions, exactly as a room plays them."""
    rng = random.Random(f"{seed}:moves")
    plan = {s: (policy if policy != "mixed" else rng.choice(POLICIES[:5])) for s in shorts}
    current = preset
    arrived: set[str] = set()
    if len(shorts) >= 2:
        for i, a in enumerate(shorts):
            if plan[a] == "sell" or (policy == "mixed" and rng.random() < 0.5):
                t = _sell(current, a, shorts[(i + 1) % len(shorts)])
                if t is not None and t.give not in arrived:
                    current = pm.apply_trade(current, t, frozenset(arrived))
                    arrived.add(t.give)
    released: list[str] = []
    for s in shorts:
        squad = sorted(current.squads[s], key=lambda c: -current.salary.get(c.person_id, 0))
        if plan[s] == "stars":
            r = pm.Retention(s, tuple(c.person_id for c in squad[:2]))
        elif plan[s] == "everyone":
            r = pm.Retention(s, tuple(c.person_id for c in squad))
        elif plan[s] == "resign":
            r = _resign_all(current, s)
        else:
            continue
        current = pm.apply_retention(current, r)
        released += list(r.release)
    return current, released


def measure(preset, seeds: int, policy: str = "none", humans: int = 2,
            passive: bool = False) -> dict:
    out = defaultdict(list)
    ages = defaultdict(lambda: [0, 0])
    ratio, unsold_rel = [], 0
    for seed in range(seeds):
        shorts = movers(preset, humans, seed)
        p, released = (policy_moves(preset, policy, shorts, seed) if policy != "none"
                       else (preset, []))
        tot = sum(p.purse.values())
        a = (au.run_mini_auction(p, seed, shorts[0], au.Human()) if passive
             else au.run_mini_auction(p, seed))
        paid = sorted((s.price for s in a.sales if s.winner is not None and s.round != "fill"), reverse=True)
        bought = {s.lot.card.person_id for s in a.sales if s.winner is not None}
        out["spent"].append(sum(s.price for s in a.sales if s.winner is not None) / tot)
        out["top"].append(paid[0] if paid else 0)
        out["over10"].append(sum(x >= 1000 for x in paid))
        out["over5"].append(sum(x >= 500 for x in paid))
        out["fills"].append(a.fills)
        out["stranded"].append(len(a.stranded))
        out["illegal"].append(sum(not au.twelve_feasible(t.squad, 0) for t in a.teams))
        out["broke"].append(sum(t.purse < 0 for t in a.teams))
        out["short18"].append(sum(len(t.squad) < au.MINI_SQUAD_MIN for t in a.teams))
        debut = [l for l in a.lots if l.card.person_id in p.debutants]
        out["debut"].append(sum(l.card.person_id in bought for l in debut) / max(1, len(debut)))
        price_of = {s.lot.card.person_id: s.price for s in a.sales
                    if s.winner is not None and s.round != "fill"}
        for pid in released:
            pay = preset.salary.get(pid, 0)
            if pid in price_of and pay:
                ratio.append(price_of[pid] / pay)
            elif pid not in price_of:
                unsold_rel += 1
        for lot in a.lots:
            age = p.ages.get(lot.card.person_id)
            if age is not None:
                label = next(lbl for hi, lbl in AGE_BINS if age < hi)
                ages[label][0] += 1
                ages[label][1] += lot.card.person_id in bought
    res = {k: statistics.fmean(v) for k, v in out.items()}
    for k in ("stranded", "illegal", "broke", "short18"):
        res[k + "_max"] = max(out[k])
    res["top_max"] = max(out["top"])
    res["ages"] = {lbl: ages[lbl][1] / ages[lbl][0] for _, lbl in AGE_BINS if ages[lbl][0]}
    res["released"] = len(ratio) + unsold_rel
    res["ratio"] = statistics.median(ratio) if ratio else None
    res["unsold_rel"] = unsold_rel
    return res


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--moves", choices=POLICIES, default="none")
    ap.add_argument("--humans", type=int, default=2)
    ap.add_argument("--passive", action="store_true")
    ap.add_argument("set", nargs="*")
    a = ap.parse_args(argv)
    for kv in a.set:
        name, value = kv.split("=", 1)
        setattr(au, name, eval(value))       # a developer's own constant, not user input
    r = measure(load_preset(), a.seeds, a.moves, a.humans, a.passive)
    print(f"[{a.moves}{' passive' if a.passive else ''}] spent {r['spent']:.0%} of the purses; "
          f"top Rs {r['top'] / 100:.1f} cr (max {r['top_max'] / 100:.1f}); "
          f"Rs 10 cr+ {r['over10']:.1f}, Rs 5 cr+ {r['over5']:.1f}; debutants bought {r['debut']:.0%}; "
          f"fills {r['fills']:.1f}")
    print(f"  stranded {r['stranded']:.2f} (max {r['stranded_max']}), no legal twelve "
          f"{r['illegal']:.2f} (max {r['illegal_max']}), purse below zero {r['broke_max']}, "
          f"under 18 {r['short18_max']}")
    if r["released"]:
        print(f"  released players {r['released']}: median price / salary "
              f"{r['ratio'] if r['ratio'] is None else round(r['ratio'], 2)}, unsold {r['unsold_rel']}")
    print("bought by age: " + ", ".join(f"{k} {v:.0%}" for k, v in r["ages"].items()))
    print("real minis:   spent ~87%; top Rs 24.75-25.2 cr; Rs 10 cr+ 5-6, Rs 5 cr+ 13-19; debutants 11-17%;")
    print("              by age <26 47%, 26-30 31%, 30-33 35%, 33-36 29%, 36+ 19%")


if __name__ == "__main__":
    main()
