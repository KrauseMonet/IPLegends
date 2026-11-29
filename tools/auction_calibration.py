"""Tune the auction's computer bidders against measured targets, not by feel. [A136]

    uv run python -m tools.auction_calibration --trials 200
    uv run python -m tools.auction_calibration --trials 200 --sweep

Reads the committed deck snapshot (A107), so it needs no database. Nothing here is
imported by the app.

What a good setting has to do, in order of importance:
  1. every team finishes with eighteen and a legal twelve -- 100%, not "nearly";
  2. the fill round is a net, almost never used;
  3. purses are spent (a team leaving ₹40 cr on the table is a bidder that is too timid);
  4. price follows quality (rank correlation of rating against price), with a spread --
     a handful of expensive stars, most players cheap.
"""

from __future__ import annotations

import argparse
import random
import statistics
import time
from collections import Counter

import game.auction as au
from etl.feasibility import order_errors
from tools import snapshot_deck


class Passive(au.Human):
    """Never bids; everything arrives through the fill round. The hardest test of the
    net, since a whole squad of eighteen has to come out of it."""


class Greedy(au.Human):
    """Bids everything it has on stars until it cannot. Tests the purse reserve rule."""

    def ceiling(self, auction, team, lot, round_no):
        return team.max_bid() if (lot.card.display or 0) >= 85 else 0


