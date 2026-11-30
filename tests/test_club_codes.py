"""A club's short code under its crest in the puzzles (A336).

The crests cannot be told apart at puzzle size and a hover title never shows on a phone, so
Guess the Player, Three to Make and Common Ground print the club's code under each crest.
These tests hold the codes to the clubs fans know, to the crest each sits under, and the
pages to drawing them.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web import bingo_routes, crests, ground_routes, guess_routes, trio_routes

STATIC = pathlib.Path(__file__).resolve().parent.parent / "web" / "static"

# The code a fan reads for each club, stated here rather than read from the crest table.
# A renamed club reads its CURRENT code: a player who was at Delhi Daredevils is shown DC,
# so the code never hints at the years he was there.
KNOWN = {
    "Chennai Super Kings": "CSK", "Deccan Chargers": "DCH", "Delhi Capitals": "DC",
    "Gujarat Lions": "GL", "Gujarat Titans": "GT", "Kochi Tuskers Kerala": "KTK",
    "Kolkata Knight Riders": "KKR", "Lucknow Super Giants": "LSG", "Mumbai Indians": "MI",
    "Pune Warriors": "PWI", "Punjab Kings": "PBKS", "Rajasthan Royals": "RR",
    "Rising Pune Supergiant": "RPS", "Royal Challengers Bengaluru": "RCB",
    "Sunrisers Hyderabad": "SRH",
}


def _clubs_in_facts() -> set[str]:
    return {f for p in bingo_routes.facts().players.values() for f in p.franchises}


def _code_of_url(url: str) -> str:
    # "/static/crests/DC-1a2b3c4d5e.webp" -> "DC"
    return url.rsplit("/", 1)[1].rsplit("-", 1)[0]


def test_every_club_in_the_puzzles_reads_the_code_fans_know():
    assert {f: crests.franchise_code(f) for f in _clubs_in_facts()} == KNOWN


def test_a_renamed_club_reads_its_current_code_because_puzzles_name_it_by_its_current_name():
    # The code follows the name it is given; the puzzles give every club its canonical
    # (current) name, which is what keeps an era out of the code.
    clubs = _clubs_in_facts()
    assert {"Delhi Daredevils", "Kings XI Punjab", "Royal Challengers Bangalore"}.isdisjoint(clubs)
    assert {"Delhi Capitals", "Punjab Kings", "Royal Challengers Bengaluru"} <= clubs
    assert crests.franchise_code("Delhi Capitals") == "DC"
    assert crests.franchise_code("A side nobody has heard of") is None


def test_club_tags_put_each_code_under_its_own_crest():
    names = sorted(_clubs_in_facts())
    tags = crests.club_tags(names + ["Not a club"])
    assert [t["name"] for t in tags] == names          # order kept, a club with no crest left out
    for t in tags:
        assert t["code"] == KNOWN[t["name"]]
        assert _code_of_url(t["crest"]) == t["code"]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(bingo_routes, "today", lambda: datetime.date(2026, 10, 9))
    app = FastAPI()
    for r in (guess_routes, trio_routes, ground_routes):
        app.include_router(r.router)
    return TestClient(app)


def test_guess_the_players_clubs_tile_carries_each_clubs_code(client):
    pid = next(iter(bingo_routes.facts().players))
    r = client.post("/api/guess/play", json={"seed": 739898, "guess": pid}).json()
    clubs = [c for row in r["state"]["rows"] for t in row["tiles"] if t["key"] == "teams"
             for c in t["clubs"]]
    assert clubs
    for c in clubs:
        assert c["code"] == KNOWN[c["franchise"]]
        assert _code_of_url(c["crest"]) == c["code"]


def test_three_to_make_and_common_ground_send_clubs_beside_the_crests(client):
    t = trio_routes.trio()
    seed = 739898
    example = list(t.puzzle(seed).example)
    done = client.post("/api/trio/play", json={"seed": seed, "picks": example, "t": 12_000}).json()
    ground = client.get("/api/ground", params={"seed": seed}).json()
    players = done["picks"] + done["example"] + [ground["a"], ground["b"]]
    assert players
    for p in players:
        assert [c["crest"] for c in p["clubs"]] == p["crests"]
        names = bingo_routes.facts().players[p["person_id"]].franchises
        assert [c["code"] for c in p["clubs"]] == [KNOWN[f] for f in names]


def test_each_puzzle_page_draws_clubs_through_the_shared_helper():
    for name in ("guess.js", "trio.js", "commonground.js"):
        src = (STATIC / name).read_text()
        assert "pzClub" in src, name
        assert '<img class="gp-club"' not in src, name     # no crest drawn without its code


NODE = shutil.which("node")


def _run(js: str):
    src = (STATIC / "puzzle.js").read_text()
    start = src.index("function pzClubHtml")
    end = src.index("function pzMatches")
    stub = "function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;')" \
           ".replace(/>/g,'&gt;').replace(/\"/g,'&quot;');}\n"
    out = subprocess.run([NODE, "-e", stub + src[start:end] + f"\nconsole.log(JSON.stringify({js}))"],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_page_prints_the_code_under_the_crest_and_escapes_it():
    html = _run("pzClubHtml({crest:'/x.webp', code:'KKR', name:'Kolkata <Knight> Riders'}, 22, 'shared')")
    assert '<img class="gp-club shared" src="/x.webp"' in html
    assert "<b>KKR</b>" in html
    assert html.index("<img") < html.index("<b>KKR</b>")
    assert 'title="Kolkata &lt;Knight&gt; Riders"' in html
    assert 'class="gp-tag shared"' in html


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_a_response_from_before_the_codes_still_draws_its_crests():
    html = _run("pzClubsHtml({crests:['/a.webp','/b.webp']}, 20)")
    assert html.count("<img") == 2
    html = _run("pzClubsHtml({crests:['/a.webp'], clubs:[{crest:'/a.webp', code:'MI', name:'Mumbai Indians'}]}, 20)")
    assert "<b>MI</b>" in html
