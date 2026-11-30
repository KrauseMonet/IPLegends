"""Numbered dailies, the past-puzzles archive, and the one-time nudge toward an untried game
[A338].

The numbering and the archive's API run in Python; the page's own `arDays`, `pzAfterFinish`,
`pzUntried` and `pzSentHtml` run under node (skipped without it), with the real `puzzle.js`
and `archive.js` loaded and a fake document and storage.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from game import bingo, puzzle_number as N

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
GAME_JS = {"bingo": ("bingo.js", "BG_KEY", "BG", "g"), "guess": ("guess.js", "GP_KEY", "GP", "p"),
           "common": ("commonground.js", "CG_KEY", "CG", "p"), "xi": ("xi.js", "XI_KEY", "XI", "p"),
           "trio": ("trio.js", "TR_KEY", "TR", "p")}
API = {"bingo": "/api/bingo", "guess": "/api/guess", "common": "/api/ground", "xi": "/api/xi", "trio": "/api/trio"}


# --- numbering -----------------------------------------------------------------------------

def test_a_games_first_daily_is_number_one_and_the_day_before_has_none():
    for g in N.GAMES:
        assert N.number(g.key, g.first) == 1
        assert N.number(g.key, g.first + datetime.timedelta(days=21)) == 22
        assert N.number(g.key, g.first - datetime.timedelta(days=1)) is None


def test_the_label_leads_with_the_number_and_keeps_the_date():
    day = datetime.date(2026, 11, 30)
    assert N.daily_label("bingo", day) == "#53 · 30 Nov 2026"
    assert N.daily_label("trio", day) == "#49 · 30 Nov 2026"
    assert N.daily_label("trio", datetime.date(2026, 10, 12)) == "12 Oct 2026"     # before it began


def test_the_first_days_are_the_ones_declared():
    """Stated rather than read from the code (A207's trap): moving a launch date renumbers
    every share line ever posted."""
    assert {g.key: g.first.isoformat() for g in N.GAMES} == {
        "bingo": "2026-10-09", "guess": "2026-10-09", "common": "2026-10-10",
        "xi": "2026-10-09", "trio": "2026-10-13"}


@pytest.fixture(scope="module")
def client():
    from web.app import app
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("game", list(API))
def test_every_games_daily_carries_its_number_in_the_label(client, game):
    day = datetime.date(2026, 11, 30)
    r = client.get(API[game], params={"seed": day.toordinal()})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["label"] == N.daily_label(game, day) and out["label"].startswith("#")
    assert out["daily"] is True and out["date"] == "2026-11-30"


def test_the_archive_api_names_every_game_from_its_first_day(client, monkeypatch):
    from web import bingo_routes
    monkeypatch.setattr(bingo_routes, "today", lambda: datetime.date(2026, 11, 30))
    r = client.get("/api/puzzles/archive")
    out = r.json()
    assert out["today"] == "2026-11-30" and out["today_seed"] == datetime.date(2026, 11, 30).toordinal()
    assert [g["key"] for g in out["games"]] == [g.key for g in N.GAMES]
    for g in out["games"]:
        assert g["first_seed"] == datetime.date.fromisoformat(g["first"]).toordinal() == bingo.daily_seed(N.FIRST[g["key"]])
    assert "s-maxage=300" in r.headers["cache-control"]


def test_the_archive_page_is_served_listed_and_in_both_bars():
    from web.app import app
    assert "/past-puzzles" in {r.path for r in app.routes if hasattr(r, "path")}
    assert '"src": "/past-puzzles", "dest": "/web/static/past-puzzles.html"' in (ROOT / "vercel.json").read_text()
    assert "https://fineleg.app/past-puzzles<" in (STATIC / "sitemap.xml").read_text()
    assert 'href="/past-puzzles"' in (STATIC / "puzzles.html").read_text()


# --- the page's wiring, read from each game's script ----------------------------------------

def _finish_fn(src: str) -> str:
    return re.search(r"(?:async )?function \w+Finish\(fresh\)\{[\s\S]*?\n\}\n", src).group(0)


@pytest.mark.parametrize("game", list(GAME_JS))
def test_every_game_reports_its_finish_and_words_an_archive_link(game):
    file, key, state, var = GAME_JS[game]
    src = (STATIC / file).read_text()
    assert f"pzAfterFinish({key}, {var}, {state}.mode, fresh);" in _finish_fn(src)
    assert "Somebody sent you" not in src and "chal.innerHTML = pzSentHtml(" in src


def test_the_shared_list_of_dailies_matches_the_games_and_their_keys():
    src = (STATIC / "puzzle.js").read_text()
    listed = re.findall(r"\{key: '([^']+)', game: '(\w+)', name: '([^']+)', path: '([^']+)'", src)
    assert [g for _, g, _, _ in listed] == [g.key for g in N.GAMES]
    for key, game, name, path in listed:
        file, const, _, _ = GAME_JS[game]
        assert re.search(rf"const {const} = '{re.escape(key)}';", (STATIC / file).read_text()), game
        assert (name, path) == (next(g.name for g in N.GAMES if g.key == game),
                                next(g.path for g in N.GAMES if g.key == game))
        assert f'href="{path}" data-key="{key}"' in (STATIC / "puzzles.html").read_text()


# --- under node ----------------------------------------------------------------------------

HARNESS = r"""
const store = {}, timers = [];
global.localStorage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); },
  removeItem: k => { delete store[k]; } };
