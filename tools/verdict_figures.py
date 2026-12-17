"""Work out every IPL figure the 2027 auction verdicts quote, from the archive [A389].

    uv run python -m tools.verdict_figures           # (re)write web/verdicts/figures.json
    uv run python -m tools.verdict_figures --check   # exit 1 if it disagrees with the database

The verdicts (`web/verdicts/*.md`) are written by hand. Every number in them that comes from
the IPL archive is written as `{{shown|key}}`: the text a reader sees, and the figure it
claims to be. This tool reads every key out of the pages, works each one out from the
database, and writes the answers to `figures.json`; `tools.build_verdicts` then refuses to
build a page whose shown text differs from its figure. So a figure typed wrong, or one the
archive has since moved, stops the build instead of reaching a reader (A306's rule for the
articles, applied to prose that was not written around spans).

A claim with no number to show, "the best in the league", is written `{{!1|key}}`: it shows
nothing and asserts the key's figure is 1. Modifiers after a tilde: `~w` a number in words
(`~W` capitalised), `~abs` without its sign, `~0` and `~1` rounded to 0 or 1 decimal places.

Figures from outside the IPL archive (the SMAT, T20 Blast, news, prices) are plain text with
a source; this tool does not claim them.

KEYS, colon-separated, a player named as the site names him:
  phase:{bat|bowl}:{pp|mid|death}:{TEAM}:{rate|rank|rankw|bpw}   2026, full-length innings
  table:2026:{TEAM}:{pos|posw|wins|pts}                         the 2026 league stage
  bat:{Name}:{years}:{runs|balls|sr|avg|m|outs}                 years: 2026, 2025-2026, all
  teamtop:{TEAM}:{year}:{n}:{runs|name}                         a side's n-th top run-scorer
  leaguetop:{year}:{n}:{runs|name}, leaguewk:{year}:{n}:{wkts|name}  a season's leaders
  bowl:{Name}:{years}:{wkts|econ|m|balls|bpw|overs}
  batpos:{Name}:{n}:{runs|sr|inns}                              career, at batting place n
  bowlphase:{Name}:{pp|mid|death}:{years}:{wkts|econ|overs|share}
  batphase:{Name}:{pp|mid|death}:{years}:{runs|sr}
  vs:{Name}:{spin|pace}:{all|mid}:{since|all}:{runs|balls|edge|outs}
  ground:{TEAM}:{first|pace_share|spin_share|pace_econ|spin_econ|pace_bpw|spin_bpw|rank_*}
  buys:{os_pace_n|os_pace_half|os_pace_short|os_bat_lo|os_bat_hi|p12_share|p12_n|p12_none}
"""
from __future__ import annotations

import csv
import json
import os
import pathlib
import re
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "web" / "verdicts"
FIGURES = SOURCE / "figures.json"
PLACEHOLDER = re.compile(r"\{\{([^|{}]+)\|([^{}]+)\}\}")

SEASON = 2026
GROUND_YEARS = (2024, 2026)
# Each franchise as the archive keys it, and its home ground in 2024-26 [A389]: the ground it
# played most of its home matches at, matched against `etl/overrides/venues.csv`'s ground names.
FRANCHISE = {"CSK": 1, "DC": 3, "GT": 5, "KKR": 7, "LSG": 8, "MI": 9, "PBKS": 11, "RCB": 14,
             "RR": 12, "SRH": 15}
HOME = {"CSK": "Chidambaram", "DC": "Arun Jaitley", "GT": "Narendra Modi", "KKR": "Eden Gardens",
        "LSG": "Ekana", "MI": "Wankhede", "PBKS": "Mullanpur|Maharaja Yadavindra|New PCA",
        "RCB": "Chinnaswamy", "RR": "Sawai Mansingh", "SRH": "Rajiv Gandhi"}
PHASE = {"pp": "powerplay", "mid": "middle", "death": "death"}
WORDS = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
         "ninth", "tenth"]
