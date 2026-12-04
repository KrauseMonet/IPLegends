"""[A360] Chat inside a room.

The rules that need no database (cleaning a message, who someone is in a room) run always.
The rest is SQL a fake connection cannot check -- a mute, the rate limits and the room's cap
live inside one INSERT, a removal hides a row, and the room's poll reads the newest id in a
subquery -- so it runs against a REAL Postgres, opt-in like tests/test_room_pg.py: point
IPLEGENDS_SCRATCH_DB at a throwaway, fully migrated database. Those tests COMMIT (each post
is its own request in production, and `now()` is fixed inside one transaction), and remove
the one room they create.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest

from web import room_chat, rooms
from web.kit import Kit

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")

CODE = "ZZCHT1"
HOST, GUEST, CPU, WATCHER = "hostid123", "guestid456", "cpuid789", "watchid000"


def _room(game="auction", watching=True) -> rooms.Room:
    r = rooms.Room(code=CODE, format="league", timer_seconds=30, seed=1, host_id=HOST,
                   game=game,
                   players={HOST: rooms.RoomPlayer(HOST, "Asha", False, franchise="MI"),
                            GUEST: rooms.RoomPlayer(GUEST, "Ben", False, franchise="KKR"),
                            CPU: rooms.RoomPlayer(CPU, "CSK", True, franchise="CSK")})
    if watching:
        r.spectators = {WATCHER: "Kiran"}
    return r


# --- no database ----------------------------------------------------------------------

def test_a_message_is_collapsed_to_one_line():
    assert room_chat.clean_body("  hi \n\n there\t you ") == "hi there you"


def test_an_empty_message_is_refused():
    with pytest.raises(rooms.RoomError):
        room_chat.clean_body(" \n ")


def test_a_message_over_280_characters_is_refused_and_280_is_not():
    assert len(room_chat.clean_body("x" * 280)) == 280
    with pytest.raises(rooms.RoomError, match="280"):
        room_chat.clean_body("x" * 281)


def test_control_characters_are_refused_but_an_emoji_joiner_is_not():
    assert room_chat.clean_body("👨‍👩‍👧") == "👨‍👩‍👧"
    for bad in ("a‮b", "a\x00b", "a​b"):      # RTL override, NUL, zero-width space
        with pytest.raises(rooms.RoomError, match="control"):
            room_chat.clean_body(bad)


def test_markup_is_kept_as_text_not_refused():
    # Escaping on the page is what makes it safe; "<3" is an ordinary thing to type.
    assert room_chat.clean_body("<3 <b>x</b>") == "<3 <b>x</b>"


def test_a_seat_posts_under_its_name_and_franchise():
    who = room_chat.sender_of(_room(), GUEST)
    assert who == dict(name="Ben", team="KKR", kit_colour=None, is_host=False,
                       is_watcher=False)
    assert room_chat.sender_of(_room(), HOST)["is_host"] is True


def test_a_draft_seat_posts_in_its_kit_colour():
    r = _room(game="draft")
    for p in r.players.values():
        p.franchise = None
    r.players[GUEST].kit = Kit("Ben XI", "BEN", "emerald")
    assert room_chat.sender_of(r, GUEST)["kit_colour"] == "emerald"


def test_a_watcher_posts_as_watching_and_a_watching_host_as_host():
    r = _room()
    assert room_chat.sender_of(r, WATCHER)["is_watcher"] is True
    del r.players[HOST]
    r.spectators[HOST] = "Asha"
    who = room_chat.sender_of(r, HOST)
    assert (who["is_host"], who["is_watcher"]) == (True, False)


def test_a_computer_seat_a_stranger_and_nobody_cannot_post():
    for pid in (CPU, "notinroom", None, ""):
        with pytest.raises(rooms.RoomError, match="not in this room"):
            room_chat.sender_of(_room(), pid)


# --- a real Postgres ------------------------------------------------------------------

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


def _age(conn, seconds=5):
    """Make every message so far `seconds` older, standing in for time passing."""
    conn.execute("update room_messages set created_at = created_at - make_interval(secs => %s) "
                 "where room_code = %s", (seconds, CODE))


@needs_pg
def test_the_room_read_carries_the_newest_message_id(pg):
    assert _load(pg).chat_seq == 0
    first = room_chat.post(pg, _load(pg), GUEST, "hello")
    mid = room_chat.post(pg, _load(pg), HOST, "hi")
    assert mid > first and _load(pg).chat_seq == mid


@needs_pg
def test_a_fetch_never_carries_anybodys_id(pg):
    room_chat.post(pg, _load(pg), GUEST, "hello")
    out = room_chat.fetch(pg, _load(pg), HOST)
    text = repr(out)
    for pid in (HOST, GUEST, WATCHER):
        assert pid not in text
    m = out["messages"][0]
    assert (m["name"], m["team"], m["body"], m["mine"], m["can_mute"]) == \
        ("Ben", "KKR", "hello", False, True)
    assert room_chat.fetch(pg, _load(pg), GUEST)["messages"][0]["mine"] is True


@needs_pg
def test_only_the_host_may_act_on_a_message_and_never_on_their_own(pg):
    room_chat.post(pg, _load(pg), HOST, "mine")
    room_chat.post(pg, _load(pg), GUEST, "theirs")
    host = {m["body"]: m["can_mute"] for m in room_chat.fetch(pg, _load(pg), HOST)["messages"]}
    assert host == {"mine": False, "theirs": True}
    guest = room_chat.fetch(pg, _load(pg), GUEST)["messages"]
    assert not any(m["can_mute"] for m in guest)


@needs_pg
def test_after_returns_only_newer_messages(pg):
    a = room_chat.post(pg, _load(pg), GUEST, "one")
    room_chat.post(pg, _load(pg), HOST, "two")
    assert [m["body"] for m in room_chat.fetch(pg, _load(pg), HOST, after=a)["messages"]] == ["two"]


@needs_pg
def test_a_second_post_within_a_second_is_refused_and_after_it_is_not(pg):
    room_chat.post(pg, _load(pg), GUEST, "one")
    with pytest.raises(rooms.RoomError, match="slow down"):
        room_chat.post(pg, _load(pg), GUEST, "two")
    room_chat.post(pg, _load(pg), HOST, "a different sender is not slowed")
    _age(pg, 2)
    room_chat.post(pg, _load(pg), GUEST, "two")


@needs_pg
def test_eight_posts_in_twenty_seconds_is_the_limit(pg):
    for i in range(7):
        pg.execute("insert into room_messages (room_code, sender, name, body, created_at) "
                   "values (%s, %s, 'Ben', 'x', now() - make_interval(secs => %s))",
                   (CODE, GUEST, 3 + i))
    room_chat.post(pg, _load(pg), GUEST, "the eighth is fine")
    _age(pg, 2)          # past the one-second gap, still inside the twenty-second window
    with pytest.raises(rooms.RoomError, match="slow down"):
        room_chat.post(pg, _load(pg), GUEST, "the ninth is not")


@needs_pg
def test_a_full_room_refuses_every_post(pg, monkeypatch):
    monkeypatch.setattr(room_chat, "ROOM_MAX", 2)
    room_chat.post(pg, _load(pg), GUEST, "one")
    room_chat.post(pg, _load(pg), HOST, "two")
    with pytest.raises(rooms.RoomError, match="full"):
        room_chat.post(pg, _load(pg), WATCHER, "three")


@needs_pg
def test_a_muted_sender_cannot_post_and_the_mute_moves_the_chat_on(pg):
    mid = room_chat.post(pg, _load(pg), GUEST, "spam")
    room_chat.mute(pg, _load(pg), HOST, mid)
    room = _load(pg)
    assert room.chat_seq > mid                    # a page polling the room fetches again
    _age(pg)
    with pytest.raises(rooms.RoomError, match="muted"):
        room_chat.post(pg, room, GUEST, "more")
    out = room_chat.fetch(pg, room, GUEST)
    assert (out["may_post"], out["muted"]) == (False, [])   # the list is the host's alone
    host = room_chat.fetch(pg, room, HOST)
    assert [u["name"] for u in host["muted"]] == ["Ben"]
    room_chat.unmute(pg, room, HOST, host["muted"][0]["id"])
    room_chat.post(pg, _load(pg), GUEST, "back")


@needs_pg
def test_the_host_cannot_mute_themselves_and_nobody_else_can_moderate(pg):
    mine = room_chat.post(pg, _load(pg), HOST, "mine")
    theirs = room_chat.post(pg, _load(pg), GUEST, "theirs")
    with pytest.raises(rooms.RoomError, match="themselves"):
        room_chat.mute(pg, _load(pg), HOST, mine)
    for act in (room_chat.mute, room_chat.remove):
        with pytest.raises(rooms.RoomError, match="only the host"):
            act(pg, _load(pg), GUEST, theirs)
    with pytest.raises(rooms.RoomError, match="only the host"):
        room_chat.set_watchers(pg, _load(pg), GUEST, False)
    with pytest.raises(rooms.RoomError, match="only the host"):
        room_chat.unmute(pg, _load(pg), WATCHER, 1)


@needs_pg
def test_a_removed_message_reaches_a_page_that_already_drew_it(pg):
    mid = room_chat.post(pg, _load(pg), GUEST, "something rude")
    seen = _load(pg).chat_seq
    room_chat.remove(pg, _load(pg), HOST, mid)
    assert _load(pg).chat_seq > seen
    out = room_chat.fetch(pg, _load(pg), GUEST, after=seen)
    gone = [m for m in out["messages"] if m["id"] == mid]
    assert gone and gone[0]["hidden"] and gone[0]["body"] is None
    assert "something rude" not in repr(out)


@needs_pg
def test_the_host_can_turn_the_chat_off_for_watchers_but_not_for_seats(pg):
    room_chat.set_watchers(pg, _load(pg), HOST, False)
    with pytest.raises(rooms.RoomError, match="watching"):
        room_chat.post(pg, _load(pg), WATCHER, "hi")
    room_chat.post(pg, _load(pg), GUEST, "seats still can")
    out = room_chat.fetch(pg, _load(pg), WATCHER)
    assert (out["may_post"], out["watchers_can_post"]) == (False, False)
    room_chat.set_watchers(pg, _load(pg), HOST, True)
    room_chat.post(pg, _load(pg), WATCHER, "hi")


@needs_pg
def test_the_chat_goes_with_its_room(pg):
    room_chat.post(pg, _load(pg), GUEST, "hello")
    mid = room_chat.post(pg, _load(pg), HOST, "hi")
    room_chat.mute(pg, _load(pg), HOST, mid - 1)
    pg.execute("delete from rooms where code = %s", (CODE,))
    for table in ("room_messages", "room_chat_mutes"):
        assert pg.execute(f"select count(*) from {table} where room_code = %s",
                          (CODE,)).fetchone()[0] == 0


@needs_pg
def test_the_routes_post_fetch_and_refuse(pg, monkeypatch):
    from fastapi.testclient import TestClient
    from web import app as app_mod

    @contextmanager
    def scratch():
        yield pg
    monkeypatch.setattr(app_mod, "_db", scratch)
    with TestClient(app_mod.app) as client:   # starts the app, so the deck is loaded
        _route_checks(client)


def _route_checks(client):
    r = client.post(f"/api/rooms/{CODE}/chat", json={"player_id": GUEST, "body": "hello"})
    assert r.status_code == 200
    assert [m["body"] for m in r.json()["messages"]] == ["hello"]
    assert GUEST not in r.text
    r = client.get(f"/api/rooms/{CODE}/chat", params={"player_id": HOST})
    assert r.json()["is_host"] is True and r.json()["messages"][0]["can_mute"] is True
    assert client.post(f"/api/rooms/{CODE}/chat",
                       json={"player_id": "stranger", "body": "hi"}).status_code == 400
    assert client.get("/api/rooms/NOROOM/chat").status_code == 404
    assert client.get(f"/api/rooms/{CODE}", params={"player_id": HOST}).json()["chat_seq"] == \
        r.json()["messages"][0]["id"]


# --- the page ---------------------------------------------------------------------------

STATIC = os.path.join(os.path.dirname(__file__), "..", "web", "static")


def _read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def test_the_room_page_loads_the_chat():
    assert "/static/room_chat.js?v=" in _read("room.html")


def test_every_room_payload_reaches_the_chat_before_the_staleness_check():
    """A poll that carries no new room state can still carry a new message, so the chat
    must see the payload before applyRoom discards it as not newer."""
    js = _read("room.js")
    body = js[js.index("function applyRoom(room){"):]
    body = body[:body.index("\n}\n")]
    assert "chatOnRoom(room)" in body
    assert body.index("chatOnRoom(room)") < body.index("return false")


def test_the_page_never_draws_a_message_or_name_unescaped():
    js = _read("room_chat.js")
    assert "esc(m.body)" in js and "esc(m.name)" in js
    # A confirm() dialog shows plain text, never markup; every other use is drawn.
    drawn = [ln for ln in js.splitlines() if "confirm(" not in ln]
    assert not any("${m.body}" in ln or "${m.name}" in ln for ln in drawn)
