"""2027 mini auction, Phase 0: the real retained squads and every player's birth date.

    uv run python -m etl.mini2027 --retained       # re-run as the lists fill in
    uv run python -m etl.mini2027 --birth-dates    # Wikidata + Wikipedia, two sources

Both write override CSVs through `etl.derive_people.merge_override`, so a hand decision is
never written over (A30) and a re-run only refreshes the evidence.

**Retained squads** come from Wikipedia's "List of 2027 Indian Premier League personnel
changes", the source that turned out complete for 2024 and 2026 (the 2026 sold list
matched the official 77 players and Rs 215.45 cr exactly). A player is resolved to a
person id by his Wikipedia article title, which `full_names.csv` already stores for
everyone (A252), and only then by his full name -- never by the archive's initials. A
row nobody could resolve keeps a blank `person_id` and is listed for a hand check; a
debutant with no IPL record has no person id and that is correct, not a failure.
`person_id_checked` is the decision column: fill it to override or confirm a match.

**Birth dates** use a date only where Wikidata and the Wikipedia infobox AGREE. Measured
2026-11-17: 719 of 770 agree and 51 do not, and some of Wikidata's are plainly wrong
(Deepak Chahar 1972, Daryl Mitchell 1988, Venkatesh Iyer 1990 -- two other sources give
1991 and 1994 for the last two). So `birth_date` is filled only on agreement and left
blank on disagreement for a human, never defaulted to either source (A23).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field

from etl.derive_people import OVERRIDES, merge_override, read_override, report_merge

PAGE = "List_of_2027_Indian_Premier_League_personnel_changes"
UA = "cricket-stats-research/0.1 (generic client)"
RETAINED_CSV = OVERRIDES / "retained_2027.csv"
# A hand transcription of a published full team list, for teams Wikipedia has not
# finished. Used per team only where it lists MORE players than Wikipedia does, and
# cross-checked against Wikipedia wherever both list a team.
RETAINED_LIST = OVERRIDES / "retained_2027_list.txt"
# Purse left, places left and overseas places left per team, as officially announced.
PURSE_CSV = OVERRIDES / "purse_2027.csv"
BIRTH_CSV = OVERRIDES / "birth_dates.csv"
FULL_NAMES = OVERRIDES / "full_names.csv"

# The real rules for a squad. What each team has LEFT to spend comes from the official
# broadcast figures in `purse_2027.csv`; the full purse is not needed and is not assumed.
SQUAD_MIN, SQUAD_MAX, OVERSEAS_MAX = 18, 25, 8

TEAMS = {
    "Chennai Super Kings": "CSK", "Mumbai Indians": "MI", "Royal Challengers Bengaluru": "RCB",
    "Kolkata Knight Riders": "KKR", "Rajasthan Royals": "RR", "Delhi Capitals": "DC",
    "Sunrisers Hyderabad": "SRH", "Punjab Kings": "PBKS", "Gujarat Titans": "GT",
    "Lucknow Super Giants": "LSG",
}


def fetch(params: dict) -> dict:
    """One Wikipedia/Wikidata API call with a generic user agent and polite backoff."""
    url = params.pop("_url", "https://en.wikipedia.org/w/api.php") + "?" + urllib.parse.urlencode(params)
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            return json.load(urllib.request.urlopen(req, timeout=60))
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(5 * 2 ** attempt)
    raise SystemExit(f"gave up on {url[:80]} after repeated 429s")


# ---------------------------------------------------------------- parsing (pure)

def lakh(cell: str) -> int | None:
    """{{INRConvert|14.2|c}} -> 1420; {{INRConvert|75|l}} -> 75."""
    m = re.search(r"INR\s*[Cc]onvert\|\s*([0-9.]+)\s*\|\s*([cl])", cell)   # 'INR convert' too
    if not m:
        return None
    v = float(m.group(1))
    return round(v * 100) if m.group(2) == "c" else round(v)


def title_of(cell: str) -> str | None:
    """The Wikipedia article a cell links to."""
    m = re.search(r"\{\{sortname\|([^|}]*)\|([^|}]*)((?:\|[^}]*)?)\}\}", cell)
    if m:
        first, last, rest = m.group(1).strip(), m.group(2).strip(), m.group(3)
        bits = [b.strip() for b in rest.split("|") if b.strip()]
        link = next((b[5:] for b in bits if b.startswith("link=")), None)
        if link:
            return link
        dab = next((b[4:] for b in bits if b.startswith("dab=")), None)
        plain = [b for b in bits if "=" not in b]
        if plain:                       # {{sortname|First|Last|Target article}}
            return plain[0]
        return f"{first} {last}" + (f" ({dab})" if dab else "")
    m = re.search(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", cell)
    return m.group(1).strip() if m else None


def shown_name(cell: str) -> str:
    m = re.search(r"\{\{sortname\|([^|}]*)\|([^|}]*)", cell)
    if m:
        return f"{m.group(1).strip()} {m.group(2).strip()}".strip()
    m = re.search(r"\[\[[^\]|]+\|([^\]]+)\]\]", cell) or re.search(r"\[\[([^\]]+)\]\]", cell)
    return m.group(1).strip() if m else cell.strip()


def parse_retained(wikitext: str) -> list[dict]:
    """Every row of the 'Player retention' tables: one dict per retained player."""
    start = wikitext.find("==Player retention==")
    if start < 0:
        start = wikitext.find("== Player retention ==")
    if start < 0:
        return []
    end = wikitext.find("\n==Auction==", start)
    if end < 0:
        end = wikitext.find("\n== Auction ==", start)
    section = wikitext[start: end if end > 0 else len(wikitext)]
    rows = []
    for table in section.split("{|")[1:]:
        caption = re.search(r"\|\+(.*)", table)
        team = next((t for t in TEAMS if caption and t in caption.group(1)), None)
        if not team:
            continue
        for chunk in table.split("\n|-")[1:]:
            name_cell = next((ln for ln in chunk.splitlines() if ln.lstrip().startswith("!")
                              and ("sortname" in ln or "[[" in ln)), None)
            if name_cell is None:   # a row-header written across two lines
                m = re.search(r"!\s*scope=\"row\"\s*\|\s*\n\s*(\{\{sortname[^\n]*\}\}|\[\[[^\n]*\]\])", chunk)
                name_cell = m.group(1) if m else None
            if name_cell is None:
                continue
            nat = re.search(r"\{\{cr\|([A-Z]+)\}\}", chunk)
            rows.append(dict(team=team, short=TEAMS[team], wikipedia=title_of(name_cell),
                             name=shown_name(name_cell), country=nat.group(1) if nat else "",
                             overseas="" if not nat else ("no" if nat.group(1) == "IND" else "yes"),
                             salary_lakh=lakh(chunk)))
    return rows


def _section(wikitext: str, heading: str) -> str:
    """The text under a level-2 heading, written either '==X==' or '== X =='."""
    m = re.search(r"^==\s*" + re.escape(heading) + r"\s*==\s*$", wikitext, re.M)
    if not m:
        return ""
    nxt = re.search(r"^==[^=].*==\s*$", wikitext[m.end():], re.M)
    return wikitext[m.end(): m.end() + nxt.start() if nxt else len(wikitext)]


def _team_in(cell: str) -> str | None:
    return next((t for t in TEAMS if f"[[{t}" in cell), None)


def _row_header(chunk: str) -> str | None:
    """The player cell of a table row: the '! scope="row"' header, even split over two lines."""
    m = re.search(r"!\s*scope=\"row\"\s*\|\s*(\{\{sortname[^\n]*?\}\}|\[\[[^\n]*?\]\])", chunk)
    return m.group(1) if m else None


def parse_withdrawn(wikitext: str) -> list[dict]:
    """[A346] The season page's 'Withdrawn players' table: each withdrawn player, his team,
    the reason, and the replacement signed for him with the replacement's price. A withdrawn
    player stays on his franchise's roster (Jack Edwards was withdrawn by SRH in 2026 and
    still traded that November); his replacement joins it."""
    rows = []
    for chunk in _section(wikitext, "Withdrawn players").split("\n|-")[1:]:
        head = _row_header(chunk)
        line = next((ln for ln in chunk.splitlines()
                     if ln.startswith("|") and not ln.startswith("|}") and "||" in ln), None)
        if head is None or line is None:
            continue
        cells = [c.strip() for c in line[1:].split("||")]
        team = _team_in(cells[0])
        if team is None:
            continue
        repl = cells[4] if len(cells) > 4 else ""
        has_repl = "sortname" in repl or "[[" in repl
        rows.append(dict(team=team, short=TEAMS[team], wikipedia=title_of(head), name=shown_name(head),
                         salary_lakh=lakh(cells[1]) if len(cells) > 1 else None,
                         reason=re.sub(r"<.*", "", cells[2]).strip() if len(cells) > 2 else "",
                         replacement_wikipedia=title_of(repl) if has_repl else None,
                         replacement_name=shown_name(repl) if has_repl else "",
                         replacement_salary_lakh=lakh(cells[5]) if has_repl and len(cells) > 5 else None))
    return rows


# [A381] Retained players who withdrew from IPL 2027 after the retentions, kept here by hand
# because Wikipedia need not list a withdrawal as a retirement: each is treated exactly as a
# retired player -- out of his squad, and not re-signable from the released list.
WITHDRAWN_2027 = (
    # 2026-12-13, family reasons and a PSL deal (sportskeeda, mykhel, india.com)
    dict(wikipedia="Mitchell Marsh", name="Mitchell Marsh"),
)


def parse_retired(wikitext: str) -> list[dict]:
    """Every player in a 'Retired players' table: {wikipedia, name}."""
    out = []
    for table in wikitext.split("{|")[1:]:
        if not re.search(r"\|\+\s*Retired players", table):
            continue
        for chunk in table.split("\n|-")[1:]:
            head = _row_header(chunk)
            if head:
                out.append(dict(wikipedia=title_of(head), name=shown_name(head)))
    return out


SET_ROLE = (("wicket-keeper", "Wicketkeeper"), ("all-rounder", "All-Rounder"),
            ("batter", "Batter"), ("bowler", "Bowler"))


def _role_word(text: str) -> str:
    t = text.lower().replace("wicket keeper", "wicket-keeper").replace("allrounder", "all-rounder")
    return next((role for word, role in SET_ROLE if word in t), "")


def parse_sold_roles(wikitext: str) -> list[dict]:
    """[A346] Each sold player's role and country, from the auction section's set tables:
    the set's caption names the role ('Set 8: uncapped wicket-keepers'), and the
    accelerated round carries a Role column instead; capped or not comes from the same caption, or
    the round's Category column [A348]. {wikipedia, name, role, country, capped}."""
    out = []
    for table in _section(wikitext, "Auction").split("{|")[1:]:
        cap = re.search(r"\|\+\s*(.*)", table)
        if not cap or not (cap.group(1).startswith("Set") or "Accelerated" in cap.group(1)):
            continue
        set_role = _role_word(cap.group(1))
        heads = [h for h in re.findall(r"!\s*scope=\"col\"[^|\n]*\|\s*([^\n]*)", table)]
        role_col = next((i for i, h in enumerate(heads) if h.strip().startswith("Role")), None)
        cat_col = next((i for i, h in enumerate(heads) if h.strip().startswith("Category")), None)
        set_capped = ("no" if "uncapped" in cap.group(1).lower()
                      else "yes" if "capped" in cap.group(1).lower() else "")
        for chunk in table.split("\n|-")[1:]:
            head = _row_header(chunk)
            line = next((ln for ln in chunk.splitlines() if ln.startswith("|") and "||" in ln), None)
            if head is None or line is None:
                continue
            cells = [c.strip() for c in line[1:].split("||")]
            nat = re.search(r"\{\{cr\|([A-Z]+)\}\}", cells[0])
            # the row's cells start at Country (column 2): No. and Name are on other lines
            role = _role_word(cells[role_col - 2]) if role_col is not None and len(cells) > role_col - 2 else set_role
            capped = set_capped
            if cat_col is not None and len(cells) > cat_col - 2:
                word = cells[cat_col - 2].lower()
                capped = "no" if "uncapped" in word else "yes" if "capped" in word else capped
            out.append(dict(wikipedia=title_of(head), name=shown_name(head), role=role,
                            country=nat.group(1) if nat else "", capped=capped))
    return out


