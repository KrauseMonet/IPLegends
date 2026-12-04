"""[A364] A page is sent only its OWN seat id. A seat's (or watcher's) id is the only proof
of who somebody is in a room (A233), and every room response used to carry everybody's --
so anybody in a room could bid, kick or trade as anybody else. Now every other seat, the
host and the player whose turn it is appear as a HANDLE, a keyed hash of the id that
cannot be turned back into it; a page names a seat by handle to kick it, hand it the room
or offer it a trade.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.test_rooms import DECK, FakeConn
from web import app as app_mod
from web import room_auction as ra
from web import rooms


@pytest.fixture
def conn(monkeypatch):
    # a draft room's deal lists unrated players, which the app loads at start-up
    monkeypatch.setitem(app_mod.STATE, "unrated", {})
    return FakeConn()


def _three(conn):
    room, host = rooms.create_room(conn, "cup", 15, "Host")
    _, ben = rooms.join_room(conn, room.code, "Ben", DECK)
    _, cara = rooms.join_room(conn, room.code, "Cara", DECK)
    return room.code, host, ben, cara


def _load(conn, code):
    return rooms._load_room(conn, code, lock=False)


def _ids(room):
    return set(room.players) | set(room.spectators) | {room.host_id}


# --- the rule ---------------------------------------------------------------------------

def test_a_handle_is_stable_per_room_and_names_its_seat_back():
    room = rooms.Room(code="AAAAAA", format="final", timer_seconds=15, seed=1, host_id="x",
                      players={"x": rooms.RoomPlayer("x", "X", False),
                               "y": rooms.RoomPlayer("y", "Y", False)})
    other = rooms.Room(code="BBBBBB", format="final", timer_seconds=15, seed=1, host_id="x",
                       players=dict(room.players))
    h = rooms.seat_handle(room, "y")
    assert h != "y" and h == rooms.seat_handle(room, "y")
    assert h != rooms.seat_handle(other, "y"), "one seat id never gives the same handle twice"
    assert rooms.resolve_member(room, h) == "y"
    assert rooms.resolve_member(room, "y") == "y"
    assert rooms.resolve_member(room, "nobody") is None


def test_a_seat_is_sent_its_own_id_and_nobody_elses(conn):
    code, host, ben, cara = _three(conn)
    room = _load(conn, code)
    text = app_mod._room_state_out(room, DECK, ben).model_dump_json()
    assert ben in text
    for other in (host, cara):
        assert other not in text, "another seat's id must never reach a page"
        assert rooms.seat_handle(room, other) in text


def test_the_host_and_the_seat_whose_turn_it_is_are_handles_to_everybody_else(conn):
    code, host, ben, cara = _three(conn)
    room = _load(conn, code)
    assert app_mod._room_state_out(room, DECK, cara).host_id == rooms.seat_handle(room, host)
    assert app_mod._room_state_out(room, DECK, host).host_id == host, "the host sees itself"
    out = app_mod.RoomStateOut.model_construct(host_id=host, active_player_id=ben)
    app_mod._public_ids(out, room, cara)
    assert out.active_player_id == rooms.seat_handle(room, ben)


def test_a_watcher_or_a_stranger_sees_no_id_at_all(conn):
    code, host, ben, cara = _three(conn)
    room = _load(conn, code)
    for caller in (None, "stranger"):
        text = app_mod._room_state_out(room, DECK, caller).model_dump_json()
        assert not any(i in text for i in _ids(room))


def test_nested_fields_and_maps_keyed_by_a_seat_are_masked_too():
    """The match's fixture pids and the legends maps sit deep in the response."""
    room = rooms.Room(code="CCCCCC", format="final", timer_seconds=15, seed=1, host_id="me",
                      players={"me": rooms.RoomPlayer("me", "Me", False),
                               "you": rooms.RoomPlayer("you", "You", False)})
    m = app_mod.RoomCurrentMatchOut.model_construct(a_pid="me", b_pid="you",
                                                   pending_toss_winner_pid="you")
    out = app_mod._public_ids({"current": [m], "legends": None}, room, "me")
    h = rooms.seat_handle(room, "you")
    assert (m.a_pid, m.b_pid, m.pending_toss_winner_pid) == ("me", h, h)
    holder = app_mod.RoomStateOut.model_construct(legends={"you": None, "me": None},
                                                  more_legends={"you": []})
    app_mod._public_ids(holder, room, "me")
    assert set(holder.legends) == {h, "me"} and set(holder.more_legends) == {h}
    assert out["current"][0] is m