global.setTimeout = (f, ms) => { timers.push(ms); return 1; };
const appended = [];
const el = () => ({ attrs: {}, setAttribute(k, v){ this.attrs[k] = v; }, addEventListener(){},
  querySelector(){ return { focus(){} }; }, remove(){ appended.splice(appended.indexOf(this), 1); } });
global.document = { addEventListener(){}, getElementById(){ return null; },
  querySelector: sel => sel === '.pz-try' ? (appended[0] || null) : null,
  createElement: el, body: { appendChild: x => appended.push(x) } };
global.SITE_ORIGIN = 'https://fineleg.app';
__ESC__
__PUZZLE__
__ARCHIVE__
const out = {};
// the archive's days
const game = {key: 'bingo', path: '/bingo', first: '2026-10-09', first_seed: __FIRST__};
const rows = arDays(game, '2026-10-12', __FIRST__ + 3,
                    {days: ['2026-10-10'], archive: ['2026-10-09']});
out.rows = rows.map(r => [r.n, r.iso, r.href, r.status, r.today]);
// an archive finish, a daily finish, a practice finish
pzAfterFinish('iplegends_xi_v1', {daily: true, date: '2026-10-20'}, 'practice', true);
pzAfterFinish('iplegends_xi_v1', {daily: true, date: '2026-10-21'}, 'daily', false);
pzAfterFinish('iplegends_xi_v1', {daily: false, date: null, seed: 12345678}, 'practice', true);
out.archive = pzStore('iplegends_xi_v1').archive;
out.timersBeforeFresh = timers.length;
pzAfterFinish('iplegends_xi_v1', {daily: true, date: '2026-10-22'}, 'daily', true);
out.timers = timers;
// the nudge: Bingo has progress, Guess has been offered, so Common Ground is next
store['iplegends_bingo_v1'] = '{"days":["2026-10-01"]}';
store['iplegends_try_offered_v1'] = '{"keys":["iplegends_guess_v1"]}';
out.first = pzUntried() && pzUntried().key;
out.offered = pzOfferUntried();
out.shownTitle = appended.length ? appended[0].innerHTML.match(/Try ([^<]+)</)[1] : null;
out.whileOpen = pzOfferUntried();          // one at a time
pzTryClose();
out.next = pzOfferUntried();
pzTryClose();
out.none = pzUntried();
out.sentArchive = pzSentHtml({daily: true, label: '#3 · <b>11 Oct</b>'}, 'Can you?');
out.sentShared = pzSentHtml({daily: false, label: 'Grid 9'}, 'Can you?');
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def node_out():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    common = (STATIC / "common.js").read_text()
    esc_fn = re.search(r"function esc\(s\)\{[\s\S]*?\n\}\n", common).group(0)
    script = (HARNESS.replace("__ESC__", esc_fn)
              .replace("__PUZZLE__", (STATIC / "puzzle.js").read_text())
              .replace("__ARCHIVE__", (STATIC / "archive.js").read_text())
              .replace("__FIRST__", str(datetime.date(2026, 10, 9).toordinal())))
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_archive_lists_every_day_newest_first_with_its_own_link(node_out):
    first = datetime.date(2026, 10, 9)
    expected = []
    for n in range(4, 0, -1):
        day = first + datetime.timedelta(days=n - 1)
        href = "/bingo" if n == 4 else f"/bingo?seed={day.toordinal()}"
        status = {"2026-10-10": "day", "2026-10-09": "later"}.get(day.isoformat(), "")
        expected.append([n, day.isoformat(), href, status, n == 4])
    assert node_out["rows"] == expected