# Nations whose matches Cricsheet does not publish (A30), so absence from the archives
# says nothing about a cap: Afghanistan's 158 withheld matches. [A349] The user's rule:
# every Afghan player is capped -- an uncapped Afghan does not get picked in the IPL.
UNARCHIVED_NATIONS = ("AFG",)


def capped_of(row: dict, archived: dict[str, str], sets: list[dict]) -> str:
    """[A348] 'yes', 'no' or '' (unknown). In the Test/ODI/T20I archives means capped. Not in
    them means uncapped only when the archives could have shown him: an Afghan's absence
    proves nothing (Rashid Khan would read uncapped), so by the user's rule an Afghan is
    capped [A349]; a player with no person id takes the auction set he was last sold in,
    else stays unknown for a hand."""
    if row.get("person_id") and row["person_id"] in archived:
        return "yes"
    if row.get("country") in UNARCHIVED_NATIONS:       # [A349] every Afghan player is capped
        return "yes"
    if row.get("person_id") and row.get("country") not in UNARCHIVED_NATIONS:
        return "no"
    return next((x["capped"] for x in sets if same_name(row, x) and x["capped"]), "")


def not_retired(rows: list[dict], retired: list[dict]) -> list[dict]:
    """[A347] Retained rows less anyone in a 'Retired players' table. Applied to BOTH sources:
    with Marco Jansen dropped from Wikipedia's PBKS table alone, the hand transcription
    would list one more PBKS player and `choose_rows` would switch PBKS to it, Jansen and all."""
    return [r for r in rows if not any(same_name(r, t) for t in retired)]


