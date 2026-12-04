"""Domestic, league and T20I figures for the players on the official 2027 auction list.

    uv run python -m etl.stats2027        # writes auction_2027_links.csv and auction_2027_stats.csv

[A356] The mini auction shows no ratings (A298), so a player with no IPL 2026 season to show
is described by what he has done elsewhere: his Syed Mushtaq Ali Trophy season, his
franchise leagues this past year, and his T20I career. The figures come from fresh copies of
Cricsheet's archives in `data/cricsheet_2027/` (fetched 3 December 2026, so they include the
SMAT 2026-27 being played now), kept apart from the archives every other figure on the site
was measured from, which a refetch would otherwise change underneath them.

**Linking is on two keys, never a name alone** (CLAUDE.md, A252, A355):

- a player linked to the IPL archive (A355) already carries his Cricsheet registry id, since
  the IPL archive and these share one id space;
- an Indian player is matched by name (`etl.list2027.person_link`, A302's strict rule) only
  among the players of the SMAT team his state association fields (`STATE_TEAMS`);
- an overseas player is matched by name only among his own country's T20I players.

An overseas player with no T20I appearance is matched by name among the league players and
marked `name only`, the one weak link, left for a hand to confirm in `cricsheet_checked`
(blank keeps the rule's link, an id replaces it, `none` removes it). Every link is then
checked against the PDF's own caps: the T20I matches counted here against its T20I caps.

The counting follows the project's rules: a wide is not a ball faced (A22); a bowler is
charged wides and no-balls, never byes or leg-byes (A1), and credited only his own wickets
(A36); a retirement is not a dismissal; super overs are left out; a batting position is the
order of first arrival at either end (A4).
"""
from __future__ import annotations

import collections
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from etl.auction2027 import OFFICIAL_CSV, decided
from etl.db import data_dir
from etl.derive_people import OVERRIDES, merge_override, read_override, report_merge
from etl.list2027 import ipl_positions, person_link

FRESH = data_dir() / "cricsheet_2027"
LINKS_CSV = OVERRIDES / "auction_2027_links.csv"
STATS_CSV = OVERRIDES / "auction_2027_stats.csv"

# archive key -> (file, what the page calls it)
COMPETITIONS = {
    "sma": ("sma_male_json.zip", "SMAT"),
    "t20i": ("t20s_male_json.zip", "T20I"),
    "bbl": ("bbl_male_json.zip", "Big Bash"),
    "sat": ("sat_male_json.zip", "SA20"),
    "ilt": ("ilt_male_json.zip", "ILT20"),
    "cpl": ("cpl_male_json.zip", "CPL"),
    "mlc": ("mlc_male_json.zip", "MLC"),
    "psl": ("psl_male_json.zip", "PSL"),
    "ntb": ("ntb_male_json.zip", "T20 Blast"),
    "bpl": ("bpl_male_json.zip", "BPL"),
    "ssm": ("ssm_male_json.zip", "Super Smash"),
    "lpl": ("lpl_male_json.zip", "LPL"),
}
LEAGUES = tuple(k for k in COMPETITIONS if k not in ("sma", "t20i"))

# The PDF's state association code -> the SMAT team names it fields. GCA and GUCA are
# Gujarat's and Goa's in some order, so either may be either; HCA is Haryana, since
# Hyderabad has its own code (HYCA); UTCA is the Union Territory association, Chandigarh.
STATE_TEAMS = {
    "ACA": {"Andhra"}, "BCA": {"Baroda"}, "BICA": {"Bihar"}, "CAB": {"Bengal"},
    "CAM": {"Mizoram"}, "CAP": {"Puducherry"}, "CAU": {"Uttarakhand"},
    "CSCSCA": {"Chhattisgarh"}, "DDCA": {"Delhi"}, "GCA": {"Gujarat", "Goa"},
    "GUCA": {"Gujarat", "Goa"}, "HCA": {"Haryana"}, "HPCA": {"Himachal Pradesh"},
    "HYCA": {"Hyderabad (India)", "Hyderabad"}, "JKCA": {"Jammu & Kashmir"},
    "JSCA": {"Jharkhand"}, "KCA": {"Keralam", "Kerala"}, "KSCA": {"Karnataka"},
    "MACA": {"Maharashtra"}, "MCA": {"Mumbai"}, "MPCA": {"Madhya Pradesh"},
    "OCA": {"Odisha"}, "PCA": {"Punjab"}, "RCA": {"Rajasthan"}, "RSPB": {"Railways"},
    "SCA": {"Saurashtra"}, "TNCA": {"Tamil Nadu"}, "UPCA": {"Uttar Pradesh"},
    "UTCA": {"Chandigarh"}, "VCA": {"Vidarbha"},
}
# The PDF's country -> the T20I team name Cricsheet uses.
T20I_TEAM = {"USA": "United States of America", "UAE": "United Arab Emirates"}

