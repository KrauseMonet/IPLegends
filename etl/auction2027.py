"""The OFFICIAL IPL 2027 Player Auction list, from the BCCI's own PDF of 3 December 2026.

    uv run python -m etl.auction2027 --pdf PATH   # transcribe the PDF and link every player
    uv run python -m etl.auction2027 --check      # the committed file against the release

[A355] The BCCI's media advisory "TATA IPL 2027 Player Auction List Announced" (iplt20.com,
3 December 2026) links a PDF of the 282 players who go under the hammer on 16 December, in
calling order, with each player's set, country, date of birth, role, caps, 2026 team, capped
status and reserve price. This module transcribes that PDF, row for row, into
`etl/overrides/auction_2027_official.csv`, and checks the result against the totals the
advisory states in words (`RELEASE`), which is a check against the source rather than against
our own reading of it.

**A player is linked to the archive on two keys, never on a name alone** (CLAUDE.md, A252):
his name must match exactly one IPL player's (Wikipedia's name or the archive's), AND either
the date of birth agrees with `birth_dates.csv` (dates taken only where Wikidata and
Wikipedia agree, A296) or, where we hold no date, the PDF itself records IPL appearances. A
name that matches nobody keeps no record; a player the PDF credits with IPL appearances who
links to nobody is reported, never guessed. `NAME_ALIASES` holds the spellings that differ
from ours, each one hand-checked against the player's own record.

`person_id_checked` is the decision column: blank keeps the link the rule made, a person id
replaces it, `none` removes it. Everything else is evidence, refreshed on every run (A30).
"""
from __future__ import annotations

import collections
import sys
import unicodedata
from pathlib import Path

from etl.derive_people import OVERRIDES, merge_override, read_override, report_merge

OFFICIAL_CSV = OVERRIDES / "auction_2027_official.csv"
BIRTH_CSV = OVERRIDES / "birth_dates.csv"
SOURCE = ("BCCI media advisory 'TATA IPL 2027 Player Auction List Announced', 2026-12-03, "
          "iplt20.com: TATA_IPL_2027_Auction_List_3rd_December.pdf")

# The totals the advisory states, in its own words. The transcription must reproduce them.
RELEASE = {
    "players": 282,
    "indian": 208,
    "overseas": 74,
    "associate": 2,
    "status": {("Indian", "Capped"): 12, ("Overseas", "Capped"): 64,
               ("Indian", "Uncapped"): 196, ("Overseas", "Uncapped"): 10},
    "reserve": {200: 25, 150: 7, 125: 2, 100: 16, 75: 26, 50: 6, 40: 4, 30: 196},
}

# Names in the PDF that are spelled differently in the archive, each checked by hand against
# our own released list (`released_2027.csv`), where the player is already linked by his
# 2026 team and salary.
NAME_ALIASES = {
    "Allah Mohammad Ghazanfar": "9ca68676",   # 'Allah Ghazanfar', released by MI (A346)
    "Aman Khan": "378daa89",                  # 'Aman Hakim Khan', released by CSK (A346)
}

COLUMNS = ["sr", "set_no", "set", "first_name", "surname", "name", "country", "state",
           "birth_date", "age", "specialism", "batting", "bowling", "test_caps", "odi_caps",
           "t20i_caps", "ipl_caps", "team_2026", "ipl_2026", "status", "reserve_lakh",
           "person_id", "how", "source", "person_id_checked", "note"]


def norm(name: str) -> str:
    """A name compared without accents, case, dots or hyphens."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(plain.lower().replace("-", " ").replace(".", " ").replace("'", "").split())


def iso(ddmmyyyy: str) -> str:
    d, m, y = ddmmyyyy.split("/")
    return f"{y}-{m}-{d}"


def read_pdf(path: Path) -> list[dict]:
    """Every player row of the PDF's tables, as the PDF prints it."""
    import pdfplumber                          # dev dependency: needed only to transcribe

    rows = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for cells in table:
                    cells = ["" if c is None else " ".join(c.split()) for c in cells]
                    if not cells or not cells[0].isdigit():
                        continue               # the header row, repeated on each page
                    if len(cells) < 20:
                        raise ValueError(f"row {cells[0]} has {len(cells)} cells, not 21")
                    rows.append({
                        "sr": cells[0], "set_no": cells[1], "set": cells[2],
                        "first_name": cells[3], "surname": cells[4],
                        "name": " ".join(p for p in (cells[3], cells[4]) if p),
                        "country": cells[5], "state": cells[6],
                        "birth_date": iso(cells[7]), "age": cells[8],
                        "specialism": cells[9], "batting": cells[10], "bowling": cells[11],
                        "test_caps": cells[12], "odi_caps": cells[13], "t20i_caps": cells[14],
                        "ipl_caps": cells[15], "team_2026": cells[16], "ipl_2026": cells[17],
                        "status": cells[18], "reserve_lakh": cells[19],
                    })
    return rows