# Withdrawals that took a player OFF his roster rather than out for the season. Only one
# such reason has occurred: Mustafizur Rahman, whom KKR released at the BCCI's request.
ROSTER_ENDING = ("BCCI request",)


def roster_2026(retained: list[dict], sold: list[dict], withdrawn: list[dict]) -> list[dict]:
    """[A346] Each franchise's 2026 roster with every player's salary: the 2026 retention
    tables, the 2026 auction's sales (lakh) and the injury replacements, less anyone whose
    withdrawal ended his contract. `sold` rows are auction_history's 2026 rows."""
    rows = [dict(r, joined="retained") for r in retained]
    for s in sold:
        team = s["team"]
        if team not in TEAMS:
            continue
        price = s.get("price_checked") or s.get("price")
        rows.append(dict(team=team, short=TEAMS[team], wikipedia=s.get("title") or "", name=s["name"],
                         salary_lakh=int(float(price)) if price else None, joined="auction",
                         person_id=s.get("person_id_checked") or s.get("person_id") or ""))
    for w in withdrawn:
        if w["replacement_name"]:
            rows.append(dict(team=w["team"], short=w["short"], wikipedia=w["replacement_wikipedia"] or "",
                             name=w["replacement_name"], salary_lakh=w["replacement_salary_lakh"],
                             joined="replacement"))
    gone = [w for w in withdrawn if w["reason"] in ROSTER_ENDING]
    return [r for r in rows
            if not any(r["short"] == g["short"] and same_name(r, g) for g in gone)]


