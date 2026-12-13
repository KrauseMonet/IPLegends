"""[A375] Nobody joins a room nameless: an empty name opens the pop-up rather than joining
as "Player", and a link's code opens it straight away.

The name helpers run here under node on the code that ships (rooms-setup.js, between its
`name [A375]` markers), with the page's elements stubbed. Skipped without node."""

import json
import pathlib
import re
import shutil
import subprocess

import pytest

STATIC = pathlib.Path(__file__).resolve().parent.parent / "web" / "static"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
SETUP = (STATIC / "rooms-setup.js").read_text()


def name_block() -> str:
    return SETUP[SETUP.index("/* --- name [A375]"):SETUP.index("/* --- end name")]


HARNESS = r"""
const store = {};
global.localStorage = {getItem: k => (k in store ? store[k] : null),
                       setItem: (k, v) => { store[k] = String(v); }};
function el(id){ return {id, value: '', textContent: '', innerHTML: '',
  _cls: new Set(id === 'nameOverlay' || id === 'nameAskWatch' || id === 'roomJoinPanel' ? ['hide'] : []),
  get classList(){ const c = this._cls; return {add: x => c.add(x), remove: x => c.delete(x),
    contains: x => c.has(x), toggle: (x, on) => (on === undefined ? !c.has(x) : on) ? c.add(x) : c.delete(x)}; },
  focus(){}, select(){}}; }
const E = {};
for (const id of ['roomName', 'roomNameJoin', 'roomJoinPanel', 'nameOverlay', 'nameAsk', 'nameAskKicker',
                  'nameAskTitle', 'nameAskGo', 'nameAskWatch']) E[id] = el(id);
const $ = s => E[s.replace('#', '')];
global.document = {addEventListener(){}, getElementById: id => E[id]};
global.setTimeout = f => f();
const esc = s => String(s);
let SLIPS = [];
const slip = m => SLIPS.push(m);
let ME = null;
__SRC__
(async () => {
  const out = {};
  const calls = [];
  const act = (name, ctrl) => { calls.push([name, ctrl]); };
  // The create panel, nothing typed: no join, the pop-up opens.
  out.emptyName = currentName();
  withName(act, {creating: true});
  out.openedOnEmpty = !E.nameOverlay.classList.contains('hide');
  out.callsOnEmpty = calls.length;
  out.goLabel = E.nameAskGo.textContent;
  // Submitting it empty is refused and says so.
  E.nameAsk.value = '   ';
  await nameAskSubmit('btn');
  out.refusedEmpty = calls.length === 0 && SLIPS.length === 1 && E.nameAsk.classList.contains('need');
  // A name typed in it runs the action, fills both fields and is remembered.
  E.nameAsk.value = '  Asha  ';
  await nameAskSubmit('btn');
  out.ran = calls[0];
  out.fields = [E.roomName.value, E.roomNameJoin.value];
  out.saved = savedName();
  // A name typed in the panel runs straight through, no pop-up.
  E.nameOverlay.classList.add('hide');
  E.roomName.value = 'Ben';
  withName(act, {creating: true});
  out.direct = calls[1];
  out.directNoPopup = E.nameOverlay.classList.contains('hide');
  // A link's code asks even with a name typed, starting from it.
  withName(act, {code: 'ABC123', ask: true, watch: (n, c) => calls.push(['watch', n])});
  out.askedAnyway = !E.nameOverlay.classList.contains('hide') && calls.length === 2;
  out.prefill = E.nameAsk.value;
  out.watchShown = !E.nameAskWatch.classList.contains('hide');
  out.kicker = E.nameAskKicker.innerHTML;
  await nameAskSubmit('btn', 'watch');
  out.watched = calls[2];
  // Nothing typed anywhere: the last name used on this device fills it, then the username.
  E.roomName.value = '';
  withName(act, {});
  out.fromSaved = E.nameAsk.value;
  store.iplegends_room_name = '';
  ME = {username: 'krause'};
  withName(act, {});
  out.fromMe = E.nameAsk.value;
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def run():
    js = HARNESS.replace("__SRC__", name_block())
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_an_empty_name_opens_the_pop_up_and_joins_nobody(run):
    assert run["emptyName"] == ""
    assert run["openedOnEmpty"] and run["callsOnEmpty"] == 0
    assert run["goLabel"] == "Create the room →"


def test_the_pop_up_refuses_an_empty_name(run):
    assert run["refusedEmpty"]


def test_a_name_from_the_pop_up_runs_fills_and_is_remembered(run):
    assert run["ran"] == ["Asha", "btn"]
    assert run["fields"] == ["Asha", "Asha"]
    assert run["saved"] == "Asha"


def test_a_typed_name_goes_straight_through(run):
    assert run["direct"] == ["Ben", None] and run["directNoPopup"]


def test_a_links_code_always_asks_starting_from_the_typed_name(run):
    assert run["askedAnyway"]
    assert run["prefill"] == "Ben"
    assert run["watchShown"] and "ABC123" in run["kicker"]
    assert run["watched"] == ["watch", "Ben"]


def test_the_pop_up_starts_from_the_devices_last_name_then_the_username(run):
    assert run["fromSaved"] == "Ben"
    assert run["fromMe"] == "krause"


# --- wiring ----------------------------------------------------------------------------------

def body(name: str) -> str:
    start = SETUP.index(f"function {name}(")
    nxt = re.search(r"\n(async )?function ", SETUP[start + 10:])
    return SETUP[start:start + 10 + (nxt.start() if nxt else len(SETUP))]


@pytest.mark.parametrize("name", ["joinRoom", "joinOpenRoom", "watchRoom", "createRoom"])
def test_every_entry_point_gets_its_name_through_the_pop_up_rule(name):
    assert "withName(" in body(name)
    assert "currentName()" not in body(name)


def test_nothing_defaults_a_name_to_player():
    assert "'Player'" not in SETUP


def test_a_links_code_opens_the_pop_up_on_arrival():
    boot = SETUP[SETUP.index("boot().then("):]
    assert "joinRoom(null, {ask: true})" in boot
    assert "watching: true, ask: true" in boot


def test_the_rooms_page_carries_the_pop_up():
    html = (STATIC / "rooms.html").read_text()
    for i in ("nameOverlay", "nameAsk", "nameAskGo", "nameAskWatch", "nameAskKicker"):
        assert f'id="{i}"' in html