# --- naming a seat by its handle --------------------------------------------------------

def test_the_host_kicks_and_hands_over_by_handle(conn):
    code, host, ben, cara = _three(conn)
    room = _load(conn, code)
    rooms.kick_player(conn, code, host, rooms.seat_handle(room, cara))
    assert cara not in _load(conn, code).players
    rooms.hand_host(conn, code, host, rooms.seat_handle(room, ben))
    assert _load(conn, code).host_id == ben


def test_a_handle_gives_no_power_to_act_as_its_seat(conn):
    code, host, ben, cara = _three(conn)
    room = _load(conn, code)
    with pytest.raises(rooms.RoomError):
        rooms.kick_player(conn, code, rooms.seat_handle(room, host), cara)
    with pytest.raises(rooms.RoomError):
        rooms.set_ready(conn, code, rooms.seat_handle(room, ben), True)


def test_a_trade_offer_names_the_other_side_by_handle(conn, monkeypatch):
    monkeypatch.setattr(ra, "PRE_AUCTION_ON", True)
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mini", pro=True)
    rooms.choose_franchise(conn, room.code, host, "MI")
    _, ben = rooms.join_room(conn, room.code, "Ben", DECK)
    rooms.choose_franchise(conn, room.code, ben, "KKR")
    rooms.start_room(conn, room.code, host, DECK)
    loaded = _load(conn, room.code)
    r = ra.replay(loaded, DECK)
    give = r.preset.squads["KKR"][0].person_id
    ra.submit(conn, room.code, DECK, ra.offer, ben, rooms.seat_handle(loaded, host), give, None)
    offers = ra.replay(_load(conn, room.code), DECK).offers
    assert len(offers) == 1 and offers[0].b == r.team_of[host]
    out = app_mod._room_state_out(_load(conn, room.code), DECK, ben)
    sides = json.loads(out.model_dump_json())["auction"]["trade"]
    assert host not in json.dumps(sides)


# --- nothing reaches a page around the mask ----------------------------------------------

def test_every_room_and_match_response_is_built_through_the_mask():
    """A response built some other way would carry every id again; the two builders that
    make one are only ever called from the masked wrappers."""
    src = Path(app_mod.__file__).read_text()
    for builder, wrapper in (("_room_state_core(", "def _room_state_out"),
                             ("_auction_room_state_out(", "def _room_state_core"),
                             ("_room_match_shown(", "def _room_match_out")):
        calls = [m.start() for m in re.finditer(re.escape(builder), src)
                 if not src[max(0, m.start() - 4):m.start()].endswith("def ")]
        for at in calls:
            owner = src.rfind("\ndef ", 0, at)
            assert src[owner + 1:].startswith(wrapper[0:]), \
                f"{builder} called outside {wrapper}"


def test_both_wrappers_mask_what_they_return():
    src = Path(app_mod.__file__).read_text()
    for wrapper in ("def _room_state_out", "def _room_match_out"):
        body = src[src.index(wrapper):]
        body = body[:body.index("\ndef ", 1)]
        assert "_public_ids(" in body, f"{wrapper} returns ids unmasked"


def test_the_trade_preview_takes_the_other_side_by_handle(conn, monkeypatch):
    from contextlib import contextmanager
    monkeypatch.setattr(ra, "PRE_AUCTION_ON", True)
    monkeypatch.setitem(app_mod.STATE, "deck", DECK)
    room, host = rooms.create_room(conn, "league", 30, "Asha", game="mini", pro=True)
    rooms.choose_franchise(conn, room.code, host, "MI")
    _, ben = rooms.join_room(conn, room.code, "Ben", DECK)
    rooms.choose_franchise(conn, room.code, ben, "KKR")
    rooms.start_room(conn, room.code, host, DECK)

    @contextmanager
    def fake_db():
        yield conn
    monkeypatch.setattr(app_mod, "_db", fake_db)
    loaded = _load(conn, room.code)
    give = ra.replay(loaded, DECK).preset.squads["KKR"][0].person_id
    out = app_mod.room_auction_trade_check(room.code, ben, rooms.seat_handle(loaded, host), give)
    assert not any("between the people" in e for e in out.errors)