def same_name(a: dict, b: dict) -> bool:
    """The same player by article title, else by name (either word order). A title that is a
    LIST page names nobody: the 2026 page links 'Aman Rao' to a list of Gloucestershire
    players, and two such links must not make two players one."""
    t = a.get("wikipedia") or ""
    if t and not t.startswith("List of") and t == b.get("wikipedia"):
        return True
    return bool(a.get("name")) and (norm(a["name"]) == norm(b.get("name") or "")
                                    or swapped(a["name"]) == swapped(b.get("name") or ""))


def released_from(roster: list[dict], kept: list[dict], retired: list[dict]) -> list[dict]:
    """[A346] The 2026 roster less everyone in ANY 2027 squad (a traded player is in his new
    team's) and anyone retired. Matched by person id where both rows have one, else by
    article title or name. Each row keeps the team that released him and his 2026 salary."""
    kept_ids = {(k.get("person_id_checked") or k.get("person_id") or "") for k in kept} - {"", "debutant"}

    def in_any(r: dict, others: list[dict]) -> bool:
        pid = r.get("person_id") or ""
        if pid and pid in kept_ids and others is kept:
            return True
        return any(same_name(r, o) for o in others)

    return [r for r in roster if not in_any(r, kept) and not in_any(r, retired)]


# ---------------------------------------------------------------- resolution (pure)

def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^mohd\.?\s+|^md\.?\s+", "mohammed ", s.strip())   # "Mohd. Siraj" is Mohammed Siraj
    return re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)", "", s))


def parse_list(text: str) -> list[dict]:
    """TEAM|Name|O|T lines, '#' comments skipped."""
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        short, name, ovs, traded = (line.split("|") + ["", "", ""])[:4]
        if short not in TEAMS.values():
            raise ValueError(f"unknown team {short!r} in the retained list")
        team = next(t for t, s in TEAMS.items() if s == short)
        rows.append(dict(team=team, short=short, wikipedia="", name=name.strip(), country="",
                         overseas="yes" if ovs.strip() == "O" else "no", salary_lakh=None,
                         traded="yes" if traded.strip() == "T" else ""))
    return rows


def ident(row: dict) -> str:
    """What makes a retained row the same player across sources: his person id, else his name."""
    return row.get("person_id") or "name:" + norm(row.get("name") or "")


def choose_rows(wiki: list[dict], listed: list[dict]) -> tuple[list[dict], list[str]]:
    """Per team, Wikipedia's rows when it lists at least as many as the transcription, else
    the transcription's, carrying a salary across from Wikipedia where the same player is
    on both. Returns the rows and every disagreement where both list a team."""
    out, notes = [], []
    for short in TEAMS.values():
        w = [r for r in wiki if r["short"] == short]
        l = [r for r in listed if r["short"] == short]
        if w and l:
            wi, li = {ident(r): r for r in w}, {ident(r): r for r in l}
            for k in sorted(set(li) - set(wi)):
                if len(w) >= len(l):
                    notes.append(f"{short}: list has {li[k]['name']}, Wikipedia does not")
            for k in sorted(set(wi) - set(li)):
                if len(w) >= len(l):
                    notes.append(f"{short}: Wikipedia has {wi[k]['name']}, the list does not")
            for k in set(wi) & set(li):
                if wi[k]["overseas"] and wi[k]["overseas"] != li[k]["overseas"]:
                    notes.append(f"{short}: overseas disagrees for {wi[k]['name']}")
        if len(w) >= len(l):
            out += [dict(r, source="wikipedia") for r in w]
        else:
            salary = {ident(r): r["salary_lakh"] for r in w}
            out += [dict(r, source="list", salary_lakh=salary.get(ident(r), r["salary_lakh"])) for r in l]
    return out, notes


def name_index(full_names: list[dict]) -> tuple[dict, dict]:
    by_title = {r["wikipedia"]: r["person_id"] for r in full_names if r.get("wikipedia")}
    by_name: dict[str, set] = defaultdict(set)
    for r in full_names:
        if r.get("full_name"):
            by_name[norm(r["full_name"])].add(r["person_id"])
            by_name[swapped(r["full_name"])].add(r["person_id"])
    return by_title, by_name


def swapped(name: str) -> str:
    """The name's words in sorted order, so 'Vyshak Vijaykumar' finds 'Vijaykumar Vyshak'."""
    return "~" + "".join(sorted(norm(w) for w in re.split(r"\s+", re.sub(r"\(.*?\)", "", name)) if norm(w)))


def resolve(row: dict, by_title: dict, by_name: dict) -> tuple[str, str]:
    """(person_id, how). By article title first; by full name only when that name is unique."""
    if row.get("wikipedia") and row["wikipedia"] in by_title:
        return by_title[row["wikipedia"]], "title"
    ids = by_name.get(norm(row.get("name") or ""), set())
    if len(ids) == 1:
        return next(iter(ids)), "name"
    if ids:
        return "", "ambiguous"
    ids = by_name.get(swapped(row.get("name") or ""), set())
    if len(ids) == 1:
        return next(iter(ids)), "name order"
    return "", ("ambiguous" if ids else "none")


