"""Write the IPL 2027 auction verdicts: a page a franchise, and Paul's calls [A389].

    uv run python -m tools.build_verdicts           # (re)write web/static/ipl-auction-2027/*.html
    uv run python -m tools.build_verdicts --check   # exit 1 if a committed page is stale

WHAT. After the auction of 16 December 2026, a verdict on each franchise's buys -- the 2026
season it was mending, a grade, its likely twelve, a paragraph on every player it bought,
what the archive cannot see, and a prediction -- and one page of predictions for the season.
Written by hand in `web/verdicts/*.md`, by research rather than by the match engine, which the
owner set aside for this.

FIGURES. Every IPL number in the text is written `{{shown|key}}` and must equal the figure
`tools.verdict_figures` worked out from the archive for that key (`web/verdicts/figures.json`).
A page whose number disagrees does not build. Figures from outside the IPL archive are plain
text with a source. No database here, so `--check` runs anywhere; `tools.verdict_figures
--check` is the gate that the figures themselves still match the archive.

FORMAT. A small markdown: `# Title` (the page's heading, `Team name: headline`), a
`**Grade: X** · ...` line, then `##`/`###` headings, paragraphs, `- ` and `1. ` lists, `|`
tables, **bold** and [links](/...). Plain HTML out, as the articles (A306), so a crawler reads
it all; the shell is filled and the assets stamped here (`tools.build_history.finish_page`).
"""
from __future__ import annotations

import html
import json
import pathlib
import re
import sys
from dataclasses import dataclass

from game import auction as au
from tools.build_announcements import inline
from tools.build_history import STATIC, esc, page
from tools.verdict_figures import FIGURES, PLACEHOLDER, SOURCE
from web.crests import crest_url

OUT = STATIC / "ipl-auction-2027"
BASE = "/ipl-auction-2027"
TEAMS = ("CSK", "DC", "GT", "KKR", "LSG", "MI", "PBKS", "RCB", "RR", "SRH")
CALLS = "pauls-calls"
NAMES = dict(au.FRANCHISES)
GRADE = re.compile(r"^\*\*Grade: ([A-F][+−-]?)\*\* · (.+)$")


class VerdictError(ValueError):
    pass


@dataclass(frozen=True)
class Verdict:
    code: str            # CSK, or "pauls-calls" for the predictions page
    title: str           # the whole # line
    grade: str | None
    money: str | None
    body: str            # markdown after the title and grade, figures resolved
    short: str           # the "In short" sentence, plain text
    call: str            # "Paul says: ..." plain text

    @property
    def slug(self) -> str:
        return self.code.lower()

    @property
    def path(self) -> str:
        return f"{BASE}/{self.slug}"

    @property
    def headline(self) -> str:
        return self.title.partition(": ")[2] or self.title


# --------------------------------------------------------------------------- figures

def resolve(text: str, figures: dict[str, str], name: str) -> str:
    """Replace every {{shown|key}} with `shown`, having checked it is the archive's figure."""
    bad = []

    def sub(m: re.Match) -> str:
        shown, key = m.group(1), m.group(2).strip()
        silent = shown.startswith("!")          # {{!1|key}}: assert, show nothing
        want = shown[1:] if silent else shown
        if key not in figures:
            bad.append(f"{name}: no figure for {key!r} (run tools.verdict_figures)")
        elif figures[key] != want:
            bad.append(f"{name}: {'asserts' if silent else 'shows'} {want!r} but the archive says {figures[key]!r} for {key}")
        return "" if silent else shown
    out = PLACEHOLDER.sub(sub, text)
    if bad:
        raise VerdictError("\n".join(bad))
    if "{{" in out or "}}" in out:
        raise VerdictError(f"{name}: a figure is not written as {{{{shown|key}}}}")
    return out


# --------------------------------------------------------------------------- reading

def plain(md: str) -> str:
    """Markdown to one line of plain text, for descriptions and cards."""
    md = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)
    return re.sub(r"\s+", " ", md.replace("**", "")).strip()


