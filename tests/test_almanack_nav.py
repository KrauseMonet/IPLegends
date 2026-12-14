"""[A383] The Almanack's navigation: its own bar on every Almanack page, the hub in three tiers
with previews that agree with the tools they preview, and the player page's jump bar.

Each preview is checked against the page of the tool it previews, not against the code that
wrote it, so a preview that drifted from its tool fails here rather than quietly advertising an
answer the tool would not give.
"""

from __future__ import annotations

import html as htmllib
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from tools import build_almanack as B

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
PARTIALS = ROOT / "web" / "partials"
BAR = (PARTIALS / "almanacknav.html").read_text()

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def url_of(page: pathlib.Path) -> str:
    rel = page.relative_to(STATIC).with_suffix("").as_posix()
    return "/" if rel == "index" else "/" + rel


def node(script: str):
    src = (STATIC / "common.js").read_text()
    body = re.search(r"function navMatches\(spec, path\)\{[\s\S]*?\n\}", src).group(0)
    alm = (STATIC / "almanack.js").read_text()
    cur = re.search(r"function alJumpCurrent\(tops, line, atEnd\)\{[\s\S]*?\n\}", alm).group(0)
    out = subprocess.run(["node", "-e", f"{body}\n{cur}\nconsole.log(JSON.stringify({script}))"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def top_spec() -> str:
    links = re.findall(r'data-match="([^"]+)">([^<]+)</a>', (PARTIALS / "nav.html").read_text())
    return {text: m for m, text in links}["Almanack"]


def bar_items() -> list[tuple[str, str]]:
    return re.findall(r'<a href="([^"]+)" data-match="([^"]+)"', BAR)


def pages() -> list[pathlib.Path]:
    return [p for p in sorted(STATIC.rglob("*.html")) if p.name != "offline.html"]


# --------------------------------------------------------------------------- the bar

@needs_node
def test_every_almanack_page_carries_the_bar_and_no_other_page_does():
    """'Almanack page' means a page the top bar lights Almanack on, so the two bars cannot
    disagree about where the Almanack is."""
    all_pages = pages()
    urls = [url_of(p) for p in all_pages]
    lit = node(f"{json.dumps(urls)}.map(u => navMatches({json.dumps(top_spec())}, u))")
    assert sum(lit) > 900                                  # the player pages are in it
    for page, on in zip(all_pages, lit):
        has = "<!-- shell:almanacknav -->" in page.read_text()
        assert has == on, url_of(page)


@needs_node
def test_exactly_one_item_of_the_almanack_bar_is_lit_on_each_almanack_page():
    urls = [url_of(p) for p in pages()]
    specs = [m for _u, m in bar_items()]
    counts = node(f"{json.dumps(urls)}.filter(u => navMatches({json.dumps(top_spec())}, u))"
                  f".map(u => [u, {json.dumps(specs)}.filter(s => navMatches(s, u)).length])")
    assert counts
    for url, n in counts:
        assert n == 1, (url, n)


@needs_node
def test_the_almanacks_own_front_page_lights_only_on_itself():
    """'=/almanack' is an exact match: without it 'The Almanack' would light on every player page."""
    assert node('[navMatches("=/almanack", "/almanack"), navMatches("=/almanack", "/almanack/players/x"),'
                ' navMatches("/almanack", "/almanack/players/x")]') == [True, False, True]


def served(url: str) -> bool:
    """A path vercel.json serves. Production pages come from there (A105); the app's own
    `/almanack/{name}` route would match any name at all, so it cannot answer this."""
    # vercel.json ends in catch-alls ('/(.*)': headers, the 404); they answer everything
    return any(re.fullmatch(r["src"], url) for r in json.loads((ROOT / "vercel.json").read_text())["routes"]
               if r["src"] != "/(.*)")


def test_every_link_in_the_almanack_bar_is_served():
    for url, _m in bar_items():
        assert served(url), url
    assert not served("/almanack/replays") and not served("/almanack/no-such-page/x")   # it can say no


def test_the_bar_reaches_every_tool_and_section_the_hub_offers():
    hub = (STATIC / "almanack.html").read_text()
    hub_links = set(re.findall(r'<a class="al-(?:tool|link)" href="([^"?]+)', hub))
    reachable = {u for u, _m in bar_items()} | {"/teams", "/records", "/guides/ratings"}
    assert hub_links and hub_links <= reachable | {"/almanack/replay"}


# --------------------------------------------------------------------------- the hub

def hub() -> str:
    return (STATIC / "almanack.html").read_text()


def test_the_hub_leads_with_the_tools_then_browse_then_read():
    order = re.findall(r"<h2>([^<]+)</h2>", hub())
    assert order == ["Ask the data", "Browse the record", "Read", "The records that stand",
                     "The leaderboards", "Did you know"]


def test_the_tools_row_is_the_four_tools_in_order_each_with_a_preview():
    tools = hub().split('class="al-tools"', 1)[1].split("</section>", 1)[0]
    hrefs = re.findall(r'<a class="al-tool" href="([^"]+)"', tools)
    assert [h.split("?")[0] for h in hrefs] == ["/almanack/explorer", "/almanack/compare",
                                                "/almanack/replay", "/almanack/head-to-head"]
    assert tools.count('class="al-pv"') == 4


def text_of(fragment: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def test_the_explorer_preview_is_the_top_of_the_explorers_own_worked_example():
    title, _s, q, _n = B.EXP.EXAMPLES[B.EXPLORER_PREVIEW]
    explorer = (STATIC / "almanack" / "explorer.html").read_text()
    table = explorer.split(f"<h3>{htmllib.escape(title, quote=False)}</h3>", 1)[1].split("</table>", 1)[0]
    head = [text_of(h) for h in re.findall(r"<th[^>]*>(.*?)</th>", table)]
    col = head.index(B.EXP.SORT_KEY[q["sort"]])
    rows = [[text_of(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", r)]
            for r in re.findall(r"<tr>(.*?)</tr>", table.split("<tbody>", 1)[1])][:B.PREVIEW_ROWS]
    pv = hub().split('href="/almanack/explorer?', 1)[1].split("</a>", 1)[0]
    got = [(text_of(n), text_of(v)) for n, v in re.findall(r"<li><span>(.*?)</span><b>(.*?)</b></li>", pv)]
    assert got == [(r[0], r[col]) for r in rows]


def test_the_explorer_tile_opens_the_question_it_previews():
    _t, _s, q, _n = B.EXP.EXAMPLES[B.EXPLORER_PREVIEW]
    href = htmllib.unescape(re.search(r'<a class="al-tool" href="(/almanack/explorer\?[^"]+)"', hub()).group(1))
    got = dict(kv.split("=") for kv in href.split("?", 1)[1].split("&"))
    assert got == {k: str(v) for k, v in q.items()}


def test_the_compare_preview_shows_the_compare_pages_own_career_runs():
    pv = hub().split('href="/almanack/compare?', 1)[1].split("</a>", 1)[0]
    shown = [(text_of(n), int(v.replace(",", ""))) for n, v in
             re.findall(r'<div class="al-pv-vs[^"]*"><span>(.*?)</span><i[^>]*></i><b>([\d,]+)</b>', pv)]
    players = json.loads((STATIC / "almanack" / "compare.json").read_text())["players"]
    assert shown == [(players[s]["name"], players[s]["runs"]) for s in B.CMP.DEFAULT]


def test_the_replay_preview_is_the_last_final_on_the_replay_page():
    replay = (STATIC / "almanack" / "replay.html").read_text()
    last = re.findall(r'<li><a href="(/almanack/replay\?m=\d+)">(\d{4}): ([^<]+)</a></li>', replay)[-1]
    href, year, line = last
    m = re.search(r'<a class="al-tool" href="([^"]+)"><i>[^<]*</i><b>Match replays</b>.*?<em>The (\d{4}) final</em>'
                  r'<p class="al-pv-line">([^<]+)</p>', hub())
    assert m and (m.group(1), m.group(2), htmllib.unescape(m.group(3))) == (href, year, htmllib.unescape(line))


def test_the_head_to_head_preview_is_the_longest_rivalry_on_its_page():
    h2h = (STATIC / "almanack" / "head-to-head.html").read_text()
    table = h2h.split("<h3>The longest rivalries</h3>", 1)[1].split("</table>", 1)[0]
    first = [text_of(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", table.split("<tbody>", 1)[1].split("</tr>", 1)[0])]
    bat, bowl, balls, runs, _sr, out = first
    pv = hub().split('<a class="al-tool" href="/almanack/head-to-head"', 1)[1].split("</a>", 1)[0]
    assert text_of(re.search(r'<p class="al-pv-line">(.*?)</p>', pv).group(1)) == f"{bat} against {bowl}"
    assert re.findall(r"<span><b>(\d+)</b>", pv) == [balls, runs, out]


# --------------------------------------------------------------------------- the jump bar

def sec(h: str) -> str:
    return B.section(h, "<p>x</p>")


def test_jump_bar_marks_the_first_present_heading_of_each_group():
    body = sec("The career") + sec("Season by season") + sec("Bowling") + sec("Dismissals") + sec("Rivals")
    out, bar = B.jump_bar(body)
    assert re.findall(r'<section class="hx-sec" id="([a-z]+)">\s*<h2>([^<]+)', out) == [
        ("overview", "The career"), ("seasons", "Season by season"), ("discipline", "Bowling"),
        ("order", "Dismissals"), ("rivals", "Rivals")]
    assert re.findall(r'<a href="#([a-z]+)">([^<]+)</a>', htmllib.unescape(bar)) == [
        ("overview", "Overview"), ("seasons", "Seasons"), ("discipline", "Bowling"),
        ("order", "Dismissals"), ("rivals", "Rivals")]


def test_a_group_with_every_heading_takes_its_joint_label_and_links_its_first_heading():
    body = sec("The career") + sec("Season by season") + sec("Batting") + sec("Bowling") \
        + sec("Where in the order") + sec("Dismissals") + sec("Rivals") + sec("Head to head")
    out, bar = B.jump_bar(body)
    labels = dict(re.findall(r'<a href="#([a-z]+)">([^<]+)</a>', htmllib.unescape(bar)))
    assert labels["discipline"] == "Batting & bowling" and labels["order"] == "Order & dismissals"
    assert re.search(r'id="discipline">\s*<h2>Batting<', out)
    assert out.count('id="rivals"') == 1 and re.search(r'id="rivals">\s*<h2>Rivals<', out)


def test_too_short_a_page_gets_no_bar_and_is_left_alone():
    body = sec("The career") + sec("Season by season")
    assert B.JUMP_MIN == 3
    assert B.jump_bar(body) == (body, "")


def test_every_player_pages_jump_links_land_on_a_section_of_that_page():
    pages_ = sorted((STATIC / "almanack" / "players").glob("*.html"))
    with_bar = 0
    for p in pages_:
        text = p.read_text()
        links = re.findall(r'<nav class="al-jump"[^>]*>.*?</nav>', text, re.S)
        ids = re.findall(r'<section class="hx-sec" id="([a-z]+)">', text)
        assert len(ids) == len(set(ids)), p.name
        if not links:
            continue
        with_bar += 1
        targets = re.findall(r'href="#([a-z]+)"', links[0])
        assert targets == ids, p.name                     # every link, in page order, and no stray id
    assert with_bar > 700


@needs_node
def test_the_lit_jump_link_is_the_last_section_past_the_line():
    assert node("[alJumpCurrent([100, 500, 900], 50), alJumpCurrent([-300, 120, 900], 130),"
                " alJumpCurrent([-900, -400, -10], 130), alJumpCurrent([-900, 130, 131], 130)]") == [0, 1, 2, 1]


@needs_node
def test_at_the_end_of_the_page_the_last_link_is_lit():
    """A short last section can never scroll up to the line, so the page's end lights it."""
    assert node("[alJumpCurrent([-900, -325, 209], 130, true), alJumpCurrent([-900, -325, 209], 130, false)]") == [2, 1]
