"""The post-auction squad sheet [A353]: how each player came to a squad, and the sheet's model.

`game.auction.acquisitions` reads the sale log; these tests recount the same thing from the
log by a different route (counting kinds of sale per team) rather than calling it twice.
The page side (`squadsheet.js`) runs under node.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
from collections import Counter

import pytest

import game.auction as au
from tools import snapshot_deck

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
DOC = snapshot_deck.read_document()
needs_snapshot = pytest.mark.skipif(DOC is None, reason="no deck snapshot committed")


@pytest.fixture(scope="module")
def deck():
    return snapshot_deck.deck_from(DOC)


def _expected(auction: au.Auction, team: au.Team) -> Counter:
    """Per kind, counted from the sale log and the team -- not from `acquisitions`."""
    mine = [s for s in auction.sales if s.winner == team.index]
    rtm = sum(1 for s in mine if s.rtm is not None and s.rtm.matched)
    fill = sum(1 for s in mine if s.round == "fill")
    legends = len(team.legends)
    bought = len(team.squad) - team.retained - legends - rtm - fill
    return Counter({k: v for k, v in {"retained": team.retained, "rtm": rtm, "fill": fill,
                                      "bought": bought, "legend": legends}.items() if v})


@needs_snapshot
def test_every_squad_reads_as_its_sale_log_says(deck):
    kinds = Counter()
    for seed in range(4):
        a = au.run_auction(deck, seed, mega=True)
        for t in a.teams:
            got = au.acquisitions(a, t)
            assert len(got) == len(t.squad)
            assert Counter(got) == _expected(a, t), (seed, t.short)
            # retentions are the squad's first places, and read so
            assert got[:t.retained] == ["retained"] * t.retained
            kinds.update(got)
    # the fixture must exercise every kind an auction alone can produce
    for k in ("retained", "bought", "rtm", "fill"):
        assert kinds[k] > 0, k


@needs_snapshot
def test_a_right_to_match_reads_as_its_holder_s_and_not_the_loser_s(deck):
    """Matched, he is the holder's RTM signing; a card played and NOT matched leaves him
    the winner's ordinary buy -- both happen in every mega auction (seed 0: seven each)."""
    seen = Counter()
    a = au.run_auction(deck, 0, mega=True)
    for s in a.sales:
        if s.rtm is None:
            continue
        buyer = a.teams[s.winner]
        i = next(i for i, c in enumerate(buyer.squad) if c is s.lot.card)
        assert au.acquisitions(a, buyer)[i] == ("rtm" if s.rtm.matched else "bought")
        seen[s.rtm.matched] += 1
    assert seen[True] and seen[False]


@needs_snapshot
def test_a_traded_player_reads_as_traded_on_both_sides(deck):
    a = au.run_auction(deck, 3, mega=True)
    x, y = a.teams[0], a.teams[1]
    give = x.squad[0]                      # a retention: it stops being one when he leaves
    get = next(c for i, c in enumerate(y.squad) if i >= y.retained)
    before_x = au.acquisitions(a, x)
    au.apply_trade(x, y, give, get)
    after_x, after_y = au.acquisitions(a, x), au.acquisitions(a, y)
    assert after_x[-1] == "traded" and after_y[-1] == "traded"
    # nobody else on x changed how they read
    assert after_x[:-1] == before_x[1:]


@needs_snapshot
def test_a_legend_reads_as_a_legend(deck):
    a = au.run_auction(deck, 1)
    t = a.teams[2]
    lg = t.squad[-1]
    t.legends = [lg]
    assert au.acquisitions(a, t)[-1] == "legend"


@needs_snapshot
def test_the_api_carries_how_each_player_came(deck, monkeypatch):
    from web import app as webapp
    from web import auction_session as A
    monkeypatch.setitem(webapp.STATE, "deck", deck)
    r = A.pass_lots(deck, A.new_state(11, "KKR"), "all")
    while r.phase == "fill":
        r = A.fill(deck, r.state, 0)
    out = webapp.auction_get(r.state)
    assert out.squad and {s.how for s in out.squad} == {"fill"}
    assert out.squad_final is True
    # mid-auction, the squad is not final
    mid = webapp.auction_get(A.new_state(11, "KKR"))
    assert mid.squad_final is False


# --- the page -------------------------------------------------------------------------------

NODE = shutil.which("node")