def read(code: str, figures: dict[str, str], source: pathlib.Path = SOURCE) -> Verdict:
    name = f"{code.lower()}.md"
    text = resolve((source / name).read_text(), figures, name)
    lines = text.strip().splitlines()
    if not lines or not lines[0].startswith("# "):
        raise VerdictError(f"{name}: must open with a # title")
    title = lines[0][2:].strip()
    rest = lines[1:]
    grade = money = None
    for i, line in enumerate(rest):
        if line.strip():
            m = GRADE.match(line.strip())
            if m:
                grade, money = m.group(1), m.group(2)
                rest = rest[i + 1:]
            break
    if code != CALLS and grade is None:
        raise VerdictError(f"{name}: no **Grade: X** line under the title")
    body = "\n".join(rest).strip()
    short = next((plain(l.partition("**In short:**")[2]) for l in rest if l.startswith("**In short:**")), "")
    call = next((plain(l).removeprefix("Paul says:").strip().rstrip(".") for l in rest
                 if l.startswith("**Paul says:")), "")
    if code != CALLS and not (short and call):
        raise VerdictError(f"{name}: needs an **In short:** line and a **Paul says:** call")
    return Verdict(code, title, grade, money, body, short, call)


def load(source: pathlib.Path = SOURCE, figures_path: pathlib.Path = FIGURES) -> list[Verdict]:
    figures = json.loads(figures_path.read_text())
    return [read(c, figures, source) for c in (*TEAMS, CALLS)]


# --------------------------------------------------------------------------- rendering

def link(md: str) -> str:
    """Links between verdicts are written by file name; on the site they are pages."""
    md = re.sub(r"\]\((?:paul|pauls-calls)\.md\)", f"]({BASE}/{CALLS})", md)
    return re.sub(r"\]\(([a-z]+)\.md\)", lambda m: f"]({BASE}/{m.group(1)})", md)


def table(lines: list[str]) -> str:
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in lines]
    if len(rows) < 2 or not all(set(c) <= set("-: ") for c in rows[1]):
        raise VerdictError("a table needs a header row and a --- row")
    head, body = rows[0], rows[2:]
    th = "".join(f"<th>{inline(c)}</th>" for c in head)
    tr = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body)
    return f'<div class="hx-scroll"><table class="hx-table vd-table"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def render(md: str) -> str:
    out = []
    for block in [b.strip() for b in re.split(r"\n\s*\n", link(md)) if b.strip()]:
        lines = block.splitlines()
        if block.startswith("### "):
            out.append(f"<h3>{inline(block[4:].strip())}</h3>")
        elif block.startswith("## "):
            out.append(f"<h2>{inline(block[3:].strip())}</h2>")
        elif all(l.startswith("|") for l in lines):
            out.append(table(lines))
        elif all(l.startswith("- ") for l in lines):
            out.append("<ul>" + "".join(f"<li>{inline(l[2:].strip())}</li>" for l in lines) + "</ul>")
        elif all(re.match(r"\d+\. ", l) for l in lines):
            out.append("<ol>" + "".join(f"<li>{inline(l.split('. ', 1)[1].strip())}</li>" for l in lines) + "</ol>")
        elif block.startswith("Sources:"):
            out.append(f'<p class="vd-sources">{inline(" ".join(lines))}</p>')
        else:
            out.append(f"<p>{inline(' '.join(l.strip() for l in lines))}</p>")
    return "\n".join(out)


def crest(code: str, size: int = 56) -> str:
    url = crest_url(NAMES[code])
    return (f'<img class="vd-crest" src="{url}" alt="" width="{size}" height="{size}" loading="lazy">'
            if url else "")


def strip(current: str | None) -> str:
    """The ten franchises and the predictions, linked, on every page."""
    cells = []
    for code in TEAMS:
        on = ' aria-current="page"' if code == current else ""
        cells.append(f'<a class="vd-pill crest-{code}"{on} href="{BASE}/{code.lower()}">{crest(code, 22)}<span>{code}</span></a>')
    on = ' aria-current="page"' if current == CALLS else ""
    cells.append(f'<a class="vd-pill vd-pill-calls"{on} href="{BASE}/{CALLS}"><span>Paul\'s calls</span></a>')
    return f'    <nav class="vd-strip" aria-label="Auction verdicts">{"".join(cells)}</nav>\n'


def grade_cls(grade: str) -> str:
    return "vd-g" + grade[0].lower()