# Which seasons a page shows: the latest SMAT season if 2024-25 or later, and each league's
# seasons with a match since this date (the past year).
SMAT_FROM = "2024/25"
LEAGUE_SINCE = "2025-12-01"
NOT_DISMISSALS = {"retired hurt", "retired not out"}
NOT_BOWLERS = {"run out", "retired hurt", "retired out", "retired not out", "obstructing the field"}


@dataclass
class Line:
    matches: set = field(default_factory=set)
    team: str = ""
    last: str = ""
    innings: int = 0
    runs: int = 0
    balls: int = 0
    outs: int = 0
    high: int = 0
    high_not_out: bool = False
    fifties: int = 0
    hundreds: int = 0
    wickets: int = 0
    balls_bowled: int = 0
    conceded: int = 0
    best: tuple[int, int] = (0, 0)          # (wickets, runs) in one match


def season_label(raw) -> str:
    return str(raw).replace("/", "-")


def scan(path: Path, key: str, by_date: bool = False):
    """(per-(person, season) Lines, names[person], positions[person]) for one archive.

    `by_date` takes the season from the match date, never `info.season` -- the IPL's rule
    (CLAUDE.md: the archive's own season labels are unusable)."""
    lines: dict[tuple[str, str], Line] = collections.defaultdict(Line)
    names: dict[str, set[str]] = collections.defaultdict(set)
    positions: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    with zipfile.ZipFile(path) as z:
        for member in sorted(z.namelist()):
            if not member.endswith(".json"):
                continue
            m = json.loads(z.read(member))
            info = m["info"]
            if info.get("gender", "male") != "male":
                continue
            season = (str(info["dates"][0])[:4] if by_date
                      else str(info.get("season", info["dates"][0][:4])))
            reg = info.get("registry", {}).get("people", {})
            date = info["dates"][0]
            for team, players in info.get("players", {}).items():
                for n in players:
                    pid = reg.get(n)
                    if not pid:
                        continue
                    names[pid].add(n)
                    ln = lines[(pid, season)]
                    ln.matches.add(member)
                    ln.team = team
                    ln.last = max(ln.last, date)
            match_bowl: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
            for inn in m.get("innings", []):
                if inn.get("super_over"):
                    continue
                order: list[str] = []
                score: dict[str, int] = collections.defaultdict(int)
                out: set[str] = set()
                for over in inn.get("overs", []):
                    for d in over.get("deliveries", []):
                        for who in (d["batter"], d["non_striker"]):
                            if who not in order:
                                order.append(who)
                        bat, bowl = reg.get(d["batter"]), reg.get(d["bowler"])
                        ex = d.get("extras", {})
                        wide, nb = ex.get("wides", 0), ex.get("noballs", 0)
                        if bat:
                            ln = lines[(bat, season)]
                            ln.runs += d["runs"]["batter"]
                            score[d["batter"]] += d["runs"]["batter"]
                            if not wide:
                                ln.balls += 1
                        if bowl:
                            ln = lines[(bowl, season)]
                            ln.conceded += d["runs"]["batter"] + wide + nb
                            match_bowl[bowl][1] += d["runs"]["batter"] + wide + nb
                            if not wide and not nb:
                                ln.balls_bowled += 1
                        for w in d.get("wickets", []):
                            who = w["player_out"]
                            if w["kind"] not in NOT_DISMISSALS:
                                out.add(who)
                                if reg.get(who):
                                    lines[(reg[who], season)].outs += 1
                            if bowl and w["kind"] not in NOT_BOWLERS:
                                lines[(bowl, season)].wickets += 1
                                match_bowl[bowl][0] += 1
                for pos, who in enumerate(order, 1):
                    pid = reg.get(who)
                    if not pid:
                        continue
                    positions[pid][pos] += 1
                    ln = lines[(pid, season)]
                    ln.innings += 1
                    s = score[who]
                    if s >= 100:
                        ln.hundreds += 1
                    elif s >= 50:
                        ln.fifties += 1
                    if (s, who not in out) > (ln.high, ln.high_not_out):
                        ln.high, ln.high_not_out = s, who not in out
            for pid, (w, r) in match_bowl.items():
                ln = lines[(pid, season)]
                if (w, -r) > (ln.best[0], -ln.best[1]):
                    ln.best = (w, r)
    return lines, names, positions


