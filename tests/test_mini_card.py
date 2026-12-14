"""The 2027 lot card [A359]: who the player is and what he has done, in his colours.

Each check recounts a figure from a source the card did not use -- the deck snapshot (built
from the database's deliveries), the official list, the stats file, the served crests.css --
rather than calling the builder twice. The page's cell arithmetic runs under node.
"""
from __future__ import annotations

import collections
import csv
from game import mini2027 as M
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from etl.derive_people import OVERRIDES
from tools import snapshot_deck
from tools.snapshot_mini import load_preset

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
PRESET = load_preset()
needs_preset = pytest.mark.skipif(PRESET is None, reason="no mini preset committed")


def _rows(name):
    return list(csv.DictReader((OVERRIDES / name).open(encoding="utf-8")))


def _pid(row):
    return (row.get("person_id_checked") or row.get("person_id") or "").strip()


@pytest.fixture(scope="module")
def official():
    return {r["sr"]: r for r in _rows("auction_2027_official.csv") if M.on_list(r)}


@pytest.fixture(scope="module")
def lot_by_sr(official):
    """sr -> the lot's person id, matched by the list's order (the preset keeps it)."""
    srs = sorted(official, key=int)
    assert len(srs) == len(PRESET.lots)
    return {sr: c.person_id for sr, (c, _b, _cap) in zip(srs, PRESET.lots)}


@needs_preset
def test_ipl_2026_figures_equal_the_decks_2026_card(official, lot_by_sr):
    """The IPL row is scanned from the archive; the card's box score comes from the
    database's deliveries. Two readings of the same season must agree on every count."""
    deck = snapshot_deck.deck_from(snapshot_deck.read_document())
    cards = {c.person_id: c for cs in deck.cards_by_fs.values() for c in cs if c.season_year == 2026}
    checked = 0
    for sr, pid in lot_by_sr.items():
        ipl = [f for f in PRESET.figures[pid] if f["comp"] == "ipl"]
        if not ipl:
            continue
        c = cards[_pid(official[sr])]
        f = ipl[0]
        assert f["season"] == "2026"
        assert f["runs"] == (c.bat_runs or 0) and f["balls"] == (c.bat_balls or 0), c.name
        assert f["wkts"] == (c.bowl_wickets or 0) and f["bowled"] == (c.bowl_balls or 0), c.name
        assert f["conceded"] == (c.bowl_runs or 0), c.name
        checked += 1
    assert checked >= 25          # every lot who played in 2026 (29 on the list)


@needs_preset
def test_an_ipl_row_is_shown_first_and_only_for_who_played(lot_by_sr):
    for pid in lot_by_sr.values():
        comps = [f["comp"] for f in PRESET.figures[pid]]
        played = PRESET.status[pid] == "played"
        assert ("ipl" in comps) == played, (pid, PRESET.status[pid], comps)
        if played:
            assert comps[0] == "ipl"


@needs_preset
def test_figures_are_the_stats_files_rows_for_the_linked_player(official, lot_by_sr):
    links = {r["sr"]: r for r in _rows("auction_2027_links.csv")}
    from game.mini2027 import link_id
    want = collections.defaultdict(collections.Counter)
    for s in _rows("auction_2027_stats.csv"):
        if s["cricsheet_id"] == link_id(links[s["sr"]]):
            want[s["sr"]][(s["comp"], s["season"], int(s["runs"]), int(s["wickets"]),
                           int(s["matches"]), s["best"])] += 1
    for sr, pid in lot_by_sr.items():
        got = collections.Counter((f["comp"], f["season"], f["runs"], f["wkts"], f["m"], f["best"])
                                  for f in PRESET.figures[pid])
        assert got == want.get(sr, collections.Counter()), official[sr]["name"]


@needs_preset
def test_no_note_writes_an_ipl_2026_line():
    """A played player's 2026 IPL season is on his card; his note stays one line."""
    for note in PRESET.notes.values():
        assert not any(line.startswith("IPL 2026:") for line in note.split("\n"))


@needs_preset
def test_the_profile_is_what_the_official_list_says(official, lot_by_sr):
    for sr, pid in lot_by_sr.items():
        p, r = PRESET.profiles[pid], official[sr]
        assert (p["country"], p["batting"], p["bowling"], p["team_2026"], p["capped"]) == \
               (r["country"], r["batting"], r["bowling"], r["team_2026"], r["status"])
        assert p["t20i"] == int(r["t20i_caps"] or 0) and p["ipl"] == int(r["ipl_caps"] or 0)
        assert p["test"] == int(r["test_caps"] or 0) and p["odi"] == int(r["odi_caps"] or 0)


def _contrast(a: str, b: str) -> float:
    # WCAG relative luminance written out here, not imported from web.colours
    def lum(h):
        def ch(x):
            x /= 255
            return x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4
        r, g, b_ = (int(h[i:i + 2], 16) for i in (1, 3, 5))
        return .2126 * ch(r) + .7152 * ch(g) + .0722 * ch(b_)
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def test_a_club_card_wears_exactly_its_crests_colours():
    from web.mini_card import tint
    css = (STATIC / "crests.css").read_text()
    served = {m[0]: {"team": m[1], "deep": m[2], "ink": m[3]} for m in re.findall(
        r"\.crest-(\w+)\{--team:(#\w+);--team-deep:(#\w+);--team-ink:(#\w+)\}", css)}
    for short in ("MI", "CSK", "KKR", "RCB", "RR", "SRH", "DC", "PBKS", "GT", "LSG"):
        assert tint({"team_2026": short, "country": "Australia"}) == served[short], short