def team_page(v: Verdict) -> str:
    head = (f'    <div class="vd-head crest-{v.code}">{crest(v.code, 72)}'
            f'<div class="vd-grade {grade_cls(v.grade)}" aria-label="Grade {esc(v.grade)}">{esc(v.grade)}</div>'
            f'<div class="vd-meta"><b>{esc(NAMES[v.code])}</b><span>{esc(v.money)}</span>'
            f'<span class="vd-call">Paul says: {esc(v.call)}</span></div></div>\n')
    body = (strip(v.code) + head + '    <section class="hx-sec vd-body">\n' + render(v.body) + "\n    </section>\n"
            + f'    <p class="vd-back"><a href="{BASE}">← The IPL 2027 auction hub</a> · '
            f'<a href="{BASE}/{CALLS}">Paul\'s calls for the season →</a></p>\n')
    return page(v.path, f"{NAMES[v.code]}: IPL 2027 auction verdict",
                f"{NAMES[v.code]} at the IPL 2027 auction, grade {v.grade}: {v.short}",
                f"IPL 2027 AUCTION · {NAMES[v.code].upper()}", v.headline[:1].upper() + v.headline[1:],
                body, subnav="")


def calls_page(v: Verdict, teams: list[Verdict]) -> str:
    cards = "".join(
        f'<a class="vd-card crest-{t.code}" href="{t.path}">{crest(t.code, 40)}'
        f'<span class="vd-card-grade {grade_cls(t.grade)}">{esc(t.grade)}</span>'
        f'<b>{esc(t.code)}</b><span>{esc(t.call)}</span></a>' for t in teams)
    body = (strip(CALLS) + '    <section class="hx-sec vd-body">\n' + render(v.body) + "\n    </section>\n"
            + f'    <section class="hx-sec"><h2>Every team\'s verdict</h2><div class="vd-cards">{cards}</div></section>\n'
            + f'    <p class="vd-back"><a href="{BASE}">← The IPL 2027 auction hub</a></p>\n')
    return page(f"{BASE}/{CALLS}", "Paul's calls for IPL 2027",
                "Our predictions for IPL 2027 after the auction: the table, the playoffs, the champion, "
                "the Orange and Purple Caps, and five more calls.",
                "IPL 2027 · PREDICTIONS", "Paul's calls for IPL 2027", body, subnav="")


def hub_section(verdicts: list[Verdict] | None = None) -> str:
    """The verdicts, as a block at the top of the auction hub."""
    verdicts = verdicts if verdicts is not None else load()
    teams = [v for v in verdicts if v.code != CALLS]
    cards = "".join(
        f'<a class="vd-card crest-{t.code}" href="{t.path}">{crest(t.code, 40)}'
        f'<span class="vd-card-grade {grade_cls(t.grade)}">{esc(t.grade)}</span>'
        f'<b>{esc(NAMES[t.code])}</b><span>{esc(t.headline[:1].upper() + t.headline[1:])}</span></a>' for t in teams)
    return ('    <section class="hx-sec vd-hub"><h2>The verdicts</h2>'
            '<p>The auction is done. A grade for every franchise, its likely twelve, a paragraph on '
            f'every player it bought, and how we think the season goes. <a href="{BASE}/{CALLS}">'
            'Paul\'s calls: the table, the playoffs and the caps →</a></p>'
            f'<div class="vd-cards">{cards}</div></section>\n')


def build(source: pathlib.Path = SOURCE, figures_path: pathlib.Path = FIGURES) -> dict[pathlib.Path, str]:
    verdicts = load(source, figures_path)
    teams = [v for v in verdicts if v.code != CALLS]
    calls = next(v for v in verdicts if v.code == CALLS)
    out = {OUT / f"{v.slug}.html": team_page(v) for v in teams}
    out[OUT / f"{CALLS}.html"] = calls_page(calls, teams)
    return out


def main(check: bool = False) -> int:
    pages = build()
    if check:
        stale = [p.name for p, t in pages.items() if not p.exists() or p.read_text() != t]
        extra = [p.name for p in OUT.glob("*.html") if p not in pages]
        if stale or extra:
            print("stale verdict pages: " + ", ".join(stale + extra) + " -- run uv run python -m tools.build_verdicts")
            return 1
        print(f"verdict pages current ({len(pages)})")
        return 0
    OUT.mkdir(exist_ok=True)
    for p, t in pages.items():
        p.write_text(t)
    print(f"wrote {len(pages)} verdict pages to {OUT.relative_to(STATIC.parent.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv))
