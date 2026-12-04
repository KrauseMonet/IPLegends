"""[A361] Scheduling a room, who is here, who is ready, and handing the host on.

The rules that need no database (online, ready, when the host counts as away) run on
hand-built rooms. Everything that writes -- the schedule, presence, ready, the host, the
sweep and the open list -- runs against a REAL Postgres, opt-in through
IPLEGENDS_SCRATCH_DB like tests/test_room_pg.py, because what matters there is SQL a fake
connection only imitates: which rooms a sweep deletes, which writes move `version`.
"""

from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager

import pytest

from web import rooms

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")

CODE = "ZZSCHD"
OTHER = "ZZSCHE"
HOST, GUEST, WATCHER = "hostpid0001", "guestpid001", "watchpid001"


def _room(code=CODE, is_open=True, status="lobby") -> rooms.Room:
    return rooms.Room(
        code=code, format="league", timer_seconds=30, seed=7, host_id=HOST, game="auction",
        is_open=is_open, status=status,
        players={HOST: rooms.RoomPlayer(HOST, "Asha", False),
                 GUEST: rooms.RoomPlayer(GUEST, "Ben", False),
                 "cpu1": rooms.RoomPlayer("cpu1", "CPU", True)})


# --- the rules, on hand-built rooms -----------------------------------------------------

def test_online_means_a_poll_within_45_seconds():
    r = _room()
    r.presence = {HOST: {"age": 45.0, "ready": False}, GUEST: {"age": 46.0, "ready": True}}
    assert rooms.is_online(r, HOST)
    assert not rooms.is_online(r, GUEST)
    assert not rooms.is_online(r, "nobody") and not rooms.is_online(r, None)


def test_ready_is_read_from_presence_and_absent_is_not_ready():
    r = _room()
    r.presence = {GUEST: {"age": 300.0, "ready": True}}
    assert rooms.is_ready(r, GUEST)
    assert not rooms.is_ready(r, HOST)


def test_the_host_is_away_only_ten_minutes_past_the_time_and_five_minutes_unseen():
    now = 1_900_000_000.0
    r = _room()
    r.scheduled_at = now - 600                          # exactly ten minutes past
    r.presence = {HOST: {"age": 301.0, "ready": False}}
    assert rooms.host_away(r, now)
    assert not rooms.host_away(r, now - 1)              # a second short of ten minutes
    r.presence = {HOST: {"age": 300.0, "ready": False}}
    assert not rooms.host_away(r, now)                  # seen five minutes ago: still here
    r.presence = {}
    assert rooms.host_away(r, now)                      # never seen at all


def test_an_unscheduled_or_started_room_never_has_an_away_host():
    now = 1_900_000_000.0
    r = _room()
    assert not rooms.host_away(r, now)                  # nobody scheduled it
    r.scheduled_at = now - 3600
    r.status = "auctioning"
    assert not rooms.host_away(r, now)


# --- a real Postgres --------------------------------------------------------------------

@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH, autocommit=True)
    conn.execute("delete from rooms where code in (%s, %s)", (CODE, OTHER))
    rooms._save_room(conn, _room())
    conn.execute("update rooms set spectators = %s where code = %s",
                 ('{"%s": "Kiran"}' % WATCHER, CODE))
    try:
        yield conn
    finally:
        conn.execute("delete from rooms where code in (%s, %s)", (CODE, OTHER))
        conn.close()


def _load(conn, code=CODE):
    return rooms._load_room(conn, code, lock=False)


def _version(conn, code=CODE):
    return conn.execute("select version from rooms where code = %s", (code,)).fetchone()[0]


@needs_pg
def test_the_host_schedules_and_clears_and_each_moves_the_version(pg):
    when = round(time.time()) + 3600
    v0 = _version(pg)
    rooms.set_schedule(pg, CODE, HOST, when)
    assert _load(pg).scheduled_at == pytest.approx(when)
    assert _version(pg) == v0 + 1
    rooms.set_schedule(pg, CODE, HOST, None)
    assert _load(pg).scheduled_at is None
    assert _version(pg) == v0 + 2


@needs_pg
def test_only_the_host_schedules_and_only_a_minute_to_fourteen_days_ahead(pg):
    now = time.time()
    with pytest.raises(rooms.RoomError, match="only the host"):
        rooms.set_schedule(pg, CODE, GUEST, now + 3600)
    with pytest.raises(rooms.RoomError, match="a minute"):
        rooms.set_schedule(pg, CODE, HOST, now + 30)
    with pytest.raises(rooms.RoomError, match="14 days"):
        rooms.set_schedule(pg, CODE, HOST, now + 14 * 86400 + 120)
    rooms.set_schedule(pg, CODE, HOST, now + 14 * 86400 - 120)   # inside both bounds
    pg.execute("update rooms set status = 'auctioning' where code = %s", (CODE,))
    with pytest.raises(rooms.RoomError, match="already started"):
        rooms.set_schedule(pg, CODE, HOST, now + 3600)


