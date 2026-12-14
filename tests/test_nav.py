"""The site's navigation (A186, A199): the three-hero home page, the Puzzles hub and the puzzle bar.

Navigation is where a silent mistake is cheapest to make and slowest to notice: a link to a page
that does not exist, a puzzle that the bar forgot, a hub card that reads the wrong saved key and
says "Play" forever. Each of those is a test here.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
PARTIALS = ROOT / "web" / "partials"

PUZZLE_PAGES = {"puzzles": "/puzzles", "bingo": "/bingo", "guess": "/guess", "commonground": "/common",
                "xi": "/xi", "trio": "/trio", "flashback": "/flashback", "past-puzzles": "/past-puzzles"}
DAILY_KEYS = {"/bingo": ("bingo.js", "BG_KEY"), "/guess": ("guess.js", "GP_KEY"),
              "/common": ("commonground.js", "CG_KEY"), "/xi": ("xi.js", "XI_KEY"),
              "/trio": ("trio.js", "TR_KEY")}


def hrefs(text: str) -> list[str]:
    return re.findall(r'href="([^"#][^"]*)"', text)


def internal(urls):
    # [A380] a #fragment names a place on the page, not a path, so it is left off
    return [u.split("#")[0] for u in urls if u.startswith("/") and not u.startswith("/static/")]


def served_paths() -> set[str]:
    """Every page path the site answers: the app's own routes and vercel.json's."""
    from web.app import app
    paths = {getattr(r, "path", "") for r in app.routes}
    routes = json.loads((ROOT / "vercel.json").read_text())["routes"]
    return paths | {r["src"] for r in routes}


def test_every_link_in_the_shared_bars_goes_somewhere_real():
    paths = served_paths()
    for name in ("nav", "puzzlenav", "footer"):
        for url in internal(hrefs((PARTIALS / f"{name}.html").read_text())):
            assert url in paths, f"{name}.html links to {url}, which nothing serves"


def test_every_puzzle_page_is_served_by_the_app_and_by_vercel():
    app_paths = {getattr(r, "path", "") for r in __import__("web.app", fromlist=["app"]).app.routes}
    vercel = {r["src"] for r in json.loads((ROOT / "vercel.json").read_text())["routes"]}
    for path in PUZZLE_PAGES.values():
        assert path in app_paths, path
        assert path in vercel, path


def test_the_top_bar_keeps_draft_and_auction_first_and_does_not_grow():
    links = re.findall(r'<a href="([^"]+)" data-match="([^"]+)">([^<]+)</a>',
                       (PARTIALS / "nav.html").read_text())
    assert [text for _, _, text in links][:4] == ["Draft", "Auction", "Career", "Almanack"]  # heroes, then the record
    # [A327] the IPL 2027 auction hub is the one seasonal item, straight after the record
    assert len(links) <= 7
    assert [text for _, _, text in links][4] == "IPL Auction 2027"
    assert [url for url, _, _ in links][4] == "/ipl-auction-2027"
    assert "Daily" not in [text for _, _, text in links]                   # under Puzzles (A315)
    assert "Records" not in [text for _, _, text in links]                 # in the footer (A201)
    assert "Flashback" not in [text for _, _, text in links]               # it lives under Puzzles
    puzzles = [m for url, m, text in links if text == "Puzzles"]
    assert puzzles and all(p in puzzles[0].split() for p in PUZZLE_PAGES.values())


def test_every_puzzle_page_carries_the_puzzle_bar_and_no_other_page_does():
    for page in sorted(STATIC.glob("*.html")):
        has = "<!-- shell:puzzlenav -->" in page.read_text()
        assert has == (page.stem in PUZZLE_PAGES), page.name


def test_the_puzzle_bar_lists_every_puzzle_once():
    urls = hrefs((PARTIALS / "puzzlenav.html").read_text())
    assert sorted(urls) == sorted(PUZZLE_PAGES.values())


def test_the_home_page_has_three_heroes_and_one_quiet_puzzle_strip():
    """Draft and Auction lead (A186); Build a Career is the third hero (A199)."""
    html = (STATIC / "index.html").read_text()
    heroes = html.split('class="modes heroes"', 1)[1].split('class="modes more"', 1)[0]
    assert re.findall(r'data-hero="([a-z]+)"', heroes) == ["draft", "auction", "career"]
    assert 'href="/career"' in heroes
    second = html.split('class="modes more"')[1].split("puzzle-strip")[0]
    assert re.findall(r'<a class="mode[^"]*" href="([^"]+)"', second) == ["/daily", "/almanack"]  # [A341/A342]
    assert 'class="puzzle-strip" href="/puzzles"' in html
    assert html.count('class="mode al-mode" href="/almanack"') == 1        # [A315] one Almanack card
    assert not re.search(r'<a class="mode[^"]*" href="/(flashback|bingo|guess|common|xi)"', html)


@pytest.mark.parametrize("path,key_file", [(p, v) for p, v in DAILY_KEYS.items()])
def test_each_hub_card_reads_the_key_its_game_actually_saves_under(path, key_file):
    """The hub only reads saved days; a card whose key is a typo would say 'Play' for ever."""
    js_name, const = key_file
    game_js = (STATIC / js_name).read_text()
    saved_key = re.search(rf"const {const} = '([^']+)'", game_js).group(1)
    hub = (STATIC / "puzzles.html").read_text()
    card = re.search(rf'<a class="pz-card" href="{path}" data-key="([^"]+)"', hub)
    assert card and card.group(1) == saved_key


def test_the_hub_lists_the_five_dailies_the_daily_challenge_and_flashback_and_nothing_else():
    hub = (STATIC / "puzzles.html").read_text()
    cards = re.findall(r'<a class="pz-card" href="([^"]+)"', hub)
    assert cards == ["/bingo", "/guess", "/common", "/xi", "/trio", "/daily", "/flashback"]
    # [A315] the daily challenge is on the hub, but it is not a puzzle: it carries no data-key,
    # so the hub's one streak across the puzzles (A186) does not count it.
    assert not re.search(r'<a class="pz-card" href="/daily" data-key', hub)


def test_every_daily_game_records_a_finished_day_the_hub_can_count():
    """The hub counts a day if the game's saved `days` list holds it, so each game must write
    that list when a puzzle finishes."""
    for js_name, const in (("bingo.js", "BG_KEY"), ("guess.js", "GP_KEY"),
                           ("commonground.js", "CG_KEY"), ("xi.js", "XI_KEY"), ("trio.js", "TR_KEY")):
        text = (STATIC / js_name).read_text()
        assert re.search(r"Save\(\{days: days\.concat\(", text), js_name


# --- the matcher that decides which bar item is lit --------------------------------------------

def nav_matches(spec: str, path: str) -> bool:
    src = (STATIC / "common.js").read_text()
    body = re.search(r"function navMatches\(spec, path\)\{[\s\S]*?\n\}", src).group(0)
    out = subprocess.run(["node", "-e", f"{body}; console.log(navMatches({json.dumps(spec)}, {json.dumps(path)}))"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return out == "true"


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@needs_node
def test_the_top_bar_lights_puzzles_on_every_puzzle_page_and_only_there():
    links = re.findall(r'data-match="([^"]+)">([^<]+)</a>', (PARTIALS / "nav.html").read_text())
    spec = {text: m for m, text in links}["Puzzles"]
    for path in PUZZLE_PAGES.values():
        assert nav_matches(spec, path), path
    assert nav_matches(spec, "/daily")                  # [A315] the daily challenge lives here now
    for path in ("/", "/draft", "/season", "/auction", "/rooms", "/records", "/profile", "/almanack"):
        assert not nav_matches(spec, path), path


@needs_node
def test_the_almanack_lights_on_the_record_pages_and_nowhere_else():
    """[A315] The Almanack is the umbrella for the written record: its own pages, the seasons,
    the franchises, the articles and the records page all light it."""
    links = re.findall(r'data-match="([^"]+)">([^<]+)</a>', (PARTIALS / "nav.html").read_text())
    spec = {text: m for m, text in links}["Almanack"]
    for path in ("/almanack", "/almanack/players", "/almanack/players/virat-kohli", "/seasons/2016",
                 "/teams/mumbai-indians", "/articles/death-overs", "/records"):
        assert nav_matches(spec, path), path
    for path in ("/", "/draft", "/auction", "/career", "/puzzles", "/daily", "/guides/ratings"):
        assert not nav_matches(spec, path), path


@needs_node
def test_exactly_one_item_of_the_puzzle_bar_is_lit_on_each_puzzle_page():
    items = re.findall(r'data-match="([^"]+)"', (PARTIALS / "puzzlenav.html").read_text())
    for path in PUZZLE_PAGES.values():
        assert sum(nav_matches(m, path) for m in items) == 1, path


@needs_node
def test_a_path_that_merely_starts_with_a_pages_name_does_not_light_it():
    assert nav_matches("/xi", "/xi") and nav_matches("/xi", "/xi/anything")
    assert not nav_matches("/xi", "/xiaomi") and not nav_matches("/guess", "/guessing")


def test_the_ways_to_play_are_the_first_thing_on_the_home_page():
    """A hero lower down the page is not enough on its own (A201), and since A340 the heroes
    ARE the top: nothing but the kicker, the headline and one line of copy comes before
    them -- no other link or button, no fanned cards, no crest strip."""
    html = (STATIC / "index.html").read_text()
    body = html.split('<section id="home"', 1)[1]
    before = body.split('class="modes heroes"', 1)[0]
    assert "<h1" in before
    assert not re.search(r"<a\b|<button\b", before)
    for later in ("home-fan", "crest-marquee", "home-how", "al-mode"):
        assert body.index('class="modes heroes"') < body.index(later), later
    assert body.index('class="modes heroes"') < body.index('class="modes more"')


def test_the_draft_switch_lives_in_the_draft_card():
    """[A340] Stat or Memory only means anything for a draft, so it sits in the Draft card;
    the card is not a link itself, since a button may not sit inside one."""
    html = (STATIC / "index.html").read_text()
    draft = html.split('data-hero="draft"', 1)[1].split('data-hero="auction"', 1)[0]
    assert 'id="modeChoices"' in draft and "setDraftMode('stat')" in draft
    assert html.count('id="modeChoices"') == 1
    opening = html.split('data-hero="draft"', 1)[0].rsplit("<", 1)[1]
    assert opening.startswith("div ")


def _who(card):
    """The card's Solo and With friends controls, as {who: tag}."""
    return {m.group(2): m.group(0) for m in
            re.finditer(r'<(a|button)\b[^>]*data-who="(solo|friends)"[^>]*>', card)}