# [A359] The IPL archive every other figure on the site was measured from, read for the
# 2026 season alone: a player who played it shows that season beside his other cricket.
IPL_SEASON = "2026"
IPL_LABEL = "IPL"


def ipl_lines(path: Path | None = None) -> dict[tuple[str, str], Line]:
    """(person, '2026') -> his IPL 2026 Line, the season taken from the match dates. Kept
    out of `load`'s names and positions, which describe cricket OUTSIDE the IPL."""
    from etl.download import ARCHIVES
    lines, _names, _pos = scan(path or data_dir() / ARCHIVES["ipl"], "ipl", by_date=True)
    return {k: ln for k, ln in lines.items() if k[1] == IPL_SEASON}


def load(fresh: Path = FRESH):
    """Every competition's Lines, every registry name, and batting positions across all."""
    out, names, positions = {}, collections.defaultdict(set), collections.defaultdict(collections.Counter)
    for key, (file, _label) in COMPETITIONS.items():
        lines, n, pos = scan(fresh / file, key)
        out[key] = lines
        for pid, s in n.items():
            names[pid] |= s
        for pid, c in pos.items():
            positions[pid].update(c)
    return out, names, positions


def _surname_flat(name: str) -> str:
    """Hyphens joined, so 'Fraser-McGurk' compares as one surname on both sides."""
    return re.sub(r"\s*-\s*", "", name)


def candidates_for(row: dict, comps: dict, names: dict) -> tuple[dict[str, str], str]:
    """The archive players a row may be: (id -> name, the key that narrowed them)."""
    pool: set[str] = set()
    if row["country"] == "India":
        teams = STATE_TEAMS.get(row["state"], set())
        pool = {pid for (pid, _s), ln in comps["sma"].items() if ln.team in teams}
        why = "smat team"
    else:
        country = T20I_TEAM.get(row["country"], row["country"])
        pool = {pid for (pid, _s), ln in comps["t20i"].items() if ln.team == country}
        why = "t20i country"
        if not pool or row["t20i_caps"] in ("", "0"):
            pool |= {pid for k in LEAGUES for (pid, _s) in comps[k]}
            why = "name only"
    out = {}
    for pid in pool:
        for n in names.get(pid, ()):
            out[f"{pid}|{n}"] = _surname_flat(n)
    return out, why


def link_row(row: dict, comps: dict, names: dict) -> tuple[str, str]:
    ipl = decided(row)
    if ipl:
        return ipl, "ipl record"
    cands, why = candidates_for(row, comps, names)
    listed = _surname_flat(row["name"])
    # counted per PERSON, not per name: one player under two archive names ('S Gajjar',
    # 'Sammar Gajjar') must not read as two candidates
    fits = {k.split("|")[0] for k, v in cands.items() if person_link(listed, {k: v})}
    if len(fits) > 1:
        # where exactly one of them is spelled out in full as the list spells him, that
        # is him ('Ankit Kumar' of Haryana, not Haryana's 'AS Kumar')
        exact = {k.split("|")[0] for k, v in cands.items()
                 if k.split("|")[0] in fits and v.lower() == listed.lower()}
        fits = exact if len(exact) == 1 else set()
    if len(fits) != 1:
        return "", "not found"
    return next(iter(fits)), f"name+{why}" if why != "name only" else "name only"


def cricsheet_id(link: dict) -> str:
    """The id a link ends up with: `game.mini2027.link_id`, the one copy of the rule."""
    from game.mini2027 import link_id
    return link_id(link)


def t20i_matches(comps: dict, pid: str) -> int:
    return sum(len(ln.matches) for (p, _s), ln in comps["t20i"].items() if p == pid)


STAT_COLUMNS = ["sr", "name", "cricsheet_id", "comp", "label", "season", "team", "last",
                "matches", "innings", "runs", "balls", "outs", "high", "high_not_out",
                "fifties", "hundreds", "wickets", "balls_bowled", "conceded", "best"]