def link(rows: list[dict], people: list[tuple[str, str, str]], births: dict[str, str]) -> None:
    """Set `person_id` and `how` on each row by the two-key rule in the module docstring."""
    by_name: dict[str, set[str]] = collections.defaultdict(set)
    for pid, shown, archived in people:
        by_name[norm(shown)].add(pid)
        by_name[norm(archived)].add(pid)
    for r in rows:
        r["source"] = SOURCE
        played = r["ipl_caps"] not in ("", "0")
        if r["name"] in NAME_ALIASES:
            r["person_id"], r["how"] = NAME_ALIASES[r["name"]], "alias"
            continue
        found = by_name.get(norm(r["name"]), set())
        agree = [p for p in found if births.get(p) == r["birth_date"]]
        if len(agree) == 1:
            r["person_id"], r["how"] = agree[0], "name+dob"
        elif len(found) == 1 and played and next(iter(found)) not in births:
            r["person_id"], r["how"] = next(iter(found)), "name+ipl"
        elif found and not played and all(births.get(p) for p in found):
            # Anirudh Singh (b. 2002) is not the 2010 player born in 1980; Lalit Yadav of
            # Odisha (b. 1995) is not Delhi Capitals' (b. 1997).
            r["person_id"], r["how"] = "", "no ipl record: a namesake born on another date"
        elif found:
            r["person_id"], r["how"] = "", "unlinked: name matches but dob or record disagrees"
        elif played:
            r["person_id"], r["how"] = "", "unlinked: ipl caps but no archive match"
        else:
            r["person_id"], r["how"] = "", "no ipl record"


def check(rows: list[dict]) -> list[str]:
    """What disagrees with the release's own totals, or with itself. Empty means all agree."""
    bad = []
    if [int(r["sr"]) for r in rows] != list(range(1, len(rows) + 1)):
        bad.append("serial numbers are not 1..N in order")
    if len(rows) != RELEASE["players"]:
        bad.append(f"{len(rows)} players, the release says {RELEASE['players']}")
    indian = sum(r["country"] == "India" for r in rows)
    if (indian, len(rows) - indian) != (RELEASE["indian"], RELEASE["overseas"]):
        bad.append(f"{indian} Indian / {len(rows) - indian} overseas")
    if sum(r["status"] == "Associate" for r in rows) != RELEASE["associate"]:
        bad.append("Associate players disagree")
    status = collections.Counter(
        ("Indian" if r["country"] == "India" else "Overseas",
         "Capped" if r["status"] == "Capped" else "Uncapped") for r in rows)
    if dict(status) != RELEASE["status"]:
        bad.append(f"capped/uncapped {dict(status)}")
    reserve = collections.Counter(int(r["reserve_lakh"]) for r in rows)
    if dict(reserve) != RELEASE["reserve"]:
        bad.append(f"reserve prices {dict(reserve)}")
    sets = [int(r["set_no"]) for r in rows]
    if sets != sorted(sets) or sorted(set(sets)) != list(range(1, max(sets) + 1)):
        bad.append("sets are not called 1..N in order")
    linked = [r["person_id"] for r in rows if r["person_id"]]
    if len(linked) != len(set(linked)):
        bad.append("a person is linked twice")
    for r in rows:
        if r["ipl_caps"] not in ("", "0") and not decided(r):
            bad.append(f"{r['name']} has IPL caps and no archive link")
    return bad


def decided(r: dict) -> str:
    """The person id a row ends up with: the hand decision if there is one, else the rule's."""
    hand = r.get("person_id_checked", "")
    if hand == "none":
        return ""
    return hand or r["person_id"]


def people_from_db() -> list[tuple[str, str, str]]:
    from etl.db import connect
    with connect() as conn:
        return conn.execute(
            "select person_id, coalesce(display_name, primary_name), primary_name from people"
        ).fetchall()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check"]:
        bad = check(read_override(OFFICIAL_CSV))
        for b in bad:
            print(" ", b)
        print("official list agrees with the release" if not bad else "official list DISAGREES")
        sys.exit(1 if bad else 0)
    if argv[:1] != ["--pdf"] or len(argv) != 2:
        sys.exit(__doc__)
    rows = read_pdf(Path(argv[1]))
    births = {r["person_id"]: r["birth_date"] for r in read_override(BIRTH_CSV) if r["birth_date"]}
    link(rows, people_from_db(), births)
    report_merge(OFFICIAL_CSV,
                 merge_override(OFFICIAL_CSV, COLUMNS, rows, key=("sr",), decided="person_id_checked"))
    final = read_override(OFFICIAL_CSV)
    print(collections.Counter(r["how"] for r in final))
    bad = check(final)
    for b in bad:
        print(" ", b)
    print("official list agrees with the release" if not bad else "official list DISAGREES")


if __name__ == "__main__":
    main()
