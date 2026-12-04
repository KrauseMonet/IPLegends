"""[A365] Reactions, @mentions and the auction's event lines; [A366] private messages and
trade cards. Most of this is SQL a fake connection cannot check -- who may fetch a private
message, a reaction moving the chat's number, the rate limits -- so it runs against a REAL
Postgres, opt-in like tests/test_room_chat.py. The event lines are checked on the fake
connection, which keeps every line written; the page wiring is read from its source.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from web import room_chat, rooms

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")

CODE = "ZZCHT2"
HOST, BEN, CARA, CPU, WATCHER = "hostid123", "benid4567", "caraid890", "cpuid789", "watchid000"


def _room() -> rooms.Room:
    r = rooms.Room(code=CODE, format="league", timer_seconds=30, seed=1, host_id=HOST,
                   game="auction",
                   players={HOST: rooms.RoomPlayer(HOST, "Asha", False, franchise="MI"),
                            BEN: rooms.RoomPlayer(BEN, "Ben", False, franchise="KKR"),
                            CARA: rooms.RoomPlayer(CARA, "Cara", False, franchise="RR"),
                            CPU: rooms.RoomPlayer(CPU, "CSK", True, franchise="CSK")})
    r.spectators = {WATCHER: "Kiran"}
    return r


@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH, autocommit=True)
    conn.execute("delete from rooms where code = %s", (CODE,))
    rooms._save_room(conn, _room())
    conn.execute("update rooms set spectators = %s where code = %s",
                 ('{"%s": "Kiran"}' % WATCHER, CODE))
    try:
        yield conn
    finally:
        conn.execute("delete from rooms where code = %s", (CODE,))
        conn.close()


def _load(conn):
    return rooms._load_room(conn, CODE, lock=False)


def _h(conn, member):
    return rooms.seat_handle(_load(conn), member)


def _post(conn, who, body, **kw):
    conn.execute("update room_messages set created_at = created_at - interval '5 seconds' "
                 "where room_code = %s", (CODE,))           # past the one-a-second limit
    return room_chat.post(conn, _load(conn), who, body, **kw)


def _age_reactions(conn, seconds=2):
    conn.execute("update room_message_reactions set created_at = created_at - "
                 "make_interval(secs => %s) where room_code = %s", (seconds, CODE))


def _reacts(out, mid):
    return {r["emoji"]: (r["n"], r["mine"]) for r in out["reactions"] if r["message"] == mid}


# --- reactions [A365] -------------------------------------------------------------------

@needs_pg
def test_a_reaction_toggles_and_each_change_moves_the_chats_number(pg):
    mid = _post(pg, BEN, "what a buy")
    seq0 = _load(pg).chat_seq
    assert room_chat.react(pg, _load(pg), HOST, mid, "🔥") is True
    seq1 = _load(pg).chat_seq
    assert seq1 > seq0
    room_chat.react(pg, _load(pg), CARA, mid, "🔥")
    seq2 = _load(pg).chat_seq
    out = room_chat.fetch(pg, _load(pg), HOST, 0)
    assert _reacts(out, mid) == {"🔥": (2, True)}
    with pytest.raises(rooms.RoomError):
        room_chat.react(pg, _load(pg), HOST, mid, "🔥")              # within the second
    _age_reactions(pg)
    assert room_chat.react(pg, _load(pg), HOST, mid, "🔥") is False     # taken back
    assert _load(pg).chat_seq > seq2, "taking one back must move the number too"
    assert _reacts(room_chat.fetch(pg, _load(pg), HOST, seq2), mid) == {"🔥": (1, False)}


@needs_pg
def test_only_changed_messages_reactions_are_sent_after_a_given_number(pg):
    a = _post(pg, BEN, "one")
    b = _post(pg, CARA, "two")
    room_chat.react(pg, _load(pg), HOST, a, "👏")
    seq = _load(pg).chat_seq
    room_chat.react(pg, _load(pg), HOST, b, "😂")
    out = room_chat.fetch(pg, _load(pg), HOST, seq)
    assert {r["message"] for r in out["reactions"]} == {b}


@needs_pg
def test_reactions_only_on_a_public_message_still_showing(pg):
    sysline = room_chat._system(pg, CODE, "hello")
    private = _post(pg, BEN, "psst", to=_h(pg, CARA))
    removed = _post(pg, BEN, "oops")
    room_chat.remove(pg, _load(pg), HOST, removed)
    for mid in (sysline, private, removed):
        with pytest.raises(rooms.RoomError):
            room_chat.react(pg, _load(pg), HOST, mid, "🔥")
    ok = _post(pg, BEN, "fine")
    with pytest.raises(rooms.RoomError, match="reactions on offer"):
        room_chat.react(pg, _load(pg), HOST, ok, "💩")


@needs_pg
def test_a_muted_person_or_a_silenced_watcher_cannot_react(pg):
    mid = _post(pg, BEN, "hi")
    room_chat.mute(pg, _load(pg), HOST, _post(pg, CARA, "spam"))
    with pytest.raises(rooms.RoomError):
        room_chat.react(pg, _load(pg), CARA, mid, "🔥")
    room_chat.set_watchers(pg, _load(pg), HOST, False)
    with pytest.raises(rooms.RoomError):
        room_chat.react(pg, _load(pg), WATCHER, mid, "🔥")


@needs_pg
def test_reactions_are_rate_limited(pg):
    """Twenty new reactions in twenty seconds, and one change a second to any one of them:
    toggling the same reaction reuses its row, so only the second rule can stop that."""
    mids = [_post(pg, BEN, f"m{i}") for i in range(room_chat.REACT_BURST + 1)]
    for mid in mids[:-1]:
        room_chat.react(pg, _load(pg), HOST, mid, "🔥")
    with pytest.raises(rooms.RoomError):
        room_chat.react(pg, _load(pg), HOST, mids[-1], "🔥")


# --- private messages [A366] -------------------------------------------------------------

@needs_pg
def test_a_private_message_reaches_its_two_people_and_nobody_else(pg):
    mid = _post(pg, BEN, "want Bumrah?", to=_h(pg, CARA))
    for who, sees in ((BEN, True), (CARA, True), (HOST, False), (WATCHER, False), (None, False)):
        out = room_chat.fetch(pg, _load(pg), who, 0)
        assert (mid in {m["id"] for m in out["messages"]}) is sees, who
    mine = next(m for m in room_chat.fetch(pg, _load(pg), BEN, 0)["messages"] if m["id"] == mid)
    theirs = next(m for m in room_chat.fetch(pg, _load(pg), CARA, 0)["messages"] if m["id"] == mid)
    assert mine["private"] and mine["with_name"] == "Cara"
    assert theirs["with_name"] == "Ben"
    text = json.dumps(room_chat.fetch(pg, _load(pg), CARA, 0))
    assert not any(i in text for i in (HOST, BEN, CARA, CPU, WATCHER))


@needs_pg
def test_the_host_cannot_remove_or_mute_through_a_private_message(pg):
    mid = _post(pg, BEN, "secret", to=_h(pg, CARA))
    with pytest.raises(rooms.RoomError):
        room_chat.remove(pg, _load(pg), HOST, mid)
    with pytest.raises(rooms.RoomError):
        room_chat.mute(pg, _load(pg), HOST, mid)


@needs_pg
def test_a_private_message_goes_only_to_another_person_playing(pg):
    for target, match in ((_h(pg, BEN), "another person"), (_h(pg, CPU), "another person"),
                          (_h(pg, WATCHER), "another person"), ("nobody", "another person")):
        with pytest.raises(rooms.RoomError, match=match):
            room_chat.post(pg, _load(pg), BEN, "hi", to=target)
    with pytest.raises(rooms.RoomError, match="between the people"):
        room_chat.post(pg, _load(pg), WATCHER, "hi", to=_h(pg, BEN))


@needs_pg
def test_private_messages_can_be_turned_off_both_ways(pg):
    room_chat.set_dm(pg, _load(pg), CARA, False)
    with pytest.raises(rooms.RoomError, match="not taking"):
        room_chat.post(pg, _load(pg), BEN, "hi", to=_h(pg, CARA))
    with pytest.raises(rooms.RoomError, match="turn your private messages on"):
        room_chat.post(pg, _load(pg), CARA, "hi", to=_h(pg, BEN))
    assert room_chat.fetch(pg, _load(pg), CARA, 0)["dm_off"] is True
    room_chat.set_dm(pg, _load(pg), CARA, True)
    _post(pg, BEN, "hi", to=_h(pg, CARA))


@needs_pg
def test_whom_you_may_message_is_named_by_handle(pg):
    out = room_chat.fetch(pg, _load(pg), BEN, 0)
    assert {d["name"] for d in out["dm_to"]} == {"Asha", "Cara"}
    assert all(d["to"].startswith("h") and d["to"] not in (HOST, CARA) for d in out["dm_to"])
    assert room_chat.fetch(pg, _load(pg), WATCHER, 0)["dm_to"] == []


# --- trade cards [A366] ------------------------------------------------------------------

@needs_pg
def test_an_offer_maker_posts_an_open_offer_as_a_card(pg, monkeypatch):
    from tests.test_rooms import DECK
    from web import room_auction as ra
    monkeypatch.setattr(ra, "PRE_AUCTION_ON", True)
    room, host = rooms.create_room(pg, "league", 30, "Asha", game="mini", pro=True)
    code = room.code
    try:
        rooms.choose_franchise(pg, code, host, "MI")
        _, ben = rooms.join_room(pg, code, "Ben", DECK)
        rooms.choose_franchise(pg, code, ben, "KKR")
        rooms.start_room(pg, code, host, DECK)
        load = lambda: rooms._load_room(pg, code, lock=False)    # noqa: E731
        give = ra.replay(load(), DECK).preset.squads["KKR"][0]
        ra.submit(pg, code, DECK, ra.offer, ben, rooms.seat_handle(load(), host),
                  give.person_id, None)
        with pytest.raises(rooms.RoomError, match="only the side"):
            room_chat.post_trade_card(pg, load(), DECK, host, 0)
        mid = room_chat.post_trade_card(pg, load(), DECK, ben, 0)
        msg = next(m for m in room_chat.fetch(pg, load(), host, 0)["messages"] if m["id"] == mid)
        assert msg["card"]["a"] == "KKR" and msg["card"]["b"] == "MI"
        assert msg["card"]["give"]["name"] == give.name and msg["card"]["get"] is None
        assert give.name in msg["body"]
        ra.submit(pg, code, DECK, ra.withdraw, ben, 0)
        with pytest.raises(rooms.RoomError, match="no longer"):
            room_chat.post_trade_card(pg, load(), DECK, ben, 0)
    finally:
        pg.execute("delete from rooms where code = %s", (code,))


# --- event lines [A365] -------------------------------------------------------------------

def test_every_sale_is_a_line_and_nothing_else_is(monkeypatch):
    from tests.test_rooms import FakeConn
    from tools import snapshot_deck
    from web import room_auction as ra
    doc = snapshot_deck.read_document()
    if doc is None:
        pytest.skip("no deck snapshot committed")
    DECK = snapshot_deck.deck_from(doc)
    monkeypatch.setattr(ra, "PRE_AUCTION_ON", True)
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mega")
    rooms.start_room(conn, room.code, host, DECK)
    ra.submit(conn, room.code, DECK, ra.start_bidding, host)
    ra.submit(conn, room.code, DECK, ra.pass_lot, host, "all")
    r = ra.replay(rooms._load_room(conn, room.code, lock=False), DECK)
    lines = [b for c, n, b in conn.messages if c == room.code and n == room_chat.EVENT_NAME]
    assert lines[0] == "The bidding has started."
    sold = [s for s in r.auction.sales if s.winner is not None]
    sale_lines = [b for b in lines if b.startswith("🔨")]
    assert len(sale_lines) == len(sold) > 0
    first = sold[0]
    assert sale_lines[0].startswith(f"🔨 {first.lot.card.name} to "
                                    f"{r.auction.teams[first.winner].short} for ")
    if r.phase == "twelve":
        assert lines[-1].startswith("The auction is over")


def test_a_trade_is_a_line(monkeypatch):
    from tests.test_rooms import DECK, FakeConn
    from web import room_auction as ra
    monkeypatch.setattr(ra, "PRE_AUCTION_ON", True)
    conn = FakeConn()
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mini", pro=True)
    rooms.choose_franchise(conn, room.code, host, "MI")
    _, ben = rooms.join_room(conn, room.code, "Ben", DECK)
    rooms.choose_franchise(conn, room.code, ben, "KKR")
    rooms.start_room(conn, room.code, host, DECK)
    load = lambda: rooms._load_room(conn, room.code, lock=False)    # noqa: E731
    give = ra.replay(load(), DECK).preset.squads["KKR"][0]
    ra.submit(conn, room.code, DECK, ra.offer, ben, rooms.seat_handle(load(), host),
              give.person_id, None)
    ra.submit(conn, room.code, DECK, ra.answer, host, 0, True)
    lines = [b for c, n, b in conn.messages if n == room_chat.EVENT_NAME]
    assert any(b.startswith(f"🔁 Trade: KKR sell {give.name} to MI for ") for b in lines)


# --- the page ---------------------------------------------------------------------------

JS = (Path(__file__).parent.parent / "web" / "static" / "room_chat.js").read_text()


def test_the_page_sends_a_private_message_with_its_handle():
    send = JS[JS.index("async function chatSend"):]
    send = send[:send.index("\n}\n")]
    assert re.search(r"to:\s*CHAT\.to", send)


def test_the_page_offers_the_reactions_the_database_allows():
    sql = (Path(__file__).parent.parent / "migrations" / "071_room_chat_more.sql").read_text()
    allowed = re.search(r"emoji in \(([^)]*)\)", sql).group(1)
    db = re.findall(r"'([^']+)'", allowed)
    page = re.findall(r"'([^']+)'", re.search(r"CHAT_REACTIONS = \[([^\]]*)\]", JS).group(1))
    assert db == page == list(room_chat.EMOJI)


def test_event_lines_can_be_hidden_and_mentions_are_drawn_escaped():
    render = JS[JS.index("function chatRender()"):]
    assert "m.event && !CHAT.showEvents" in render
    assert "chatMentionsHtml(esc(m.body))" in render