def test_only_a_past_daily_finished_from_the_archive_is_marked_played(node_out):
    assert node_out["archive"] == ["2026-10-20"]
    assert node_out["timersBeforeFresh"] == 0                 # no nudge for a reload or practice
    assert len(node_out["timers"]) == 1                      # a fresh daily finish schedules one


def test_the_nudge_offers_each_untried_game_once_and_one_at_a_time(node_out):
    assert node_out["first"] == "iplegends_cground_v1"       # bingo opened, guess already offered
    assert node_out["offered"] == "iplegends_cground_v1" and node_out["shownTitle"] == "Common Ground"
    assert node_out["whileOpen"] is None
    assert node_out["next"] == "iplegends_trio_v1"           # xi has saved its own finish
    assert node_out["none"] is None                          # everything else is opened or offered


def test_an_archive_link_says_so_and_escapes_its_label(node_out):
    assert node_out["sentArchive"].startswith("From the archive: <b>#3 · &lt;b&gt;11 Oct&lt;/b&gt;</b>")
    assert "no streak" in node_out["sentArchive"]
    assert node_out["sentShared"] == "Somebody sent you <b>Grid 9</b>. Can you?"


# --- a past day's share line links to that day -----------------------------------------------

@pytest.mark.parametrize("game", ["guess", "xi"])
def test_a_past_days_share_links_to_itself_and_todays_stays_bare(client, monkeypatch, game):
    """Sharing #52 from the archive must send the reader to #52, not to whatever today's is."""
    from web import bingo_routes
    day = datetime.date(2026, 11, 29)
    body = {"seed": day.toordinal(), "guesses": [], "give_up": True}
    host = {"guess": "https://fineleg.app/guess", "xi": "https://fineleg.app/xi"}[game]
    monkeypatch.setattr(bingo_routes, "today", lambda: datetime.date(2026, 11, 30))
    past = client.post(f"/api/{game}/play", json=body).json()["state"]["share"]
    assert past.splitlines()[0].startswith(f"Fine Leg XI · {N.GAMES[[g.key for g in N.GAMES].index(game)].name} · #")
    assert past.splitlines()[-1] == f"{host}?seed={day.toordinal()}"
    monkeypatch.setattr(bingo_routes, "today", lambda: day)
    assert client.post(f"/api/{game}/play", json=body).json()["state"]["share"].splitlines()[-1] == host


def test_every_game_links_bare_only_for_todays_puzzle():
    for f in ("bingo", "guess", "xi", "ground", "trio"):
        src = (ROOT / "web" / f"{f}_routes.py").read_text()
        calls = re.findall(r"share_text\(.*?daily=([\w.]+(?:\([^)]*\))?)", src)
        assert calls and all("is_today(" in c for c in calls), (f, calls)