@needs_pg
def test_a_poll_marks_a_seat_or_watcher_here_without_moving_the_version(pg):
    v0 = _version(pg)
    for member in (GUEST, WATCHER):
        room = _load(pg)
        rooms.note_presence(pg, room, member)
        assert rooms.is_online(room, member), "the poll's own answer counts its caller"
        assert rooms.is_online(_load(pg), member)
    assert _version(pg) == v0, "presence is not a state change pages must reorder on"


@needs_pg
def test_a_stranger_or_nobody_leaves_no_presence(pg):
    rooms.note_presence(pg, _load(pg), "stranger")
    rooms.note_presence(pg, _load(pg), None)
    assert pg.execute("select count(*) from room_presence where room_code = %s",
                      (CODE,)).fetchone()[0] == 0


@needs_pg
def test_presence_is_written_at_most_every_twenty_seconds(pg):
    rooms.note_presence(pg, _load(pg), GUEST)
    pg.execute("update room_presence set seen_at = now() - interval '10 seconds' "
               "where room_code = %s", (CODE,))
    rooms.note_presence(pg, _load(pg), GUEST)            # 10s old: no write
    age = _load(pg).presence[GUEST]["age"]
    assert age >= 9.5
    pg.execute("update room_presence set seen_at = now() - interval '25 seconds' "
               "where room_code = %s", (CODE,))
    rooms.note_presence(pg, _load(pg), GUEST)            # 25s old: refreshed
    assert _load(pg).presence[GUEST]["age"] < 5


@needs_pg
def test_a_seat_marks_itself_ready_and_it_moves_the_version(pg):
    v0 = _version(pg)
    rooms.set_ready(pg, CODE, GUEST, True)
    assert rooms.is_ready(_load(pg), GUEST)
    assert _version(pg) == v0 + 1
    rooms.set_ready(pg, CODE, GUEST, False)
    assert not rooms.is_ready(_load(pg), GUEST)


@needs_pg
def test_a_watcher_a_computer_or_a_started_room_cannot_be_ready(pg):
    for who in (WATCHER, "cpu1", "stranger"):
        with pytest.raises(rooms.RoomError, match="not seated"):
            rooms.set_ready(pg, CODE, who, True)
    pg.execute("update rooms set status = 'auctioning' where code = %s", (CODE,))
    with pytest.raises(rooms.RoomError, match="already started"):
        rooms.set_ready(pg, CODE, GUEST, True)


@needs_pg
def test_the_host_hands_the_room_to_another_seat_and_nobody_else_can(pg):
    with pytest.raises(rooms.RoomError, match="only the host"):
        rooms.hand_host(pg, CODE, GUEST, GUEST)
    for target in (HOST, "cpu1", WATCHER, "stranger"):
        with pytest.raises(rooms.RoomError, match="another player"):
            rooms.hand_host(pg, CODE, HOST, target)
    rooms.hand_host(pg, CODE, HOST, GUEST)
    assert _load(pg).host_id == GUEST


def _overdue(pg, *, host_seen_s_ago: int | None):
    pg.execute("update rooms set scheduled_at = now() - interval '20 minutes' "
               "where code = %s", (CODE,))
    if host_seen_s_ago is not None:
        pg.execute("insert into room_presence (room_code, member, seen_at) "
                   "values (%s, %s, now() - make_interval(secs => %s))",
                   (CODE, HOST, host_seen_s_ago))


@needs_pg
def test_a_seat_takes_over_from_a_host_who_has_not_turned_up(pg):
    _overdue(pg, host_seen_s_ago=None)
    rooms.claim_host(pg, CODE, GUEST)
    assert _load(pg).host_id == GUEST


@needs_pg
def test_nobody_takes_over_from_a_host_who_is_here(pg):
    _overdue(pg, host_seen_s_ago=30)
    with pytest.raises(rooms.RoomError, match="well past"):
        rooms.claim_host(pg, CODE, GUEST)
    assert _load(pg).host_id == HOST


@needs_pg
def test_a_watcher_or_the_host_cannot_claim(pg):
    _overdue(pg, host_seen_s_ago=None)
    with pytest.raises(rooms.RoomError, match="not seated"):
        rooms.claim_host(pg, CODE, WATCHER)
    with pytest.raises(rooms.RoomError, match="already the host"):
        rooms.claim_host(pg, CODE, HOST)


def _exists(pg, code):
    return pg.execute("select 1 from rooms where code = %s", (code,)).fetchone() is not None


@needs_pg
def test_an_idle_open_lobby_is_swept_unless_its_time_is_still_ahead(pg):
    rooms._save_room(pg, _room(OTHER))
    for code in (CODE, OTHER):
        pg.execute("update rooms set updated_at = now() - interval '1 hour' where code = %s",
                   (code,))
    pg.execute("update rooms set scheduled_at = now() + interval '3 days' where code = %s",
               (CODE,))
    rooms._sweep_stale_rooms(pg)
    assert _exists(pg, CODE), "a room scheduled for later is not abandoned"
    assert not _exists(pg, OTHER), "an unscheduled idle open lobby still goes"