# ---------------------------------------------------------------- squads (pure)

@dataclass
class Squad:
    team: str
    players: int = 0
    overseas: int = 0
    spent_lakh: int = 0
    unpriced: int = 0
    unresolved: list[str] = field(default_factory=list)

    @property
    def slots(self) -> int:
        return SQUAD_MAX - self.players

    @property
    def overseas_slots(self) -> int:
        return OVERSEAS_MAX - self.overseas



def squads(rows: list[dict]) -> dict[str, Squad]:
    out = {short: Squad(short) for short in TEAMS.values()}
    for r in rows:
        s = out[r["short"]]
        s.players += 1
        s.overseas += r["overseas"] == "yes"
        if r["salary_lakh"] in (None, ""):
            s.unpriced += 1
        else:
            s.spent_lakh += int(r["salary_lakh"])
        if not (r.get("person_id_checked") or r.get("person_id")) and r.get("how") != "debutant":
            s.unresolved.append(r["name"])
    return out


def _same_player(a: dict, b: dict) -> bool:
    if a["short"] != b["short"]:
        return False
    ida = a.get("person_id_checked") or a.get("person_id")
    idb = b.get("person_id_checked") or b.get("person_id")
    if ida and ida != "debutant" and ida == idb:
        return True
    return norm(a["name"]) == norm(b["name"]) or swapped(a["name"]) == swapped(b["name"])


def carry_decisions(rows: list[dict], current: set[tuple], key: tuple[str, ...],
                    decisions: list[str]) -> tuple[list[dict], list[str]]:
    """A team that switches source (the transcription, then Wikipedia once complete) turns
    every row into a new one and leaves the old rows -- holding the hand decisions -- as
    orphans. Each orphan's decisions move to the current row for the SAME PLAYER (same
    team, and the same person id or the same name in either order) where that row has none,
    and the orphan is then dropped. An orphan whose player cannot be found is kept, and
    named, so a decision is never lost silently."""
    live = [r for r in rows if tuple(r[c] for c in key) in current]
    orphans = [r for r in rows if tuple(r[c] for c in key) not in current]
    kept, notes = [], []
    for o in orphans:
        if not any(o.get(c) for c in decisions):
            continue                  # nothing decided in it: safe to drop
        target = next((r for r in live if _same_player(o, r)), None)
        if target is None:
            kept.append(o)
            notes.append(f"{o['short']}: a decision for {o['name']} has no current row; kept")
            continue
        for c in decisions:
            if o.get(c) and not target.get(c):
                target[c] = o[c]
    return live + kept, notes


# ---------------------------------------------------------------- birth dates (pure)

def birth_rows(people: list[dict], wikidata: dict[str, list[str]], wikipedia: dict[str, str]) -> list[dict]:
    """One row a person; `birth_date` only where both sources hold one date and agree."""
    out = []
    for p in people:
        pid = p["person_id"]
        wd = wikidata.get(pid, [])
        wd_one = wd[0] if len(wd) == 1 else ""
        wp = wikipedia.get(pid, "")
        agree = bool(wd_one) and wd_one == wp
        out.append(dict(person_id=pid, name=p.get("full_name") or p.get("name", ""),
                        cricinfo_id=p.get("cricinfo_id", ""), wikidata="|".join(wd), wikipedia=wp,
                        agree="yes" if agree else "no", birth_date=wd_one if agree else ""))
    return out


# ---------------------------------------------------------------- commands

def ipl_overseas() -> dict[str, str]:
    """person -> 'yes'/'no' from the deck snapshot's latest card, where the passport is known."""
    from tools.snapshot_deck import deck_from, read_document
    out: dict[str, tuple[int, str]] = {}
    for cards in deck_from(read_document()).cards_by_fs.values():
        for c in cards:
            if c.overseas is not None and c.season_year >= out.get(c.person_id, (0, ""))[0]:
                out[c.person_id] = (c.season_year, "yes" if c.overseas else "no")
    return {k: v for k, (_, v) in out.items()}