def _stat_row(row, pid, key, season, ln: Line) -> dict:
    return {"sr": row["sr"], "name": row["name"], "cricsheet_id": pid, "comp": key,
            "label": IPL_LABEL if key == "ipl" else COMPETITIONS[key][1], "season": season_label(season), "team": ln.team,
            "last": ln.last, "matches": len(ln.matches), "innings": ln.innings, "runs": ln.runs,
            "balls": ln.balls, "outs": ln.outs, "high": ln.high,
            "high_not_out": "yes" if ln.high_not_out else "", "fifties": ln.fifties,
            "hundreds": ln.hundreds, "wickets": ln.wickets, "balls_bowled": ln.balls_bowled,
            "conceded": ln.conceded, "best": f"{ln.best[0]}/{ln.best[1]}" if ln.best[0] else ""}


def stat_rows(row: dict, pid: str, comps: dict, ipl: dict | None = None) -> list[dict]:
    """What the page may show of one player: [A359] his IPL 2026 season if he batted or
    bowled in it, his latest SMAT season (2024-25 or later), each league season with a match
    in the past year, and his T20I career as one line."""
    out = []
    ln = (ipl or {}).get((pid, IPL_SEASON))
    if ln and (ln.balls or ln.balls_bowled):     # faced or bowled a ball, as a card needs
        out.append(_stat_row(row, pid, "ipl", IPL_SEASON, ln))
    smat = sorted(((s, ln) for (p, s), ln in comps["sma"].items() if p == pid and s >= SMAT_FROM),
                  key=lambda x: x[0])
    if smat:
        out.append(_stat_row(row, pid, "sma", *smat[-1]))
    for key in LEAGUES:
        for (p, s), ln in sorted(comps[key].items(), key=lambda x: x[0][1]):
            if p == pid and ln.last >= LEAGUE_SINCE:
                out.append(_stat_row(row, pid, key, s, ln))
    career = [ln for (p, _s), ln in comps["t20i"].items() if p == pid]
    if career:
        total = Line()
        for ln in career:
            total.matches |= ln.matches
            total.last = max(total.last, ln.last)
            total.team = ln.team
            for f in ("innings", "runs", "balls", "outs", "fifties", "hundreds", "wickets",
                      "balls_bowled", "conceded"):
                setattr(total, f, getattr(total, f) + getattr(ln, f))
            if (ln.high, ln.high_not_out) > (total.high, total.high_not_out):
                total.high, total.high_not_out = ln.high, ln.high_not_out
            if (ln.best[0], -ln.best[1]) > (total.best[0], -total.best[1]):
                total.best = ln.best
        out.append(_stat_row(row, pid, "t20i", "career", total))
    return out


LINK_COLUMNS = ["sr", "name", "country", "state", "cricsheet_id", "how", "t20i_counted",
                "t20i_caps", "positions", "ipl2026", "cricsheet_checked"]


def _counts(c: collections.Counter) -> str:
    return " ".join(f"{p}:{n}" for p, n in sorted(c.items()))


def main(argv: list[str] | None = None) -> None:
    rows = read_override(OFFICIAL_CSV)
    if not rows:
        sys.exit("transcribe the official list first: uv run python -m etl.auction2027 --pdf PATH")
    comps, names, positions = load()
    ipl = ipl_lines()
    ipl26 = ipl_positions(2026)                 # [A303] the thin-season band rule reads it
    links = []
    for r in rows:
        pid, how = link_row(r, comps, names)
        links.append({"sr": r["sr"], "name": r["name"], "country": r["country"],
                      "state": r["state"], "cricsheet_id": pid, "how": how,
                      "t20i_counted": t20i_matches(comps, pid) if pid else "",
                      "t20i_caps": r["t20i_caps"],
                      "positions": _counts(positions[pid]) if pid else "",
                      "ipl2026": _counts(ipl26[decided(r)]) if decided(r) else ""})
    report_merge(LINKS_CSV, merge_override(LINKS_CSV, LINK_COLUMNS, links, key=("sr",),
                                           decided="cricsheet_checked"))
    final = {l["sr"]: l for l in read_override(LINKS_CSV)}
    stats = []
    for r in rows:
        pid = cricsheet_id(final[r["sr"]])
        if pid:
            stats.extend(stat_rows(r, pid, comps, ipl))
    with STATS_CSV.open("w", newline="", encoding="utf-8") as f:
        import csv
        w = csv.DictWriter(f, fieldnames=STAT_COLUMNS)
        w.writeheader()
        w.writerows(stats)
    print(collections.Counter(l["how"] for l in final.values()))
    print(f"wrote {len(stats)} stat lines for {len({s['sr'] for s in stats})} players")


if __name__ == "__main__":
    main()
