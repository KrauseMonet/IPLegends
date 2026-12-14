"""Load the real IPL 2027 auction's results into Predict the Auction [A379].

    uv run python -m tools.predict_results                 # check the CSV, print a summary
    uv run python -m tools.predict_results --write         # and store it (local database)
    tools/on-neon.sh uv run python -m tools.predict_results --write     # production

The results are typed by hand from the official sold list into
`etl/overrides/auction_2027_results.csv` (name, team, price_lakh, status), one row per
player SOLD (status `sold`) or withdrawn before his lot (status `withdrawn`). Everybody on
the list not named there went unsold -- that is derived, never typed (A19).

A name must match exactly one player on the official list (case and spacing aside), or
the `person_id` column must name him; anything else is refused with the row named, so a
typo is caught here rather than scored as a wrong answer. Re-running with a corrected CSV
re-scores every card, since scores are never stored.
"""
from __future__ import annotations

import argparse
import csv
import pathlib
import sys

from game import predict as pr

ROOT = pathlib.Path(__file__).resolve().parent.parent
CSV = ROOT / "etl" / "overrides" / "auction_2027_results.csv"


class ResultsError(ValueError):
    pass


def _key(name: str) -> str:
    return " ".join(name.lower().split())


def parse(rows: list[dict], players: list[dict]) -> pr.Results:
    by_name: dict[str, list[str]] = {}
    ids = {p["id"] for p in players}
    for p in players:
        by_name.setdefault(_key(p["name"]), []).append(p["id"])
    sales: list[tuple[str, str, int]] = []
    withdrawn: set[str] = set()
    seen: set[str] = set()
    for i, r in enumerate(rows, 2):            # row 1 is the header
        pid = (r.get("person_id") or "").strip()
        name = (r.get("name") or "").strip()
        if pid:
            if pid not in ids:
                raise ResultsError(f"row {i}: no player {pid!r} on the list")
        else:
            hits = by_name.get(_key(name), [])
            if len(hits) != 1:
                raise ResultsError(f"row {i}: {name!r} matches {len(hits)} players on the "
                                   "list; give his person_id")
            pid = hits[0]
        if pid in seen:
            raise ResultsError(f"row {i}: {name or pid} appears twice")
        seen.add(pid)
        status = (r.get("status") or "sold").strip().lower()
        if status == "withdrawn":
            withdrawn.add(pid)
            continue
        if status != "sold":
            raise ResultsError(f"row {i}: status is sold or withdrawn, not {status!r}")
        team = (r.get("team") or "").strip().upper()
        if team not in pr.TEAMS:
            raise ResultsError(f"row {i}: {team!r} is not one of {', '.join(pr.TEAMS)}")
        try:
            lakh = int((r.get("price_lakh") or "").strip())
        except ValueError as exc:
            raise ResultsError(f"row {i}: price_lakh must be a whole number of lakh") from exc
        if lakh <= 0:
            raise ResultsError(f"row {i}: a sale has a price")
        sales.append((pid, team, lakh))
    return pr.Results(tuple(sales), frozenset(withdrawn))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--csv", type=pathlib.Path, default=CSV)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--clear", action="store_true", help="remove the results")
    args = ap.parse_args(argv)
    from web import predict as store
    if args.clear:
        from web import db
        with db.connection() as conn:
            store.set_results(conn, None)
        print("results cleared")
        return 0
    _choices, players, _teams, _places = store.field()
    names = {p["id"]: p["name"] for p in players}
    with args.csv.open(newline="") as f:
        rows = list(csv.DictReader(f))
    try:
        res = parse(rows, players)
    except ResultsError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(f"{res.sold} sold, {len(res.withdrawn)} withdrawn, "
          f"{len(players) - res.sold - len(res.withdrawn)} unsold")
    if res.top_price is not None:
        print(f"record: {', '.join(names[p] for p in sorted(res.record))} at "
              f"{res.top_price} lakh ({pr.BAND_LABELS[pr.band_of(res.top_price)]})")
    for t in pr.TEAMS:
        top = res.biggest(t)
        print(f"  {t:5} {', '.join(names[p] for p in sorted(top)) or '(bought nobody)'}")
    if args.write:
        from web import db
        with db.connection() as conn:
            store.set_results(conn, res)
        print("stored")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