def do_retained() -> None:
    wikitext = fetch({"action": "parse", "page": PAGE, "prop": "wikitext", "format": "json",
                      "formatversion": "2"})["parse"]["wikitext"]
    # [A347] a player in the page's 'Retired players' table is not retained, even while a
    # retention table still lists him (Marco Jansen retired on 30 November 2026, after the
    # retention lists were published)
    retired = parse_retired(wikitext) + list(WITHDRAWN_2027)
    wiki = not_retired(parse_retained(wikitext), retired)
    listed = not_retired(parse_list(RETAINED_LIST.read_text(encoding="utf-8"))
                         if RETAINED_LIST.exists() else [], retired)
    by_title, by_name = name_index(read_override(FULL_NAMES))
    for r in wiki + listed:
        r["person_id"], r["how"] = resolve(r, by_title, by_name)
    rows, notes = choose_rows(wiki, listed)
    # A player with an IPL record takes his passport from our own nationality data, which
    # check 21 holds against every real XI (A51), not from the page: Wikipedia's 2027 page
    # listed Cameron Green, Finn Allen and Tim Seifert as Indian on 2026-11-17.
    known = ipl_overseas()
    for r in rows:
        ours = known.get(r["person_id"])
        if ours is not None and ours != r["overseas"]:
            notes.append(f"{r['short']}: {r['name']} is overseas={ours} by our data, the source says {r['overseas'] or 'nothing'}")
            r["overseas"] = ours
    for r in rows:
        if r["salary_lakh"] is None:      # unknown, written blank -- never the string "None"
            r["salary_lakh"] = ""
    # [A348] capped or not, for a player a Pro mini room may release into the auction: the
    # list's own rule (a Test, ODI or T20I in the archives) for anyone with an IPL record,
    # else the auction set he was sold in (2026, then 2025), else blank for a hand check
    from etl.derive_people import national_teams
    nat, _ = national_teams({r["person_id"] for r in rows if r["person_id"]})
    sets = []
    for page in (PAGE_2026, PAGE_2025):
        sets += parse_sold_roles(fetch({"action": "parse", "page": page, "prop": "wikitext",
                                        "format": "json", "formatversion": "2"})["parse"]["wikitext"])
    for r in rows:
        r["capped"] = capped_of(r, nat, sets)
    # Keyed on the name AS THAT SOURCE PRINTS IT, never on a resolved id: a better match
    # on a later run must not turn one player into two rows. A team switching source
    # (the list now, Wikipedia once complete) does leave orphans; they are reported and
    # left out of the squads, since merge_override keeps an orphan in case it holds a decision.
    key = ("short", "source", "name")
    columns = ["team", "short", "source", "wikipedia", "name", "country", "overseas", "salary_lakh",
               "person_id", "how", "capped", "person_id_checked"]
    counts = merge_override(RETAINED_CSV, columns, rows, key=key, decided="person_id_checked")
    report_merge(RETAINED_CSV, counts)
    current = {tuple(str(r[c]) for c in key) for r in rows}
    stored = read_override(RETAINED_CSV)
    fields = list(stored[0].keys()) if stored else columns
    merged, moved = carry_decisions(stored, current, key, [c for c in fields if c not in columns]
                                    + ["person_id_checked"])
    with RETAINED_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(merged)
    for n in moved:
        print("  CHECK:", n)
    for r in merged:
        if tuple(r[c] for c in key) in current and not r.get("capped") and not r.get("capped_checked"):
            print(f"  CHECK: {r['short']}: {r['name']}: capped unknown -- fill capped_checked")
    print(f"  Wikipedia {len(wiki)} rows, transcribed list {len(listed)} rows")
    for n in notes:
        print("  CHECK:", n)
    print_summary([r for r in read_override(RETAINED_CSV) if tuple(r[c] for c in key) in current])


def reconcile(sq: dict[str, Squad], official: dict[str, dict]) -> tuple[list[str], dict[str, int]]:
    """Our squads against the official purse table. Returns every disagreement in places or
    overseas places, and the full purse each fully-priced team implies (spent + left) --
    one league purse means those must all agree, so a team that differs is a salary we
    have wrong, not a different purse."""
    problems, implied = [], {}
    for short, s in sq.items():
        o = official.get(short)
        if o is None:
            problems.append(f"{short}: no official purse figures")
            continue
        if s.slots != int(o["slots"]):
            problems.append(f"{short}: {s.slots} places left by our squad, {o['slots']} officially")
        if s.overseas_slots != int(o["overseas_slots"]):
            problems.append(f"{short}: {s.overseas_slots} overseas places left by our squad, {o['overseas_slots']} officially")
        if s.players and not s.unpriced:
            implied[short] = s.spent_lakh + int(o["purse_left_lakh"])
    totals = sorted(set(implied.values()))
    if len(totals) > 1:
        shared = [t for t in totals if sum(v == t for v in implied.values()) >= 2]
        if len(shared) == 1:          # most teams agree on one purse: the odd ones out have a salary wrong
            for short, t in implied.items():
                if t != shared[0]:
                    problems.append(f"{short}: salaries + purse left = Rs {t / 100:g} cr against the "
                                    f"Rs {shared[0] / 100:g} cr other teams imply: a salary is wrong")
        else:                         # no majority: say so, and blame no team in particular
            problems.append("salaries + purse left disagree between teams with no majority ("
                            + ", ".join(f"{k} Rs {v / 100:g} cr" for k, v in implied.items())
                            + "): the source's salaries are not reliable enough to infer the purse")
    return problems, implied