class Random(au.Human):
    """A careless human: interested in a random 40% of lots, at a random multiple."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)

    def ceiling(self, auction, team, lot, round_no):
        if self.rng.random() > 0.4:
            return 0
        return int(lot.base * self.rng.uniform(1, 12))


def _spearman(xs: list[float], ys: list[float]) -> float:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else 0.0


def measure(deck, trials: int, seed: int, policy: str = "none", mega: bool = False,
            economy: "au.Economy | None" = None) -> dict:
    stranded = illegal = fills = fill_auctions = unsold = outside = 0
    spend, tops, medians, at_base, corr, spread, secs = [], [], [], [], [], [], []
    top_share, human_spend, human_legal, top_of_purse = [], [], 0, []
    kept, rtm_used, rtm_matched, cards_left = [], 0, 0, []
    for t in range(trials):
        s = seed * 1_000_003 + t
        human = {"none": None, "passive": Passive(), "greedy": Greedy(),
                 "random": Random(s)}[policy]
        start = time.perf_counter()
        a = au.run_auction(deck, s, human_short="KKR" if human else None, human=human,
                           mega=mega, economy=economy)
        kept.extend(t.retained for t in a.teams)
        cards_left.extend(t.rtm for t in a.teams)
        events = [x.rtm for x in a.sales if x.rtm]
        rtm_used += len(events)
        rtm_matched += sum(e.matched for e in events)
        secs.append(time.perf_counter() - start)

        stranded += len(a.stranded)
        fills += a.fills
        outside += a.outside_fills
        fill_auctions += a.fills > 0
        unsold += sum(1 for lot in a.unsold)
        strengths = []
        for team in a.teams:
            spend.append((team.budget - team.purse) / team.budget)
            arranged = a.twelve(team)
            if arranged is None or len(team.squad) != team.squad_size \
                    or order_errors(arranged[0], arranged[1], team.squad):
                illegal += 1
                continue
            strengths.append(statistics.mean(c.display for c in arranged[0] + [arranged[1]]))
            if team.human:
                human_legal += 1
                human_spend.append((team.budget - team.purse) / team.budget)
        if strengths:
            spread.append(max(strengths) - min(strengths))

        sold = [x for x in a.sales if x.winner is not None and x.round != "fill"]
        prices = sorted((x.price for x in sold), reverse=True)
        tops.append(prices[0])
        medians.append(statistics.median(prices))
        at_base.append(sum(x.price == x.lot.base for x in sold) / len(sold))
        corr.append(_spearman([x.lot.card.display for x in sold], [x.price for x in sold]))
        top_share.append(sum(prices[:10]) / sum(prices))
        top_of_purse.append(prices[0] / a.teams[0].budget)

    teams = trials * au.TEAMS
    return {
        "teams_stranded": f"{stranded}/{teams}",
        "illegal_twelves": f"{illegal}/{teams}",
        "fills_per_auction": round(fills / trials, 2),
        "outside_era_fills": outside,
        "auctions_with_fill": f"{fill_auctions}/{trials}",
        "unsold_per_auction": round(unsold / trials, 1),
        "spend_mean": f"{statistics.mean(spend):.0%}",
        "spend_p10": f"{sorted(spend)[len(spend) // 10]:.0%}",
        "top_price": au.crore(int(statistics.mean(tops))),
        "top_price_max": au.crore(max(tops)),
        "top_of_purse": f"{statistics.mean(top_of_purse):.0%}",
        "median_price": au.crore(int(statistics.mean(medians))),
        "sold_at_base": f"{statistics.mean(at_base):.0%}",
        "top10_share": f"{statistics.mean(top_share):.0%}",
        "rating_price_rho": round(statistics.mean(corr), 2),
        "strength_spread": round(statistics.mean(spread), 1),
        "ms_per_auction": round(1000 * statistics.mean(secs)),
        **({"retained_per_team": round(statistics.mean(kept), 2),
            "rtm_played_per_auction": round(rtm_used / trials, 1),
            "rtm_matched_share": f"{rtm_matched / max(1, rtm_used):.0%}",
            "rtm_cards_unused_per_team": round(statistics.mean(cards_left), 2)}
           if mega else {}),
        **({"human_legal": f"{human_legal}/{trials}",
            "human_spend": f"{statistics.mean(human_spend):.0%}" if human_spend else "-"}
           if policy != "none" else {}),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--trials", type=int, default=100)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--mega", action="store_true",
                        help="retentions and Right to Match (A138)")
    parser.add_argument("--economy", action="store_true",
                        help="[A334] every purse x squad x overseas combination a Pro room "
                             "could choose, in parallel")
    parser.add_argument("--purses", default="8000,10000,12000,15000")
    parser.add_argument("--squads", default="15,18,21,25")
    parser.add_argument("--overseas", default="4,5,6,7,8")
    # [A335] stage C, each list crossed with the economy grid: an era by its first season
    # (0 = all seasons), rival bidding in percent, the marquee in players
    parser.add_argument("--eras", default="0")
    parser.add_argument("--rivals", default="100")
    parser.add_argument("--marquees", default="12")
    parser.add_argument("--formats", default="open,mega")
    parser.add_argument("--set", action="append", default=[],
                        help="NAME=VALUE on game.auction, e.g. ECONOMY_PURSE_EXP=0.5")
    parser.add_argument("--sweep", action="store_true",
                        help="grid over the value curve (A, K) of the chosen format")
    args = parser.parse_args()
    _apply_sets(args.set)
    if args.economy:
        return economy_grid(args)
    deck = snapshot_deck.deck_from(snapshot_deck.read_document())

    if args.sweep:
        for a70 in (80, 110, 140, 180):
            for k in (0.08, 0.09, 0.10, 0.11):
                if args.mega:
                    au.MEGA_VALUE = (a70, k)
                else:
                    au.OPEN_VALUE = (a70, k)
                m = measure(deck, args.trials, args.seed, mega=args.mega)
                print(f"A={a70:>3} K={k:.2f}  " + "  ".join(
                    f"{key}={m[key]}" for key in ("teams_stranded", "fills_per_auction",
                                                  "spend_mean", "spend_p10", "top_price",
                                                  "median_price", "rating_price_rho")))
        return

    for policy in ("none", "passive", "greedy", "random"):
        print(f"\n== human: {policy}")
        for key, value in measure(deck, args.trials, args.seed, policy, args.mega).items():
            print(f"  {key:<20} {value}")


def _apply_sets(sets: list[str]) -> None:
    for item in sets:
        name, value = item.split("=", 1)
        setattr(au, name, type(getattr(au, name))(float(value)) if isinstance(getattr(au, name), float)
                else int(value))


ECONOMY_KEYS = ("teams_stranded", "illegal_twelves", "fills_per_auction", "outside_era_fills",
                "spend_mean",
                "spend_p10", "top_price", "top_of_purse", "median_price", "rating_price_rho",
                "strength_spread")


def _economy_cell(job):
    purse, squad, overseas, era, rival, marquee, mega, trials, seed, sets = job
    _apply_sets(sets)
    deck = snapshot_deck.deck_from(snapshot_deck.read_document())
    e = au.Economy.of(purse, squad, overseas, era=au.ERAS[era] if era else None,
                      rival=rival / 100, marquee=None if marquee == au.MARQUEE_SIZE else marquee)
    rows = {}
    for policy in ("none", "passive", "greedy", "random"):
        rows[policy] = measure(deck, trials, seed, policy, mega, economy=e)
    return job[:7], rows


def economy_grid(args) -> None:
    """[A334] Every combination, both formats, all four simulated humans. A combination is
    fit to offer only if no team is ever stranded or left without a legal twelve."""
    import multiprocessing as mp
    ints = lambda v: [int(x) for x in v.split(",")]
    jobs = [(p, s, o, era, rival, marquee, fmt == "mega", args.trials, args.seed, args.set)
            for fmt in args.formats.split(",")
            for p in ints(args.purses) for s in ints(args.squads) for o in ints(args.overseas)
            for era in ints(args.eras) for rival in ints(args.rivals)
            for marquee in ints(args.marquees)
            if 4 <= o <= s - 7]                 # four overseas fit in an eleven; seven Indians at least
    with mp.Pool(max(1, mp.cpu_count() - 1)) as pool:
        for (p, s, o, era, rival, marquee, mega), rows in pool.imap_unordered(_economy_cell, jobs):
            fit = all(r["teams_stranded"].startswith("0/") and r["illegal_twelves"].startswith("0/")
                      for r in rows.values())
            base = rows["none"]
            print(f"{'mega' if mega else 'open'} purse={p // 100} squad={s} overseas={o} "
                  f"era={era or 'all'} rival={rival}% marquee={marquee} "
                  f"{'FIT' if fit else 'NOT FIT'} :: "
                  + " ".join(f"{k}={base[k]}" for k in ECONOMY_KEYS)
                  + " :: humans " + " ".join(
                      f"{pol}:{rows[pol]['teams_stranded']},{rows[pol]['illegal_twelves']},"
                      f"spend {rows[pol].get('human_spend', '-')}" for pol in ("passive", "greedy", "random")),
                  flush=True)


if __name__ == "__main__":
    main()