def _node(script: str):
    src = (STATIC / "squadsheet.js").read_text()
    full = "const SITE_ORIGIN = 'https://fineleg.app';\n" + src + "\n" + script
    out = subprocess.run([NODE, "-e", full], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _card(name, rating=80, overseas=False):
    return {"name": name, "rating": rating, "overseas": overseas, "kind": "batter", "positions": [1, 2, 3]}


AUC = {
    "you": "MI", "franchise": "Mumbai Indians", "mega": True, "mini": False,
    "ratings_hidden": False, "squad_overseas_cap": 8,
    "teams": [{"short": "MI", "purse": 95, "owner": None}, {"short": "CSK", "purse": 10}],
    "squad": [
        {"card": _card("Kept A", 95, True), "price": 1800, "how": "retained"},
        {"card": _card("Fill B"), "price": 30, "how": "fill"},
        {"card": _card("Star C", 92), "price": 2050, "how": "bought"},
        {"card": _card("Traded D"), "price": 900, "how": "traded"},
        {"card": _card("Rtm E", 88, True), "price": 90, "how": "rtm"},
        {"card": _card("Legend F", 99), "price": 0, "how": "legend"},
    ],
}


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_sheet_model_splits_signings_from_keepers_and_prices_them():
    m = _node(f"console.log(JSON.stringify(ssModel({json.dumps(AUC)})))")
    assert [r["card"]["name"] for r in m["signed"]] == ["Star C", "Traded D", "Rtm E", "Fill B"]
    assert [r["card"]["name"] for r in m["kept"]] == ["Kept A", "Legend F"]
    # a traded player's price was paid by his old team, not at this auction
    assert m["spent"] == 2050 + 90 + 30
    assert m["keptCost"] == 1800
    assert (m["size"], m["overseas"], m["purse"]) == (6, 2, 95)
    assert m["ratings"] is True and m["format"] == "mega"


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_a_mini_auction_sheet_shows_no_ratings_and_old_responses_still_read():
    old = json.loads(json.dumps(AUC))
    old.update(mini=True, mega=False, ratings_hidden=True)
    for s in old["squad"]:          # a response from before A353 carries no `how`
        s["retained"] = s.pop("how") == "retained"
    m = _node(f"console.log(JSON.stringify(ssModel({json.dumps(old)})))")
    assert m["ratings"] is False and m["format"] == "mini"
    assert [r["card"]["name"] for r in m["kept"]] == ["Kept A"]
    assert all(r["how"] == "bought" for r in m["signed"])


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_share_line_names_the_dearest_buy_and_never_the_auction_state():
    t = _node(f"console.log(JSON.stringify(ssShareText(ssModel({json.dumps(AUC)}))))")
    assert "Star C at ₹20.5 cr" in t and "4 new signings" in t
    assert t.endswith("https://fineleg.app/auction")
    assert "#" not in t


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_a_watcher_with_no_squad_gets_no_sheet():
    m = _node("console.log(JSON.stringify([ssModel({you: null, squad: []}), ssModel(null)]))")
    assert m == [None, None]


@pytest.mark.parametrize("page", ["auction.html", "room.html"])
def test_both_auction_pages_load_the_sheet_before_the_floor(page):
    html = (STATIC / page).read_text()
    order = [re.search(rf'<script src="/static/{n}\?v=', html) for n in
             ("statcard.js", "squadsheet.js", "auction.js")]
    assert all(order), page
    assert order[0].start() < order[1].start() < order[2].start()


def test_the_twelve_and_wait_screens_draw_the_sheet():
    js = (STATIC / "auction.js").read_text()
    twelve = re.search(r"function renderTwelve\(\)\{[\s\S]*?\n\}", js).group(0)
    wait = re.search(r"function renderWait\(\)\{[\s\S]*?\n\}", js).group(0)
    assert "ssRender('aucTwelve')" in twelve
    assert "ssRender('aucWait', d.squad_final)" in wait


@needs_snapshot
def test_a_room_s_sheet_waits_for_the_auction_to_end_and_reads_the_real_retentions(deck, monkeypatch):
    """A room's wait screen is also shown mid-auction; `squad_final` keeps the sheet off it
    until the squads are done. A mini room's real retained squad reads as retained."""
    import tests.test_room_auction as T
    from web import app as webapp
    monkeypatch.setitem(webapp.STATE, "deck", deck)
    clock = T.Clock()                               # the room tests' own clock
    monkeypatch.setattr(T.ra.time, "time", clock)
    monkeypatch.setattr(T.rooms.time, "time", clock)
    conn = T.FakeConn()
    code, (host,) = T.mini_room(conn, deck, clock, humans=(("Asha", "MI"),))
    floor = webapp._room_auction_out(T.load(conn, code), deck, host)
    assert floor.squad_final is False
    room = T.run_to_the_end(conn, code, deck, clock)
    done = webapp._room_auction_out(room, deck, host)
    assert done.squad_final is True
    hows = [s.how for s in done.squad]
    assert hows[0] == "retained" and "retained" in hows and set(hows) - {"retained"}
    # the retained ones are the real squad's, in front
    first_new = next(i for i, h in enumerate(hows) if h != "retained")
    assert all(h != "retained" for h in hows[first_new:])


# --- [A376] the sheet once the matches have started ------------------------------------------

@needs_snapshot
def test_a_finished_room_still_carries_each_seats_final_squad(deck, monkeypatch):
    """The room's own payload keeps the auction once its status is 'complete' -- the
    status the whole match phase runs under -- so the sheet needs no fetch of its own."""
    from tests.test_room_auction import Clock, run_to_the_end, two_human_room
    from tests.test_rooms import FakeConn
    from web import app as webapp
    from web import room_auction as ra
    from web import rooms
    c = Clock()
    monkeypatch.setattr(ra.time, "time", c)
    monkeypatch.setattr(rooms.time, "time", c)
    monkeypatch.setitem(webapp.STATE, "deck", deck)
    conn = FakeConn()
    code, host, guest = two_human_room(conn, deck, c)
    room = run_to_the_end(conn, code, deck, c)
    assert room.status == "complete"
    for pid, short in ((host, "MI"), (guest, "CSK")):
        out = webapp._auction_room_state_out(room, deck, pid)
        assert out.status == "complete" and out.auction is not None
        a = out.auction
        assert a.squad_final is True and a.you == short
        assert len(a.squad) == au.SQUAD_SIZE


def test_the_season_page_offers_the_sheet_for_an_auction_season():
    html = (STATIC / "season.html").read_text()
    order = [re.search(rf'<script src="/static/{n}\?v=', html) for n in
             ("statcard.js", "squadsheet.js", "season.js")]
    assert all(order)
    assert order[0].start() < order[1].start() < order[2].start()
    # on the finished season and in the match-by-match reveal, hidden until it is an auction
    assert html.count('data-squad-sheet onclick="openSquadSheet(this)"') == 2
    js = (STATIC / "season.js").read_text()
    assert "querySelectorAll('[data-squad-sheet]').forEach(b => b.classList.remove('hide'))" in js
    sheet = re.search(r"async function openSquadSheet\(ctrl\)\{[\s\S]*?\n\}", js).group(0)
    assert "SEASON_STATE.split('~')[0]" in sheet
    assert "`/api/auction/${auctionState}`" in sheet and "ssOpen(SS_AUCTION)" in sheet


def test_the_room_offers_the_sheet_once_the_matches_have_started():
    js = (STATIC / "room.js").read_text()
    has = re.search(r"function roomHasSheet\(\)\{[\s\S]*?\n\}", js).group(0)
    assert "a.squad_final" in has and "a.you" in has
    assert "ssOpen(ROOM.auction)" in js
    # the finished screen, the squad review, the waiting screens and the knocked-out card
    assert "+ roomSheetBtn();" in js
    assert js.count("${roomSheetRow()}") >= 3
    start = re.search(r"function renderRoomStartReview\(m\)\{[\s\S]*?\n\}", js).group(0)
    assert "roomSheetBtn()" in start and "roomSheetRow()" in start
    out = re.search(r"function roomSpectateChoiceHtml\(\)\{[\s\S]*?\n\}", js).group(0)
    assert "roomSheetBtn()" in out


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_sheet_opens_from_any_auction_payload_not_only_the_floors():
    got = _node("""
      let drawn = null;
      global.scShow = async (draw, name, text) => { drawn = name; };
      (async () => {
        await ssOpen(%s);
        console.log(JSON.stringify(drawn));
      })();""" % json.dumps(AUC))
    assert got == "mi-squad-sheet.png"