def test_a_card_with_no_club_wears_its_countrys_colour_and_it_reads_on_navy():
    from web.mini_card import COUNTRY_COLOURS, NEUTRAL, tint
    for country, colour in COUNTRY_COLOURS.items():
        t = tint({"team_2026": "", "country": country})
        assert t["team"] == colour
        assert _contrast(colour, "#060d1f") >= 3, country
        assert _contrast(t["ink"], t["deep"]) >= 4.5, country
    assert tint({"team_2026": "", "country": "Atlantis"})["team"] == NEUTRAL
    # the two most common countries on a card with no club must not read alike
    assert COUNTRY_COLOURS["India"] != COUNTRY_COLOURS["Australia"]


@needs_preset
def test_every_country_on_the_list_has_its_own_colour(official):
    from web.mini_card import COUNTRY_CODES, COUNTRY_COLOURS
    for r in official.values():
        assert r["country"] in COUNTRY_COLOURS and r["country"] in COUNTRY_CODES, r["country"]


@needs_preset
def test_the_lot_carries_the_card_and_no_rating():
    from fastapi.testclient import TestClient
    from web.app import app
    with TestClient(app) as c:
        lot = c.get("/api/auction/AM7-MI-").json()["lot"]
        assert lot["card"]["rating"] is None and not lot["card"].get("skills")
        p, pid = lot["profile"], lot["card"]["person_id"]
        assert p["figures"] == PRESET.figures[pid] and p["figures"]     # the first lot has some
        assert p["country"] == PRESET.profiles[pid]["country"] and p["age"] == PRESET.ages.get(pid)
        flat = json.dumps(p)
        for word in ("rating", "display", "skill", "bat_scoring", "dismissal"):
            assert word not in flat, word
        # an ordinary auction's lot has no such card
        other = c.get("/api/auction/A7-MI-").json()["lot"]
        assert other is not None and other["profile"] is None


NODE = shutil.which("node")


def _node(script: str):
    src = (STATIC / "auction.js").read_text()
    block = src[src.index("// --- the 2027 lot card [A359]"):src.index("// --- the floor")]
    stubs = ("const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;');"
             "const ICON = {}; const keeperBadge = () => ''; const crestImg = () => '';"
             "const cr = l => 'Rs' + l; const CARD_STATUS = {played: {short: 'IPL 2026', long: 'x'}};\n")
    out = subprocess.run([NODE, "-e", stubs + block + "\n" + script],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


ROW = {"comp": "sma", "label": "SMAT", "season": "2026-27", "team": "Karnataka", "m": 6,
       "inn": 6, "runs": 194, "balls": 133, "outs": 5, "hs": 71, "hs_no": True, "fifties": 1,
       "hundreds": 0, "wkts": 1, "bowled": 65, "conceded": 60, "best": "1/12"}


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_page_works_out_strike_rate_and_economy_from_the_counts():
    got = _node("console.log(JSON.stringify(['runs','sr','hs','wkts','econ','best']"
                f".map(c => miniCell({json.dumps(ROW)}, c))))")
    assert got == [194, f"{100 * 194 / 133:.0f}", "71*", 1, f"{6 * 60 / 65:.2f}", "1/12"]
    # a discipline he did not bowl reads as a dash, never a nought
    none = dict(ROW, bowled=0, wkts=0, conceded=0, best="")
    cells = _node(f"console.log(JSON.stringify(['wkts','econ','best'].map(c => miniCell({json.dumps(none)}, c))))")
    assert all("mc-dash" in str(c) for c in cells)


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_a_players_own_discipline_comes_first():
    bowler = {"specialism": "BOWLER", "figures": [ROW]}
    batter = {"specialism": "BATTER", "figures": [ROW]}
    only_bat = {"specialism": "BATTER", "figures": [dict(ROW, bowled=0)]}
    got = _node(f"console.log(JSON.stringify([miniColumns({json.dumps(bowler)}),"
                f"miniColumns({json.dumps(batter)}), miniColumns({json.dumps(only_bat)})]))")
    assert got == [["wkts", "econ", "best", "runs", "sr", "hs"],
                   ["runs", "sr", "hs", "wkts", "econ", "best"], ["runs", "sr", "hs"]]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_bowling_styles_read_as_a_fan_says_them():
    styles = ["RIGHT ARM Fast Medium", "LEFT ARM Slow Orthodox", "LEFT ARM Unorthodox",
              "RIGHT ARM Off Spin", "RIGHT ARM Leg Spin", "LEFT ARM Fast", ""]
    got = _node(f"console.log(JSON.stringify({json.dumps(styles)}.map(miniBowling)))")
    assert got == ["Right-arm fast-medium", "Left-arm orthodox", "Left-arm wrist-spin",
                   "Off-spin", "Leg-spin", "Left-arm fast", ""]
