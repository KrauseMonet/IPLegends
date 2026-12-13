"""[A373] A seat this device holds is kept per room and never overwritten by watching.

In four of the five full rooms of 11-12 December 2026 a player lost their seat: Back from
the room, Join refused ("already started"), Watch -- and the watcher's id replaced the
seat's in the one slot the page kept. The seat helpers run here under node on the code
that ships; the wiring in the two room pages is checked in their source. Skipped without
node, like the other page tests (see test_hedge_js.py)."""

import json
import pathlib
import re
import shutil
import subprocess

import pytest

STATIC = pathlib.Path(__file__).resolve().parent.parent / "web" / "static"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def seat_block() -> str:
    src = (STATIC / "common.js").read_text()
    return src[src.index("/* --- room seats [A373]"):src.index("/* --- end room seats")]


HARNESS = r"""
const store = {};
global.localStorage = {getItem: k => (k in store ? store[k] : null),
                       setItem: (k, v) => { store[k] = String(v); },
                       removeItem: k => { delete store[k]; }};
let NOW = 1_800_000_000_000;
Date.now = () => NOW;
let ROOMS = {};   // code -> {status, players} | 404 | 'down'
async function api(path){
  const code = path.split('/')[3].split('?')[0];
  const r = ROOMS[code];
  if (r === 404){ const e = new Error('no room'); e.status = 404; throw e; }
  if (r === 'down' || r === undefined){ const e = new Error('Failed to fetch'); e.network = true; throw e; }
  return r;
}
__SRC__
(async () => {
  const out = {};
  out.empty = seatFor('AAA111');
  rememberSeat('AAA111', 'seat-a');
  out.after = seatFor('AAA111');
  // Thirteen more rooms over time: only the newest twelve are kept.
  for (let i = 0; i < 13; i++){ NOW += 1000; rememberSeat('R' + i, 'p' + i); }
  out.kept = Object.keys(roomSeats()).length;
  out.oldestGone = seatFor('AAA111');
  out.newest = seatFor('R12');
  // Three days on, everything has aged out.
  NOW += 3 * 24 * 3600 * 1000 + 1;
  out.aged = Object.keys(roomSeats()).length;
  rememberSeat('BBB222', 'seat-b');
  ROOMS.BBB222 = {status: 'auctioning', players: [{player_id: 'seat-b', name: 'Ben'}]};
  out.live = (await liveSeat('BBB222') || {}).pid;
  ROOMS.BBB222 = 'down';
  out.blip = await liveSeat('BBB222');
  out.keptAfterBlip = seatFor('BBB222');
  ROOMS.BBB222 = {status: 'auctioning', players: [{player_id: 'someone-else'}]};
  out.gone = await liveSeat('BBB222');
  out.forgotGone = seatFor('BBB222');
  rememberSeat('CCC333', 'seat-c');
  ROOMS.CCC333 = 404;
  out.missing = await liveSeat('CCC333');
  out.forgotMissing = seatFor('CCC333');
  rememberSeat('DDD444', 'seat-d');
  forgetSeat('DDD444');
  out.forgot = seatFor('DDD444');
  console.log(JSON.stringify(out));
})();
"""


@pytest.fixture(scope="module")
def run():
    js = HARNESS.replace("__SRC__", seat_block())
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_seat_is_remembered_per_room(run):
    assert run["empty"] is None
    assert run["after"] == "seat-a"


def test_only_the_newest_twelve_rooms_are_kept(run):
    assert run["kept"] == 12
    assert run["oldestGone"] is None and run["newest"] == "p12"


def test_seats_age_out_after_three_days(run):
    assert run["aged"] == 0


def test_a_live_seat_is_found_and_a_network_blip_keeps_it(run):
    assert run["live"] == "seat-b"
    assert run["blip"] is None and run["keptAfterBlip"] == "seat-b"


def test_a_seat_the_room_no_longer_has_is_forgotten(run):
    assert run["gone"] is None and run["forgotGone"] is None
    assert run["missing"] is None and run["forgotMissing"] is None
    assert run["forgot"] is None


# --- wiring ----------------------------------------------------------------------------------

def body(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    nxt = re.search(r"\n(async )?function ", src[start + 10:])
    return src[start:start + 10 + (nxt.start() if nxt else len(src))]


SETUP = (STATIC / "rooms-setup.js").read_text()
ROOM = (STATIC / "room.js").read_text()


# [A375] The request itself moved into joinAs/watchAs, which every entry point calls once
# it has a name.
@pytest.mark.parametrize("name,route", [("watchAs", "/watch"), ("joinAs", "/join")])
def test_join_and_watch_go_back_to_a_seat_held_first(name, route):
    b = body(SETUP, name)
    assert "backToSeat(code)" in b
    assert b.index("backToSeat(code)") < b.index(route)


def test_only_a_seat_is_remembered_as_a_seat_never_a_watcher():
    assert "enterSeat(" not in body(SETUP, "watchAs")
    assert "enterSeat(" in body(SETUP, "createAs")
    # [A374] A join after an auction's bidding has started arrives without a seat: only an
    # id the server returned among the players is remembered as one.
    assert "enterJoined(code, r)" in body(SETUP, "joinAs")
    for name in ("joinRoom", "joinOpenRoom"):
        assert "joinAs(code" in body(SETUP, name)
    joined = body(SETUP, "enterJoined")
    assert "r.room.players.some(p => p.player_id === r.player_id)) enterSeat(" in joined
    assert "else enterRoom(code, r.player_id)" in joined
    assert "rememberSeat(code, playerId)" in body(SETUP, "enterSeat")


def test_the_rejoin_card_offers_every_live_seat():
    b = body(SETUP, "offerRejoin")
    assert "roomSeats()" in b and "liveSeat(code)" in b


def test_the_room_page_resumes_a_held_seat_before_the_session_slot():
    boot = ROOM[ROOM.index("const urlCode = roomCodeFromPath();"):]
    assert boot.index("liveSeat(urlCode)") < boot.index("localStorage.getItem(ROOM_STORAGE_KEY)")


def test_the_room_page_remembers_only_an_id_the_server_seats():
    b = body(ROOM, "applyRoom")
    assert "room.players.some(p => p.player_id === MY_PID)) rememberSeat(ROOM_CODE, MY_PID)" in b


def test_a_page_restored_from_the_back_forward_cache_checks_the_seats_again():
    assert re.search(r"addEventListener\('pageshow', e => \{ if \(e\.persisted\) offerRejoin\(\); \}\)",
                     SETUP)