def test_draft_and_auction_each_ask_solo_or_with_friends():
    """[A341] Who you play with is chosen on the Draft and Auction cards, not on a Rooms card."""
    html = (STATIC / "index.html").read_text()
    draft = html.split('data-hero="draft"', 1)[1].split('data-hero="auction"', 1)[0]
    auction = html.split('data-hero="auction"', 1)[1].split('data-hero="career"', 1)[0]
    d, a = _who(draft), _who(auction)
    assert 'onclick="newDraft(this)"' in d["solo"]
    assert 'href="/rooms?play=draft"' in d["friends"]
    assert 'href="/auction"' in a["solo"]
    assert 'href="/rooms?play=auction"' in a["friends"]
    assert "'/rooms?play=draft' + (mode === 'memory' ? '&mode=memory' : '')" in html  # mode carried
    assert 'href="/rooms?join=1"' in html                                       # a code still has a way in


def test_rooms_left_the_top_bar_and_still_light_a_hero():
    """[A341] The bar has no Rooms item, so a room set up from Draft or Auction lights that."""
    nav = (PARTIALS / "nav.html").read_text()
    assert 'href="/rooms"' not in nav
    js = (STATIC / "rooms-setup.js").read_text()
    assert "markCurrentNav('/' + play)" in js


def test_the_draft_page_asks_who_before_dealing():
    """[A341] /draft with nothing to resume shows the start screen; it no longer deals a solo
    draft straight away (A145), so the top bar's Draft reaches rooms too."""
    html = (STATIC / "draft.html").read_text()
    start = html.split('id="draftStart"', 1)[1].split('<section id="draft"', 1)[0]
    w = _who(start)
    assert 'onclick="startSoloDraft(this)"' in w["solo"]
    assert 'href="/rooms?play=draft"' in w["friends"]
    js = (STATIC / "draft.js").read_text()
    no_hash = js.split("if (!h || !h.includes('-')){", 1)[1].split("return;", 1)[0]
    assert "showDraftStart()" in no_hash and "/api/draft" not in no_hash


def test_every_with_friends_link_is_one_the_rooms_page_reads():
    """A link the rooms page does not understand would land on every format, silently."""
    js = (STATIC / "rooms-setup.js").read_text()
    games = re.search(r"const ROOM_GAMES = \[([^\]]*)\]", js).group(1)
    games = re.findall(r"'([a-z]+)'", games)
    assert "q.get('play')" in js and "q.get('game')" in js and "q.has('join')" in js
    assert "play !== 'draft' && play !== 'auction'" in js
    auc = (STATIC / "auction.js").read_text()
    body = auc.split("function auctionWithFriends(){", 1)[1].split("}", 1)[0]
    assert "play=auction&game=" in body and "FORMAT === 'open' ? 'auction' : FORMAT" in body
    formats = re.findall(r'data-format="([a-z]+)"', (STATIC / "auction.html").read_text())
    assert {"auction" if f == "open" else f for f in formats} <= set(games)
    assert 'onclick="auctionWithFriends()"' in (STATIC / "auction.html").read_text()


def test_records_stays_reachable_from_the_footer():
    footer = (PARTIALS / "footer.html").read_text()
    assert 'href="/records"' in footer                                       # still reachable