def print_summary(rows: list[dict]) -> None:
    for r in rows:
        r["salary_lakh"] = int(r["salary_lakh"]) if r.get("salary_lakh") else None
    sq = squads(rows)
    official = {r["short"]: r for r in read_override(PURSE_CSV)}
    print(f"\n{len(rows)} retained players. Squads {SQUAD_MIN}-{SQUAD_MAX}, overseas up to {OVERSEAS_MAX}.")
    print(f"  {'team':5} {'kept':>4} {'ovs':>4} {'spent':>8} {'left':>8} {'slots':>5} {'ovs slots':>9}  unresolved")
    for s in sq.values():
        o = official.get(s.team)
        spent = "?" if s.unpriced else f"{s.spent_lakh / 100:.2f}c"   # a partial sum is not a figure
        left = f"{int(o['purse_left_lakh']) / 100:.2f}c" if o else "?"
        print(f"  {s.team:5} {s.players:4} {s.overseas:4} {spent:>8} {left:>8} {s.slots:5} {s.overseas_slots:9}  "
              f"{', '.join(s.unresolved) or '-'}")
    problems, implied = reconcile(sq, official)
    if implied:
        print("  implied full purse: " + ", ".join(f"{k} Rs {v / 100:g} cr" for k, v in implied.items()))
    for p in problems:
        print("  CHECK:", p)
    if not any("places" in p for p in problems):
        print("  places and overseas places agree with the official figures for every team")
    if sum(s.players for s in sq.values()) < 100:
        print("\n  Fewer than 100 retained in all: the lists are probably still being published.")


def do_birth_dates() -> None:
    people = read_override(FULL_NAMES)
    by_cid = {p["cricinfo_id"]: p["person_id"] for p in people if p.get("cricinfo_id")}
    wikidata: dict[str, list[str]] = defaultdict(list)
    cids = list(by_cid)
    for i in range(0, len(cids), 200):
        vals = " ".join(f'"{c}"' for c in cids[i:i + 200])
        q = f"SELECT ?cid ?dob WHERE {{ VALUES ?cid {{ {vals} }} ?p wdt:P2697 ?cid ; wdt:P569 ?dob . }}"
        for b in fetch({"_url": "https://query.wikidata.org/sparql", "query": q, "format": "json"})["results"]["bindings"]:
            d = b["dob"]["value"][:10]
            if d not in wikidata[by_cid[b["cid"]["value"]]]:
                wikidata[by_cid[b["cid"]["value"]]].append(d)
        time.sleep(1)
    by_title = {p["wikipedia"]: p["person_id"] for p in people if p.get("wikipedia")}
    titles, wikipedia = list(by_title), {}
    for i in range(0, len(titles), 20):
        data = fetch({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                      "rvsection": "0", "format": "json", "formatversion": "2", "redirects": "1",
                      "titles": "|".join(titles[i:i + 20])})
        back = {r["to"]: r["from"] for r in data["query"].get("redirects", [])}
        back.update({n["to"]: n["from"] for n in data["query"].get("normalized", [])})
        for pg in data["query"]["pages"]:
            t = back.get(pg["title"], pg["title"])
            txt = pg.get("revisions", [{}])[0].get("slots", {}).get("main", {}).get("content", "")
            m = re.search(r"\{\{\s*birth[ _]date(?:[ _]and[ _]age)?\s*\|(?:[a-z]+=[^|]*\|)*\s*(\d{4})\s*\|"
                          r"\s*(\d{1,2})\s*\|\s*(\d{1,2})", txt, re.I)
            if m and t in by_title:
                wikipedia[by_title[t]] = "%04d-%02d-%02d" % tuple(map(int, m.groups()))
        time.sleep(2)
    rows = birth_rows(people, wikidata, wikipedia)
    columns = ["person_id", "name", "cricinfo_id", "wikidata", "wikipedia", "agree", "birth_date"]
    report_merge(BIRTH_CSV, merge_override(BIRTH_CSV, columns, rows, decided="birth_date"))
    agree = sum(r["agree"] == "yes" for r in rows)
    print(f"  {agree} of {len(rows)} dated by two agreeing sources; "
          f"{sum(1 for r in rows if r['agree'] == 'no' and r['wikidata'] and r['wikipedia'])} disagree "
          f"(left blank for a hand check)")


PAGE_2026 = "List_of_2026_Indian_Premier_League_personnel_changes"
PAGE_2025 = "List_of_2025_Indian_Premier_League_personnel_changes"
RELEASED_CSV = OVERRIDES / "released_2027.csv"
AUCTION_HISTORY = OVERRIDES / "auction_history.csv"
LIST_CSV = OVERRIDES / "auction_2027_list.csv"
# Hand columns, never generated: carried by merge_override once present (A112).
RELEASED_HAND = ["salary_checked", "role_checked", "overseas_checked", "include", "note"]