MINI_AUCTIONS_FROM = 2014
MEGA = {2014, 2018, 2022, 2025}


def keys_in(source: pathlib.Path = SOURCE) -> list[str]:
    out = set()
    for p in sorted(source.glob("*.md")):
        out |= {m.group(2).strip() for m in PLACEHOLDER.finditer(p.read_text())}
    return sorted(out)


def f2(x: float) -> str:
    return f"{x:.2f}"


def f1(x: float) -> str:
    return f"{x:.1f}"


def i0(x: float) -> str:
    return str(int(round(x)))


class Archive:
    """Lazily cached reads; one connection, local database only (A173)."""

    def __init__(self, conn):
        self.conn = conn
        self._pid: dict[str, str] = {}
        self._phase = None
        self._table = None
        self._ground = None
        self._par = None
        self._buys = None

    def q(self, sql: str, *args):
        return self.conn.execute(sql, args).fetchall()

    # ----------------------------------------------------------------- people
    def pid(self, name: str) -> str:
        if name not in self._pid:
            rows = self.q("select person_id from people where coalesce(display_name, primary_name) = %s", name)
            if len(rows) != 1:
                raise KeyError(f"player not found exactly once: {name!r}")
            self._pid[name] = rows[0][0]
        return self._pid[name]

    @staticmethod
    def years(spec: str) -> tuple[int, int]:
        if spec == "all":
            return 2008, 2100
        a, _, b = spec.partition("-")
        return int(a), int(b or a)

    # ----------------------------------------------------------------- team phases, 2026
    def phases(self) -> dict:
        if self._phase is None:
            out = {}
            # A batting side's rate counts every run it made, extras included; a bowling side's
            # counts what its bowlers were charged (A1: no byes or leg-byes) and the wickets
            # credited to them (A36), so the two halves read as a batting and a bowling record.
            for side, col, runs_sql, wkt_sql in (
                    ("bat", "batting_fs_id", "runs_batter + runs_extras",
                     "player_out_id is not null and wicket_kind <> 'retired hurt'"),
                    ("bowl", "bowling_fs_id", "runs_batter + extra_wides + extra_noballs", "credited_to_bowler")):
                rows = self.q(f"""
                    select fs.franchise_id, d.phase, sum({runs_sql}), count(*) filter (where legal_ball),
                           count(*) filter (where {wkt_sql})
                    from deliveries d join franchise_seasons fs on fs.franchise_season_id = d.{col}
                    where fs.season_year = %s and not d.is_super_over and d.innings_scheduled_balls = 120
                    group by 1, 2""", SEASON)
                for fid, ph, runs, balls, wkts in rows:
                    out[(side, ph, fid)] = (6 * runs / balls, balls / wkts if wkts else None)
            self._phase = out
        return self._phase

    def phase(self, side, ph, team, what) -> str:
        data = self.phases()
        ph = PHASE[ph]
        fid = FRANCHISE[team]
        rate, bpw = data[(side, ph, fid)]
        if what == "rate":
            return f2(rate)
        if what == "bpw":
            return f1(bpw)
        if what == "bpwrank":
            teams = sorted((b, f) for (s, p, f), (_, b) in data.items() if s == side and p == ph)
            return str(1 + [f for _, f in teams].index(fid))
        teams = [(r, f) for (s, p, f), (r, _) in data.items() if s == side and p == ph]
        # a batting side ranks high for scoring fast, a bowling side for conceding little
        teams.sort(key=lambda t: -t[0] if side == "bat" else t[0])
        rank = 1 + [f for _, f in teams].index(fid)
        return str(rank) if what == "rank" else WORDS[rank]

    # ----------------------------------------------------------------- the 2026 table
    def table(self, year, team, what) -> str:
        if int(year) != SEASON:
            raise KeyError(f"only the {SEASON} table is worked out, not {year}")
        if self._table is None:
            ms = self.q("""select team_a_fs_id, team_b_fs_id, winner_fs_id from matches
                           where season_year = %s order by match_date, match_id""", SEASON)
            league = ms[:-4]             # the last four are the playoffs
            fsid = dict(self.q("select franchise_season_id, franchise_id from franchise_seasons where season_year = %s", SEASON))
            pts, wins = defaultdict(int), defaultdict(int)
            for a, b, w in league:
                if w:
                    pts[fsid[w]] += 2
                    wins[fsid[w]] += 1
                else:
                    pts[fsid[a]] += 1
                    pts[fsid[b]] += 1
            # order by points, then wins; ties beyond that need net run rate, which no
            # verdict quotes a position for
            order = sorted(pts, key=lambda f: (-pts[f], -wins[f]))
            self._table = {f: (order.index(f) + 1, wins[f], pts[f]) for f in order}
        pos, wins, pts = self._table[FRANCHISE[team]]
        return {"pos": str(pos), "posw": WORDS[pos], "wins": str(wins), "pts": str(pts)}[what]

    # ----------------------------------------------------------------- one player's figures
    def bat(self, name, years, what) -> str:
        p = self.pid(name)
        y0, y1 = self.years(years)
        runs, balls, outs = self.q("""
            select coalesce(sum(runs_batter), 0), count(*) filter (where extra_wides = 0),
                   (select count(*) from deliveries d2 join matches m2 using (match_id)
                     where d2.player_out_id = %s and d2.wicket_kind <> 'retired hurt' and not d2.is_super_over
                       and m2.season_year between %s and %s)
            from deliveries d join matches m using (match_id)
            where d.batter_id = %s and not d.is_super_over and m.season_year between %s and %s""",
            p, y0, y1, p, y0, y1)[0]
        if what == "m":
            return str(self.matches(p, y0, y1))
        return {"runs": f"{runs:,}", "balls": f"{balls:,}", "outs": str(outs),
                "sr": i0(100 * runs / balls) if balls else "-",
                "avg": i0(runs / outs) if outs else "-"}[what]

    def matches(self, p, y0, y1) -> int:
        """Matches the player was named in or took part in: the Almanack's count (A315)."""
        return self.q("""select count(distinct a.match_id) from appearances a join matches m using (match_id)
                         where a.person_id = %s and (a.named_in_squad or a.participated)
                           and m.season_year between %s and %s""", p, y0, y1)[0][0]

    def teamtop(self, team, year, rank, what) -> str:
        """The team's n-th highest run-scorer of a season: his runs, or his name."""
        rows = self.q("""
            select coalesce(pe.display_name, pe.primary_name), sum(runs_batter) r
            from deliveries d join franchise_seasons fs on fs.franchise_season_id = d.batting_fs_id
            join people pe on pe.person_id = d.batter_id
            where fs.franchise_id = %s and fs.season_year = %s and not d.is_super_over
            group by 1 order by 2 desc, 1""", FRANCHISE[team], int(year))
        name, runs = rows[int(rank) - 1]
        return {"runs": str(runs), "name": name}[what]

    def leaguetop(self, year, rank, what) -> str:
        """The season's n-th highest run-scorer (ties by name): his runs, or his name."""
        rows = self.q("""
            select coalesce(pe.display_name, pe.primary_name), sum(runs_batter) from deliveries d
            join matches m using (match_id) join people pe on pe.person_id = d.batter_id
            where m.season_year = %s and not d.is_super_over group by 1 order by 2 desc, 1""", int(year))
        name, runs = rows[int(rank) - 1]
        return {"runs": str(runs), "name": name}[what]

    def leaguewk(self, year, rank, what) -> str:
        """The season's n-th highest wicket-taker (ties by name): his wickets, or his name."""
        rows = self.q("""
            select coalesce(pe.display_name, pe.primary_name), count(*) filter (where credited_to_bowler) w
            from deliveries d join matches m using (match_id) join people pe on pe.person_id = d.bowler_id
            where m.season_year = %s and not d.is_super_over group by 1 order by 2 desc, 1""", int(year))
        name, wkts = rows[int(rank) - 1]
        return {"wkts": str(wkts), "name": name}[what]

    def bowl(self, name, years, what) -> str:
        p = self.pid(name)
        y0, y1 = self.years(years)
        wkts, balls, runs = self.q("""
            select count(*) filter (where credited_to_bowler), count(*) filter (where legal_ball),
                   coalesce(sum(runs_batter + extra_wides + extra_noballs), 0)
            from deliveries d join matches m using (match_id)
            where d.bowler_id = %s and not d.is_super_over and m.season_year between %s and %s""",
            p, y0, y1)[0]
        if what == "m":
            return str(self.matches(p, y0, y1))
        return {"wkts": str(wkts), "balls": str(balls), "econ": f2(6 * runs / balls),
                "bpw": f1(balls / wkts) if wkts else "-", "overs": str(balls // 6)}[what]

    def batpos(self, name, n, what) -> str:
        p = self.pid(name)
        rows = self.q("""
            with arr as (select match_id, innings_no, batter_id pid, min(delivery_id) d from deliveries
                         where not is_super_over group by 1, 2, 3
                         union all
                         select match_id, innings_no, non_striker_id, min(delivery_id) from deliveries
                         where not is_super_over group by 1, 2, 3),
                 f as (select match_id, innings_no, pid, min(d) d from arr group by 1, 2, 3),
                 o as (select match_id, innings_no, pid, rank() over (partition by match_id, innings_no order by d) pos from f)
            select count(*), coalesce(sum(r), 0), coalesce(sum(b), 0) from o join lateral (
                select coalesce(sum(runs_batter) filter (where batter_id = o.pid), 0) r,
                       count(*) filter (where batter_id = o.pid and extra_wides = 0) b
                from deliveries x where x.match_id = o.match_id and x.innings_no = o.innings_no) t on true
            where o.pid = %s and o.pos between %s and %s""", p, *self.years(n))
        inns, runs, balls = rows[0]
        return {"runs": f"{runs:,}", "inns": str(inns), "sr": i0(100 * runs / balls) if balls else "-"}[what]

    def bowlphase(self, name, ph, years, what) -> str:
        p = self.pid(name)
        y0, y1 = self.years(years)
        rows = self.q("""
            select d.phase, count(*) filter (where credited_to_bowler), count(*) filter (where legal_ball),
                   coalesce(sum(runs_batter + extra_wides + extra_noballs), 0)
            from deliveries d join matches m using (match_id)
            where d.bowler_id = %s and not d.is_super_over and d.innings_scheduled_balls = 120
              and m.season_year between %s and %s group by 1""", p, y0, y1)
        by = {r[0]: r[1:] for r in rows}
        wkts, balls, runs = by.get(PHASE[ph], (0, 0, 0))
        total = sum(b for _, b, _ in by.values())
        return {"wkts": str(wkts), "overs": str(balls // 6), "econ": f2(6 * runs / balls),
                "share": i0(100 * balls / total), "bpw": f1(balls / wkts) if wkts else "-"}[what]

    def batphase(self, name, ph, years, what) -> str:
        p = self.pid(name)
        y0, y1 = self.years(years)
        runs, balls = self.q("""
            select coalesce(sum(runs_batter), 0), count(*) filter (where extra_wides = 0)
            from deliveries d join matches m using (match_id)
            where d.batter_id = %s and not d.is_super_over and d.innings_scheduled_balls = 120
              and d.phase = %s and m.season_year between %s and %s""", p, PHASE[ph], y0, y1)[0]
        return {"runs": str(runs), "sr": i0(100 * runs / balls)}[what]

    # ----------------------------------------------------------------- against spin and pace
    def pars(self):
        """League runs and balls faced by (season, bowling style, phase): the par a batter's
        figures are set against, weighted by his own balls in each season and phase."""
        if self._par is None:
            self._par = {(y, s, ph): (r, b) for y, s, ph, r, b in self.q("""
                select m.season_year, pe.bowling_style, coalesce(d.phase, '?'), sum(runs_batter),
                       count(*) filter (where extra_wides = 0)
                from deliveries d join matches m using (match_id) join people pe on pe.person_id = d.bowler_id
                where not d.is_super_over and pe.bowling_style is not null group by 1, 2, 3""")}
        return self._par

    def vs(self, name, style, phase, since, what) -> str:
        p = self.pid(name)
        y0 = 2008 if since == "all" else int(since)
        rows = self.q("""
            select m.season_year, coalesce(d.phase, '?'), sum(runs_batter), count(*) filter (where extra_wides = 0),
                   count(*) filter (where player_out_id = %s and wicket_kind <> 'retired hurt')
            from deliveries d join matches m using (match_id) join people pe on pe.person_id = d.bowler_id
            where d.batter_id = %s and not d.is_super_over and pe.bowling_style = %s and m.season_year >= %s
            group by 1, 2""", p, p, style, y0)
        par = self.pars()
        R = B = O = P = 0
        for y, ph, r, b, o in rows:
            if phase == "mid" and ph != "middle":
                continue
            lr, lb = par[(y, style, ph)]
            R, B, O, P = R + r, B + b, O + o, P + b * lr / lb
        return {"runs": str(R), "balls": str(B), "outs": str(O),
                "edge": i0(100 * (R - P) / B)}[what]

    # ----------------------------------------------------------------- home grounds
    def grounds(self) -> dict:
        if self._ground is None:
            venue_ground = {r["venue"]: r["ground"] for r in csv.DictReader(open(ROOT / "etl" / "overrides" / "venues.csv"))}
            home_of = {}
            for v, g in venue_ground.items():
                for t, pat in HOME.items():
                    if re.search(pat, g):
                        home_of[v] = t
            styl = defaultdict(lambda: [0, 0, 0])
            for v, s, r, b, w in self.q("""
                    select m.venue, pe.bowling_style, sum(runs_batter + extra_wides + extra_noballs),
                           count(*) filter (where legal_ball), count(*) filter (where credited_to_bowler)
                    from deliveries d join matches m using (match_id) join people pe on pe.person_id = d.bowler_id
                    where m.season_year between %s and %s and not d.is_super_over and d.innings_scheduled_balls = 120
                    group by 1, 2""", *GROUND_YEARS):
                if v in home_of and s:
                    t = styl[(home_of[v], s)]
                    t[0] += r; t[1] += b; t[2] += w
            first = defaultdict(lambda: [0, 0])
            for v, r, n in self.q("""
                    select m.venue, sum(runs_batter + runs_extras), count(distinct m.match_id)
                    from deliveries d join matches m using (match_id)
                    where m.season_year between %s and %s and d.innings_no = 1 and d.innings_scheduled_balls = 120
                    group by 1""", *GROUND_YEARS):
                if v in home_of:
                    first[home_of[v]][0] += r; first[home_of[v]][1] += n
            out = {}
            for t in FRANCHISE:
                pr, pb, pw = styl[(t, "pace")]
                sr_, sb, sw = styl[(t, "spin")]
                out[t] = {"first": first[t][0] / first[t][1], "pace_share": 100 * pb / (pb + sb),
                          "spin_share": 100 * sb / (pb + sb), "pace_econ": 6 * pr / pb, "spin_econ": 6 * sr_ / sb,
                          "pace_bpw": pb / pw, "spin_bpw": sb / sw}
            self._ground = out
        return self._ground

    def ground(self, team, what) -> str:
        g = self.grounds()
        if what.startswith("rank_"):
            # rank_<measure>: 1 = the highest value of that measure among the ten home grounds
            m = what[5:]
            order = sorted(g, key=lambda t: -g[t][m])
            return str(order.index(team) + 1)
        v = g[team][what]
        return {"first": i0(v), "pace_share": i0(v), "spin_share": i0(v), "pace_econ": f2(v),
                "spin_econ": f2(v), "pace_bpw": f1(v), "spin_bpw": f1(v)}[what]

    # ----------------------------------------------------------------- auction buys since 2014
    def buys(self, what) -> str:
        """Every mini-auction buy since 2014 against the share of the buyer's matches it then
        played; the rule the verdicts quote about expensive buys [A389]."""
        if self._buys is None:
            fs = {}
            canon = dict(self.q("select franchise_id, canonical_name from franchises"))
            for fid, yr, fsid, dn in self.q("select franchise_id, season_year, franchise_season_id, display_name from franchise_seasons"):
                fs[(dn, yr)] = fsid
                fs[(canon[fid], yr)] = fsid
            tm = dict(self.q("""select fsid, count(distinct match_id) from (
                                  select batting_fs_id fsid, match_id from deliveries
                                  union select bowling_fs_id, match_id from deliveries) x group by 1"""))
            played = {(a, b): m for a, b, m in self.q("select franchise_season_id, person_id, matches_played from squad_members")}
            people = {p: (o, bs) for p, o, bs in self.q("select person_id, is_overseas, bowling_style from people")}
            roles = dict(self.q("""select person_id, role from (select person_id, role, row_number() over
                                   (partition by person_id order by count(*) desc, role) n
                                   from squad_members group by person_id, role) x where n = 1"""))
            rows = []
            for r in csv.DictReader(open(ROOT / "etl" / "overrides" / "auction_history.csv")):
                y = int(r["year"])
                if y < MINI_AUCTIONS_FROM or y in MEGA or r["currency"] != "inr_lakh":
                    continue
                pid = r["person_id_checked"] if r["person_id_checked"] not in ("", "none") else r["person_id"]
                f = fs.get((r["played_for"] or r["team"], y)) or fs.get((r["team"], y))
                if not f or f not in tm or not pid:
                    continue
                price = float(r["price_checked"] or r["price"]) / 100
                o, bs = people.get(pid, (None, None))
                role = roles.get(pid)
                kind = ("os_pace" if o and role == "bowler" and bs == "pace"
                        else "os_bat" if o and role in ("batter", "keeper", "allrounder") else "")
                rows.append((price, played.get((f, pid), 0) / tm[f], kind))
            self._buys = rows
        rows = self._buys
        dear = [r for r in rows if r[0] >= 5]
        pace = [r for r in dear if r[2] == "os_pace"]
        p12 = [r for r in rows if r[0] >= 12]
        if what == "os_pace_n":
            return str(len(pace))
        if what == "os_pace_half":
            return str(sum(s >= 0.5 for _, s, _ in pace))
        if what == "os_pace_short":
            return str(sum(s < 0.5 for _, s, _ in pace))
        if what in ("os_bat_lo", "os_bat_hi"):
            # overseas batters and keepers, and overseas all-rounders, each as a share that
            # played half their team's matches; the verdicts quote the lower and the higher
            vals = sorted(self._os_bat_shares())
            return i0(vals[0] if what == "os_bat_lo" else vals[-1])
        if what == "p12_share":
            return i0(100 * sum(s for _, s, _ in p12) / len(p12))
        if what == "p12_n":
            return str(len(p12))
        if what == "p12_none":
            return str(sum(s == 0 for _, s, _ in p12))
        raise KeyError(what)

    def _os_bat_shares(self) -> list[float]:
        """Per cent of overseas batters (keepers included) and of overseas all-rounders bought
        for ₹5 cr or more at a mini auction who played half their team's matches."""
        out = []
        fs = {}
        canon = dict(self.q("select franchise_id, canonical_name from franchises"))
        for fid, yr, fsid, dn in self.q("select franchise_id, season_year, franchise_season_id, display_name from franchise_seasons"):
            fs[(dn, yr)] = fsid
            fs[(canon[fid], yr)] = fsid
        tm = dict(self.q("""select fsid, count(distinct match_id) from (
                              select batting_fs_id fsid, match_id from deliveries
                              union select bowling_fs_id, match_id from deliveries) x group by 1"""))
        played = {(a, b): m for a, b, m in self.q("select franchise_season_id, person_id, matches_played from squad_members")}
        overseas = dict(self.q("select person_id, is_overseas from people"))
        roles = dict(self.q("""select person_id, role from (select person_id, role, row_number() over
                               (partition by person_id order by count(*) desc, role) n
                               from squad_members group by person_id, role) x where n = 1"""))
        groups = defaultdict(list)
        for r in csv.DictReader(open(ROOT / "etl" / "overrides" / "auction_history.csv")):
            y = int(r["year"])
            if y < MINI_AUCTIONS_FROM or y in MEGA or r["currency"] != "inr_lakh":
                continue
            if float(r["price_checked"] or r["price"]) < 500:
                continue
            pid = r["person_id_checked"] if r["person_id_checked"] not in ("", "none") else r["person_id"]
            f = fs.get((r["played_for"] or r["team"], y)) or fs.get((r["team"], y))
            if not f or f not in tm or not pid or not overseas.get(pid):
                continue
            role = roles.get(pid)
            g = "bat" if role in ("batter", "keeper") else "ar" if role == "allrounder" else None
            if g:
                groups[g].append(played.get((f, pid), 0) / tm[f] >= 0.5)
        return [100 * sum(v) / len(v) for v in groups.values()]


NUMBER_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                "fourteen fifteen sixteen seventeen eighteen nineteen twenty").split()


def modify(value: str, mods: list[str]) -> str:
    for m in mods:
        if m == "abs":
            value = value.lstrip("-")
        elif m == "0":
            value = i0(float(value))
        elif m == "1":
            value = f1(float(value))
        elif m in ("w", "W"):
            n = int(value)
            value = NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else value
            if m == "W":
                value = value[:1].upper() + value[1:]
        else:
            raise KeyError(f"unknown modifier ~{m}")
    return value


def compute(conn, keys: list[str]) -> dict[str, str]:
    a = Archive(conn)
    out = {}
    errors = []
    for full in keys:
        key, *mods = full.split("~")
        kind, *args = key.split(":")
        fn = getattr(a, kind, None)
        if fn is None or kind.startswith("_") or kind in ("q", "pid", "years", "pars", "grounds", "phases", "matches"):
            errors.append(f"{full}: unknown figure kind")
            continue
        try:
            out[full] = modify(fn(*args), mods)
        except (KeyError, ValueError, TypeError, IndexError, ZeroDivisionError) as e:
            errors.append(f"{full}: {e}")
    if errors:
        raise SystemExit("figures that could not be worked out:\n  " + "\n  ".join(errors))
    return out


def connect():
    import psycopg
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if not os.environ.get("DATABASE_URL"):
        load_dotenv("/Users/koustavmishra/IPLegends/.env")
    url = os.environ["DATABASE_URL"]
    if "localhost" not in url and "127.0.0.1" not in url:
        raise SystemExit("verdict figures run against the local database only (A173)")
    return psycopg.connect(url)


def main(check: bool = False) -> int:
    keys = keys_in()
    with connect() as conn:
        figs = compute(conn, keys)
    text = json.dumps(figs, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if check:
        old = FIGURES.read_text() if FIGURES.exists() else ""
        if old != text:
            was = json.loads(old) if old else {}
            for k in sorted(set(was) | set(figs)):
                if was.get(k) != figs.get(k):
                    print(f"  {k}: committed {was.get(k)!r}, archive {figs.get(k)!r}")
            print("verdict figures are stale: run python -m tools.verdict_figures")
            return 1
        print(f"verdict figures current ({len(figs)})")
        return 0
    FIGURES.write_text(text)
    print(f"wrote {len(figs)} figures to {FIGURES.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv))
