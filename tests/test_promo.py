"""[A354] The pass card and the next-game card, run under node with the page's globals stubbed.

A pressed locked control always opens its card; an unprompted card ("nudge") must obey every
rule: one a visit, never after a landing from another site, snoozed once seen, a pass card
never to a pass holder or to anybody not yet known. These run the shipped `common.js` block
itself. A typo in a moment's name would fail silently (the card just would not open), so
every call in the page scripts is checked against the table. Skipped without node.
"""

import json
import pathlib
import re
import shutil
import subprocess
import time

import pytest

STATIC = pathlib.Path(__file__).resolve().parent.parent / "web" / "static"
ROOT = STATIC.parent.parent
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

WEEK_MS = 7 * 864e5


def promo_source() -> str:
    src = (STATIC / "common.js").read_text()
    m = re.search(r"/\* --- promos \[A354\][\s\S]*?/\* --- end promos", src)
    assert m, "the promo block's markers are gone"
    return (m.group(0) + " */").replace("const PROMO_DELAY_MS = 1800;", "const PROMO_DELAY_MS = 0;")


HARNESS = r"""
const SCEN = __SCEN__;
const mem = (init) => { const m = Object.assign({}, init || {});
  return {getItem: k => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); }, _m: m}; };
global.localStorage = mem(SCEN.local);
global.sessionStorage = mem(SCEN.session);
global.location = {origin: 'https://fineleg.app', hash: ''};
let opened = [];
let present = !!SCEN.present;
global.document = {
  referrer: SCEN.referrer || '',
  querySelector: sel => (sel === '.promo' && present) ? {remove(){ present = false; }} : null,
  createElement: () => ({setAttribute(){}, addEventListener(){}, querySelector: () => null, className: ''}),
  body: {appendChild: el => { opened.push(el.className); present = true; }},
  getElementById: () => null,
  addEventListener(){},
};
global.esc = s => String(s);
global.api = async () => { throw new Error('no network in tests'); };
var ME = ('me' in SCEN) ? SCEN.me : null;
__SRC__
const out = {};
out.away = [promoFromAway('https://www.google.com/search?q=x', 'https://fineleg.app'),
            promoFromAway('https://fineleg.app/draft', 'https://fineleg.app'),
            promoFromAway('', 'https://fineleg.app'),
            promoFromAway('not a url', 'https://fineleg.app')];
out.may = promoMayNudge(SCEN.key || 'next:season', !!SCEN.pass, SCEN.now || 1000);
const wait = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  for (const n of SCEN.nudge || []){
    if (n.close){ await wait(5); promoClose(); continue; }   // the card read and closed
    if (n.kind === 'pass') passNudge(n.moment); else upNextNudge(n.from);
  }
})();
if (SCEN.press) passPromo(SCEN.press);
setTimeout(() => {
  out.opened = opened;
  out.store = JSON.parse(localStorage.getItem(PROMO_STORE_KEY) || '{}');
  out.visit = sessionStorage.getItem(PROMO_VISIT_KEY);
  out.moments = Object.keys(PASS_MOMENTS);
  out.upnext = UP_NEXT;
  out.upnextHtml = upNextHtml('season');
  console.log(JSON.stringify(out));
}, 40);
"""


def run(**scen) -> dict:
    js = HARNESS.replace("__SCEN__", json.dumps(scen)).replace("__SRC__", promo_source())
    p = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_a_visit_from_another_site_is_told_apart_from_moving_around_this_one():
    assert run()["away"] == [True, False, False, False]


def test_an_unprompted_card_needs_a_fresh_visit_an_unsnoozed_key_and_no_landing_from_away():
    assert run()["may"] is True
    assert run(session={"iplegends_promo_visit": "1"})["may"] is False
    assert run(referrer="https://www.google.com/")["may"] is False
    assert run(present=True)["may"] is False
    snoozed = json.dumps({"next:season": 5000})
    assert run(local={"iplegends_promo_v1": snoozed}, now=4999)["may"] is False
    assert run(local={"iplegends_promo_v1": snoozed}, now=5001)["may"] is True
    forever = json.dumps({"next:season": -1})
    assert run(local={"iplegends_promo_v1": forever}, now=10**15)["may"] is False


def test_a_pass_card_never_reaches_a_pass_holder_or_somebody_not_yet_known():
    key = "pass:career-end"
    assert run(key=key, **{"pass": True})["may"] is False                         # ME not loaded
    assert run(key=key, me={"premium": True, "account_id": 3}, **{"pass": True})["may"] is False
    assert run(key=key, me={"account_id": None}, **{"pass": True})["may"] is True  # signed out


def test_a_next_game_card_shows_once_ever_and_a_pass_card_rests_a_week():
    r = run(me={"account_id": None}, now=1000, nudge=[{"kind": "next", "from": "season"}])
    assert r["opened"] == ["promo promo-next"]
    assert r["store"]["next:season"] == -1
    assert r["visit"] == "1"
    r = run(me={"account_id": None}, nudge=[{"kind": "pass", "moment": "career-end"}])
    assert r["opened"] == ["promo promo-pass"]
    until = r["store"]["pass:career-end"]
    assert abs(until - time.time() * 1000 - WEEK_MS) < 60_000     # a week from now, not -1


def test_two_unprompted_cards_in_one_visit_open_only_the_first():
    # The first is read and closed before the second is due: only the visit rule stops it.
    r = run(me={"account_id": None},
            nudge=[{"kind": "next", "from": "season"}, {"close": True},
                   {"kind": "pass", "moment": "career-end"}])
    assert r["opened"] == ["promo promo-next"]
    assert "pass:career-end" not in r["store"]


def test_a_pressed_locked_control_always_opens_its_card():
    r = run(session={"iplegends_promo_visit": "1"}, referrer="https://www.google.com/",
            press="kit", me={"premium": False})
    assert r["opened"] == ["promo promo-pass"]
    assert r["store"] == {}                                   # pressing snoozes nothing


def test_every_moment_named_in_the_page_scripts_exists():
    moments = set(run()["moments"])
    used = set()
    for f in STATIC.glob("*.js"):
        used |= set(re.findall(r"pass(?:Promo|Nudge)\('([a-z-]+)'\)", f.read_text()))
    assert used, "no page calls the pass card"
    assert used <= moments, used - moments
    assert moments <= used, f"defined but never used: {moments - used}"


def test_only_finish_screens_nudge_never_the_almanack_articles_or_history():
    nudgers = set()
    for f in STATIC.rglob("*.js"):
        if f.name == "common.js":
            continue
        if re.search(r"\b(passNudge|upNextNudge|promoNudge)\(", f.read_text()):
            nudgers.add(f.name)
    assert nudgers == {"career.js", "season.js", "daily.js"}, nudgers


def test_up_next_links_go_to_served_pages_and_never_back_to_the_game_just_played():
    up = run()["upnext"]
    assert set(up) == {"season", "auction", "daily"}
    served = {r.get("src") for r in json.loads((ROOT / "vercel.json").read_text())["routes"]}
    played = {"season": "/draft", "auction": "/auction", "daily": "/daily"}
    for frm, tiles in up.items():
        assert len(tiles) == 3, frm
        for t in tiles:
            path = t["href"].split("?")[0]
            assert path in served, (frm, path)
            assert path != played[frm], (frm, path)
    assert run()["upnextHtml"].count('class="upnext-tile"') == 3


def test_the_pass_cards_small_print_says_what_stays_free_not_that_everything_does():
    block = promo_source()
    assert "Everything you play today stays free" not in block
    assert "Everything you can play today" not in block
    assert "joining any room stay free" in block