def do_released() -> None:
    """[A346] The players each franchise released after 2026, with their 2026 salaries, so a
    Pro mini room can let a person re-sign one. Derived, never typed: the 2026 roster (the
    2026 page's retention tables, the 2026 auction's sales, the injury replacements) less
    everyone in a 2027 squad and anyone retired."""
    from etl.auction_history import people_by_title, resolve as canonical

    def wikitext(page: str) -> str:
        return fetch({"action": "parse", "page": page, "prop": "wikitext", "format": "json",
                      "formatversion": "2"})["parse"]["wikitext"]

    p26, p27 = wikitext(PAGE_2026), wikitext(PAGE)
    sold = [r for r in read_override(AUCTION_HISTORY) if r["year"] == "2026"]
    roster = roster_2026(parse_retained(p26), sold, parse_withdrawn(p26))
    kept = read_override(RETAINED_CSV)
    retired = parse_retired(p27) + parse_retired(p26) + list(WITHDRAWN_2027)
    # Compare Wikipedia's canonical titles on both sides, so a redirect ('Abhishek Porel'
    # on one page, 'Abishek Porel' the article) is one player, not one kept and one released.
    titles = sorted({r["wikipedia"] for r in roster + kept + retired if r.get("wikipedia")})
    # A title that redirects to a LIST page names no one person ('Aman Rao' on the 2026 page
    # redirects to a list of Gloucestershire players): two such players would compare equal.
    canon = {t: c for t, c in canonical(titles).items() if not c.startswith("List of")}
    for r in roster + kept + retired:
        if r.get("wikipedia"):
            r["wikipedia"] = canon.get(r["wikipedia"], r["wikipedia"])
    by_page = people_by_title()
    by_title, by_name = name_index(read_override(FULL_NAMES))
    for r in roster:
        if not r.get("person_id"):
            pid = by_page.get((r.get("wikipedia") or "").lower())
            r["person_id"], r["how"] = (pid, "title") if pid else resolve(r, by_title, by_name)
        else:
            r.setdefault("how", "auction")
    released = released_from(roster, kept, retired)
    known = ipl_overseas()
    # The set a player was SOLD in names his role; 2026's sets first, then 2025's mega
    # auction for a player bought then and retained or re-signed since.
    sold_roles = parse_sold_roles(p26) + parse_sold_roles(wikitext(PAGE_2025))

    def sold_role(r: dict) -> dict:
        return next((s for s in sold_roles if same_name(r, dict(s, wikipedia=canon.get(s["wikipedia"] or "", s["wikipedia"])))), {})
    on_list = {(r.get("person_id_checked") or r.get("person_id")): r for r in read_override(LIST_CSV)}
    by_list_name = {norm(r["name"]): r for r in read_override(LIST_CSV)}
    rows = []
    for r in released:
        lr = on_list.get(r["person_id"]) if r["person_id"] else by_list_name.get(norm(r["name"]))
        sr = sold_role(r)
        flag = r.get("country") or sr.get("country", "")
        overseas = (known.get(r["person_id"]) or r.get("overseas") or (lr or {}).get("overseas", "")
                    or ("" if not flag else "no" if flag == "IND" else "yes"))
        rows.append(dict(team=r["team"], short=r["short"], name=r["name"], wikipedia=r.get("wikipedia") or "",
                         joined=r["joined"], salary_lakh=r["salary_lakh"] if r["salary_lakh"] is not None else "",
                         person_id=r["person_id"], how=r.get("how", ""), overseas=overseas,
                         role=(lr or {}).get("role_checked") or (lr or {}).get("role", "") or sr.get("role", ""),
                         on_list="yes" if lr else ""))
    rows.sort(key=lambda r: (r["short"], -int(r["salary_lakh"] or 0), r["name"]))
    columns = ["team", "short", "name", "wikipedia", "joined", "salary_lakh", "person_id", "how",
               "overseas", "role", "on_list", "person_id_checked"]
    counts = merge_override(RELEASED_CSV, columns, rows, key=("short", "name"), decided="person_id_checked")
    report_merge(RELEASED_CSV, counts)
    stored = read_override(RELEASED_CSV)
    fields = list(stored[0].keys()) if stored else columns
    missing = [c for c in RELEASED_HAND if c not in fields]
    if missing:                          # first run: give the hand columns a place to live
        with RELEASED_CSV.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields + missing)
            w.writeheader()
            w.writerows(stored)
    per_team = defaultdict(int)
    for r in rows:
        per_team[r["short"]] += 1
    print(f"  2026 roster {len(roster)}, kept in 2027 {len(kept)}, released {len(rows)}: "
          + ", ".join(f"{t} {n}" for t, n in sorted(per_team.items())))
    for r in rows:
        if not r["person_id"] and not r["role"]:
            print(f"  CHECK: {r['short']} {r['name']}: no IPL record and no role -- fill role_checked")
        if not r["overseas"]:
            print(f"  CHECK: {r['short']} {r['name']}: passport unknown -- fill overseas_checked")
    unmatched = [k for k in kept if not ((k.get("person_id_checked") or k.get("person_id"))
                 in {r["person_id"] for r in roster if r["person_id"]} or any(same_name(k, r) for r in roster))]
    for k in unmatched:
        print(f"  CHECK: {k['short']} {k['name']} is in a 2027 squad but on no 2026 roster -- "
              "a name the two pages spell differently? (set include=n on his released row)")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--retained", action="store_true")
    ap.add_argument("--birth-dates", action="store_true")
    ap.add_argument("--released", action="store_true")
    a = ap.parse_args(argv)
    if a.birth_dates:
        do_birth_dates()
    if a.retained:
        do_retained()
    if a.released:
        do_released()
    if not (a.birth_dates or a.retained or a.released):
        ap.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
