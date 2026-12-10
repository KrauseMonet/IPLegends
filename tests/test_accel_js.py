"""[A370] The nomination page's filters, sorting and the room's wiring, run under node.

The page's own functions (`nmMatches`, `nmSorted`, `nomTypeOf` from accel.js, `bandOf` from
auction.js) are pulled out of the shipped files and run against a hand-built list, so a
filter that silently stops filtering fails here rather than on somebody's phone.
"""

import json
import pathlib
import re
import shutil
import subprocess

import pytest

STATIC = pathlib.Path(__file__).resolve().parent.parent / "web" / "static"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

PLAYERS = [
    {"person_id": "a", "lot": 3, "name": "Arjun Rao", "set_code": "BA1", "kind": "batter",
     "bowling": None, "overseas": False, "positions": [1, 2, 3], "base": 200, "called": True,
     "country": "India", "code": "IND", "team_2026": "MI", "capped": "Capped", "age": 27.5},
    {"person_id": "b", "lot": 1, "name": "Ben Cole", "set_code": "FA1", "kind": "bowler",
     "bowling": "pace", "overseas": True, "positions": [9, 10, 11], "base": 150, "called": False,
     "country": "Australia", "code": "AUS", "team_2026": "", "capped": "Capped", "age": 22.1},
    {"person_id": "c", "lot": 7, "name": "Chirag Das", "set_code": "USP1", "kind": "bowler",
     "bowling": "spin", "overseas": False, "positions": [8, 9, 10, 11], "base": 30,
     "called": False, "country": "India", "code": "IND", "team_2026": "", "capped": "Uncapped",
     "age": 19.0},
    {"person_id": "d", "lot": 5, "name": "Dev Kale", "set_code": "UWK1", "kind": "keeper",
     "bowling": None, "overseas": False, "positions": [5, 6, 7, 8], "base": 30, "called": True,
     "country": "India", "code": "IND", "team_2026": "Delhi Capitals", "capped": "Uncapped",
     "age": None},
]


def run(filters: dict, sort: str = "set", picks=()):
    acc = (STATIC / "accel.js").read_text()
    auc = (STATIC / "auction.js").read_text()
    grab = lambda src, name: re.search(rf"function {name}\([\s\S]*?\n}}\n", src).group(0)
    f = {"q": "", "set": "", "type": "", "band": "", "origin": "", "capped": "", "status": "",
         "sort": sort, "mine": False, **filters}
    script = "\n".join([
        grab(auc, "bandOf"), grab(acc, "nomTypeOf"), grab(acc, "nmMatches"), grab(acc, "nmSorted"),
        f"const NOM = {{f: {json.dumps(f)}, picks: new Set({json.dumps(list(picks))})}};",
        f"const P = {json.dumps(PLAYERS)};",
        "console.log(JSON.stringify(nmSorted(P.filter(nmMatches)).map(p => p.person_id)));",
    ])
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_set_order_is_the_calling_order():
    assert run({}) == ["b", "a", "d", "c"]


@pytest.mark.parametrize("filters, want", [
    ({"type": "pace"}, ["b"]),
    ({"type": "spin"}, ["c"]),
    ({"type": "keeper"}, ["d"]),
    ({"type": "batter"}, ["a"]),
    ({"band": "finisher"}, ["d"]),
    ({"band": "top"}, ["a"]),
    ({"origin": "os"}, ["b"]),
    ({"origin": "in"}, ["a", "d", "c"]),
    ({"capped": "Uncapped"}, ["d", "c"]),
    ({"status": "unsold"}, ["a", "d"]),
    ({"status": "new"}, ["b", "c"]),
    ({"set": "BA1"}, ["a"]),
    ({"q": "aus"}, ["b"]),            # a country
    ({"q": "delhi"}, ["d"]),          # a 2026 team
    ({"q": "  chirag "}, ["c"]),      # a name, untrimmed
    ({"mine": True}, ["a"]),
])
def test_each_filter_keeps_exactly_its_players(filters, want):
    assert run(filters, picks=["a"]) == want


def test_the_sorts():
    assert run({}, sort="base") == ["a", "b", "c", "d"][:2] + ["d", "c"]   # 200, 150, then 30s by lot
    assert run({}, sort="name") == ["a", "b", "c", "d"]
    assert run({}, sort="age") == ["c", "b", "a", "d"]                     # unknown age last


def test_the_room_page_loads_the_nomination_page_and_its_slot():
    html = (STATIC / "room.html").read_text()
    assert re.search(r'<section id="aucAccel"', html)
    acc = html.index("/static/accel.js")
    assert html.index("/static/auction.js") < acc         # it uses auction.js's helpers
    auc = (STATIC / "auction.js").read_text()
    assert "'aucAccel'" in auc and "window.renderAccel(d, prev)" in auc