@needs_pg
def test_an_idle_scheduled_room_goes_two_hours_after_its_time(pg):
    pg.execute("update rooms set updated_at = now() - interval '4 hours', "
               "scheduled_at = now() - interval '1 hour' where code = %s", (CODE,))
    rooms._sweep_stale_rooms(pg)
    assert _exists(pg, CODE)
    pg.execute("update rooms set scheduled_at = now() - interval '3 hours' where code = %s",
               (CODE,))
    rooms._sweep_stale_rooms(pg)
    assert not _exists(pg, CODE)


@needs_pg
def test_a_scheduled_room_lives_a_day_past_its_time_not_past_its_making(pg):
    pg.execute("update rooms set created_at = now() - interval '30 hours', "
               "scheduled_at = now() + interval '2 days' where code = %s", (CODE,))
    rooms._sweep_stale_rooms(pg)
    assert _exists(pg, CODE)
    pg.execute("update rooms set scheduled_at = now() - interval '25 hours' where code = %s",
               (CODE,))
    rooms._sweep_stale_rooms(pg)
    assert not _exists(pg, CODE)


@needs_pg
def test_the_open_list_keeps_a_quiet_scheduled_room_and_carries_its_time(pg):
    pg.execute("update rooms set updated_at = now() - interval '1 hour' where code = %s",
               (CODE,))
    assert CODE not in {o.code for o in rooms.list_open_rooms(pg)}
    when = round(time.time()) + 7200
    pg.execute("update rooms set scheduled_at = to_timestamp(%s) where code = %s",
               (when, CODE))
    listed = {o.code: o for o in rooms.list_open_rooms(pg)}
    assert listed[CODE].scheduled_at == pytest.approx(when)


@needs_pg
def test_play_again_clears_the_schedule_and_everyones_ready(pg):
    rooms.set_schedule(pg, CODE, HOST, time.time() + 3600)
    rooms.set_ready(pg, CODE, GUEST, True)
    pg.execute("update rooms set status = 'complete' where code = %s", (CODE,))
    rooms.play_again(pg, CODE, HOST)
    room = _load(pg)
    assert room.scheduled_at is None
    assert not rooms.is_ready(room, GUEST)


@needs_pg
def test_presence_goes_with_its_room(pg):
    rooms.note_presence(pg, _load(pg), GUEST)
    pg.execute("delete from rooms where code = %s", (CODE,))
    assert pg.execute("select count(*) from room_presence where room_code = %s",
                      (CODE,)).fetchone()[0] == 0


# --- the routes -------------------------------------------------------------------------

@needs_pg
def test_the_routes(pg, monkeypatch):
    from fastapi.testclient import TestClient
    from web import app as app_mod

    @contextmanager
    def scratch():
        yield pg
    monkeypatch.setattr(app_mod, "_db", scratch)
    with TestClient(app_mod.app) as client:
        when = round(time.time()) + 3600
        r = client.post(f"/api/rooms/{CODE}/schedule", json={"player_id": HOST, "at": when})
        assert r.status_code == 200 and r.json()["scheduled_at"] == pytest.approx(when)
        assert client.post(f"/api/rooms/{CODE}/schedule",
                           json={"player_id": GUEST, "at": when}).status_code == 400
        assert client.post(f"/api/rooms/{CODE}/ready",
                           json={"player_id": GUEST, "on": True}).status_code == 200
        r = client.get(f"/api/rooms/{CODE}", params={"player_id": WATCHER})
        seats = {p["name"]: p for p in r.json()["players"]}
        assert seats["Ben"]["ready"] is True and seats["Ben"]["online"] is True
        assert WATCHER not in r.text, "a watcher's presence is never sent by id"
        assert r.json()["you_can_claim"] is False
        assert client.post(f"/api/rooms/{CODE}/host/claim",
                           json={"player_id": GUEST}).status_code == 400
        r = client.post(f"/api/rooms/{CODE}/host/hand",
                        json={"player_id": HOST, "target": GUEST})
        # [A364] the host's own response names the new host by handle, not by id
        assert r.status_code == 200 and r.json()["host_id"] == rooms.seat_handle(_load(pg), GUEST)


# --- the page ---------------------------------------------------------------------------

STATIC = os.path.join(os.path.dirname(__file__), "..", "web", "static")


def _read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def test_india_is_recognised_by_its_offset_not_its_zone_name():
    """Browsers name India Asia/Kolkata or Asia/Calcutta (the preview pane says Calcutta),
    so a name check showed Indian viewers the time twice."""
    js = _read("room.js")
    body = js[js.index("function roomTimeZoneIsIndia"):]
    body = body[:body.index("\n}\n")]
    assert "-330" in body and "timeZone" not in body


def test_a_page_reads_presence_even_from_a_payload_it_will_not_apply():
    """Presence changes without moving `version`, so the dots must be read before the
    staleness check throws the payload away."""
    js = _read("room.js")
    apply = js[js.index("function applyRoom"):]
    apply = apply[:apply.index("\n}\n")]
    assert re.search(r"ROOM_VERSION_SEEN\)\s*\{\s*roomPresence\(room\)", apply)
