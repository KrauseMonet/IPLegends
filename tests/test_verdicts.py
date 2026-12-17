"""The IPL 2027 auction verdicts: hand-written prose whose every IPL number is the archive's [A389].

A verdict quotes an IPL figure as `{{shown|key}}`; `tools.verdict_figures` works each key out
from the database into `web/verdicts/figures.json`, and `tools.build_verdicts` refuses a page
whose shown text differs. These tests read the committed sources, the figures file and the
built pages, so they need no database (whether the figures file still matches the archive is
`tools.verdict_figures --check`, a deploy gate that needs the local database).
"""
from __future__ import annotations

import csv
import json
import pathlib
import re

import pytest

from tools import build_verdicts as bv
from tools import verdict_figures as vf

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
FIGS = json.loads(vf.FIGURES.read_text())
SLUGS = [t.lower() for t in bv.TEAMS] + [bv.CALLS]


def test_every_committed_page_is_what_the_sources_build():
    pages = bv.build()
    assert len(pages) == 11
    for path, text in pages.items():
        assert path.exists() and path.read_text() == text, f"stale: {path.name} -- run tools.build_verdicts"


def test_the_figures_file_holds_exactly_the_keys_the_pages_quote():
    assert set(FIGS) == set(vf.keys_in()), set(FIGS) ^ set(vf.keys_in())
    assert len(FIGS) >= 250              # the verdicts really are built on the archive


def test_a_figure_typed_wrong_stops_the_build():
    figs = {"phase:bat:pp:KKR:rate": "8.91"}
    assert bv.resolve("scored {{8.91|phase:bat:pp:KKR:rate}} an over", figs, "t") == "scored 8.91 an over"
    with pytest.raises(bv.VerdictError, match="archive says '8.91'"):
        bv.resolve("scored {{8.19|phase:bat:pp:KKR:rate}} an over", figs, "t")
    with pytest.raises(bv.VerdictError, match="no figure"):
        bv.resolve("{{9|phase:bat:pp:MI:rate}}", figs, "t")


def test_a_silent_claim_shows_nothing_and_is_still_checked():
    figs = {"phase:bowl:mid:KKR:rank": "1"}
    assert bv.resolve("the best{{!1|phase:bowl:mid:KKR:rank}}.", figs, "t") == "the best."
    with pytest.raises(bv.VerdictError, match="asserts '2'"):
        bv.resolve("second best{{!2|phase:bowl:mid:KKR:rank}}.", figs, "t")


def test_a_half_written_figure_is_refused():
    with pytest.raises(bv.VerdictError):
        bv.resolve("scored {{8.91}} an over", {}, "t")


def test_modifiers():
    assert vf.modify("9", ["w"]) == "nine"
    assert vf.modify("9", ["W"]) == "Nine"
    assert vf.modify("-19", ["abs"]) == "19"
    assert vf.modify("10.26", ["1"]) == "10.3"
    assert vf.modify("14.6", ["0"]) == "15"
    assert vf.modify("27", ["w"]) == "27"          # past twenty, digits
    with pytest.raises(KeyError):
        vf.modify("1", ["x"])


def test_every_team_has_a_grade_an_in_short_and_a_call():
    verdicts = {v.code: v for v in bv.load()}
    assert set(verdicts) == set(bv.TEAMS) | {bv.CALLS}
    for code in bv.TEAMS:
        v = verdicts[code]
        assert re.fullmatch(r"[A-F][+−-]?", v.grade), code
        assert v.short and v.call, code


def test_the_calls_agree_with_the_predictions_table():
    """The table on Paul's page and each team's own call name the same finishing place."""
    calls = (vf.SOURCE / "pauls-calls.md").read_text()
    order = re.findall(r"^\| (\d+) \| \[[^\]]+\]\(([a-z]+)\.md\) \|", calls, re.M)
    assert [int(n) for n, _ in order] == list(range(1, 11))
    words = {1: "1st", 2: "2nd", 3: "3rd"}
    for n, slug in order:
        call = next(v.call for v in bv.load() if v.slug == slug)
        assert call.startswith(words.get(int(n), f"{n}th")), (slug, call)


def test_each_likely_twelve_is_the_one_in_the_twelves_file():
    """The table on a page and `auction_2027_xii.csv` list the same twelve, in the same order."""
    rows = list(csv.DictReader(open(ROOT / "etl" / "overrides" / "auction_2027_xii.csv")))
    for code in bv.TEAMS:
        md = (vf.SOURCE / f"{code.lower()}.md").read_text()
        block = md.split("## Likely XI and Impact Player", 1)[1].split("\n\n")[1]
        names = [re.sub(r"\*\*|★", "", l.split("|")[2]).strip() for l in block.splitlines()[2:]]
        want = [r["name"] for r in rows if r["team"] == code]
        assert names == want, (code, names, want)


def test_every_page_is_routed_and_in_the_sitemap():
    vercel = (ROOT / "vercel.json").read_text()
    route = re.search(r'"src": "/ipl-auction-2027/\(([^)]+)\)"', vercel).group(1).split("|")
    assert sorted(route) == sorted(SLUGS)
    sitemap = (STATIC / "sitemap.xml").read_text()
    for slug in SLUGS:
        assert f"/ipl-auction-2027/{slug}</loc>" in sitemap, slug
    from fastapi.testclient import TestClient
    from web.app import app
    client = TestClient(app)
    for slug in SLUGS:
        assert client.get(f"/ipl-auction-2027/{slug}").status_code == 200, slug
    assert client.get("/ipl-auction-2027/nobody").status_code == 404
    assert client.get("/ipl-auction-2027/predict").status_code == 200   # the game is not shadowed


def test_the_hub_links_every_verdict():
    hub = (STATIC / "ipl-auction-2027.html").read_text()
    for slug in SLUGS:
        assert f'href="/ipl-auction-2027/{slug}"' in hub, slug


def test_links_between_verdicts_become_pages():
    for p in sorted((STATIC / "ipl-auction-2027").glob("*.html")):
        t = p.read_text()
        assert ".md)" not in t and '.md"' not in t, p.name
        assert "{{" not in t and "}}" not in t, p.name


def test_no_real_player_is_given_a_pronoun():
    """The site never gives a real player a pronoun (A228, A315); URLs are left alone."""
    pron = re.compile(r"\b(he|him|his|himself|she|her|hers|herself)\b", re.I)
    for p in sorted(vf.SOURCE.glob("*.md")):
        for line in p.read_text().splitlines():
            text = re.sub(r"\(https?://[^)]+\)|\{\{[^}]+\}\}", "", line)
            assert not pron.search(text), (p.name, line[:120])


def test_a_team_page_without_its_grade_or_call_does_not_build(tmp_path):
    good = "# Kolkata Knight Riders: a headline\n\n**Grade: B** · Spent a lot\n\n**In short:** fine.\n\n**Paul says: 6th.**\n"
    (tmp_path / "kkr.md").write_text(good)
    assert bv.read("KKR", {}, tmp_path).grade == "B"
    (tmp_path / "kkr.md").write_text(good.replace("**Grade: B** · Spent a lot\n\n", ""))
    with pytest.raises(bv.VerdictError, match="Grade"):
        bv.read("KKR", {}, tmp_path)
    (tmp_path / "kkr.md").write_text(good.replace("**Paul says: 6th.**\n", ""))
    with pytest.raises(bv.VerdictError, match="Paul says"):
        bv.read("KKR", {}, tmp_path)
