"""Chat inside a room [A360].

Every draft and auction room has one: seats talk trades and banter, people watching a Pro
auction room (A345) can join in unless the host turns that off, and the host can remove a
message or mute a sender. Messages live in `room_messages` (migration 068) and go when the
room does.

Who sent a message is a seat's or watcher's id, which is the only proof of who somebody is
in a room (A233), so it never leaves this module: a page gets the name and team colours
the sender had when posting, whether the host sent it, and whether it is the caller's own.

The poll does not fetch messages. It reads the newest message's id with the room
(`Room.chat_seq`, a subquery in the same statement) and a page fetches here only when that
id moves, so a quiet chat costs nothing. That is also why every moderation step writes a
system line: a removal or a mute has to move the id, or no page would ever look again.
"""

from __future__ import annotations

import unicodedata

from web import rooms
from web.db import outside_transaction

BODY_MAX = 280            # a message's length, in characters (code points)
FETCH_LIMIT = 100         # the most messages one fetch returns: the newest, in order
MIN_GAP_S = 1             # a sender may post once a second ...
BURST = 8                 # ... and at most this many times ...
BURST_WINDOW_S = 20       # ... in this many seconds
ROOM_MAX = 3000           # a room's whole chat: past this nobody can post

# The one format character a message may carry: the joiner that builds emoji like 👨‍👩‍👧.
# Every other control or format character is refused, the right-to-left override among
# them, which can make a message read differently from what it says.
_ZWJ = "‍"


def clean_body(raw) -> str:
    """A message as typed, with runs of whitespace (newlines included) made one space."""
    body = " ".join(str(raw or "").split())
    if not body:
        raise rooms.RoomError("type a message")
    if len(body) > BODY_MAX:
        raise rooms.RoomError(f"a message can be at most {BODY_MAX} characters")
    if any(unicodedata.category(ch).startswith("C") and ch != _ZWJ for ch in body):
        raise rooms.RoomError("a message cannot contain control characters")
    return body


def sender_of(room: rooms.Room, player_id: str | None) -> dict:
    """Who `player_id` is in this room, as a message shows them: a seat (with its franchise
    or kit), the host, or somebody watching. Raises for anybody else -- a computer seat, a
    removed seat, an unknown id."""
    if player_id and player_id in room.players and not room.players[player_id].is_cpu:
        p = room.players[player_id]
        kit = rooms.seat_kits(room).get(player_id)
        return dict(name=p.name, team=p.franchise, kit_colour=kit.colour if kit else None,
                    is_host=player_id == room.host_id, is_watcher=False)
    if player_id and player_id in room.spectators:
        return dict(name=room.spectators[player_id], team=None, kit_colour=None,
                    is_host=player_id == room.host_id,
                    is_watcher=player_id != room.host_id)
    raise rooms.RoomError("you are not in this room")


def _system(conn, code: str, body: str) -> int:
    row = conn.execute(
        "insert into room_messages (room_code, sender, name, kind, body) "
        "values (%s, null, 'Room', 'system', %s) returning id", (code, body)).fetchone()
    return row[0]


def post(conn, room: rooms.Room, player_id: str | None, raw) -> int:
    """Post a message and return its id. One statement checks the mute, the watcher
    setting, the rate limits and the room's cap together; only a refused post pays a
    second query, to say which of them refused it."""
    who = sender_of(room, player_id)
    body = clean_body(raw)
    row = conn.execute(
        """
        insert into room_messages (room_code, sender, name, body, team, kit_colour,
                                   is_host, is_watcher)
        select %(code)s, %(pid)s, %(name)s, %(body)s, %(team)s, %(kit)s, %(host)s, %(watcher)s
         where not exists (select 1 from room_chat_mutes
                            where room_code = %(code)s and sender = %(pid)s)
           and (not %(watcher)s
                or (select chat_watchers from rooms where code = %(code)s))
           and not exists (select 1 from room_messages
                            where room_code = %(code)s and sender = %(pid)s
                              and created_at > now() - make_interval(secs => %(gap)s))
           and (select count(*) from room_messages
                 where room_code = %(code)s and sender = %(pid)s
                   and created_at > now() - make_interval(secs => %(window)s)) < %(burst)s
           and (select count(*) from room_messages where room_code = %(code)s) < %(max)s
        returning id
        """,
        dict(code=room.code, pid=player_id, name=who["name"], body=body, team=who["team"],
             kit=who["kit_colour"], host=who["is_host"], watcher=who["is_watcher"],
             gap=MIN_GAP_S, window=BURST_WINDOW_S, burst=BURST, max=ROOM_MAX)).fetchone()
    if row:
        return row[0]
    muted, watchers_ok, total = conn.execute(
        """select exists (select 1 from room_chat_mutes where room_code = %(code)s
                            and sender = %(pid)s),
                  (select chat_watchers from rooms where code = %(code)s),
                  (select count(*) from room_messages where room_code = %(code)s)""",
        dict(code=room.code, pid=player_id)).fetchone()
    if muted:
        raise rooms.RoomError("the host has muted you in this chat")
    if who["is_watcher"] and not watchers_ok:
        raise rooms.RoomError("the host has turned the chat off for people watching")
    if total >= ROOM_MAX:
        raise rooms.RoomError("this room's chat is full")
    raise rooms.RoomError("slow down -- you are sending messages too fast")


def fetch(conn, room: rooms.Room, caller_id: str | None, after: int = 0) -> dict:
    """Messages newer than `after` (the newest FETCH_LIMIT of them), every removed message
    whatever its id (so a page that already drew one learns it has gone), and what the
    caller may do. One statement, read without a transaction."""
    with outside_transaction(conn):
        msgs, mutes, watchers_ok = conn.execute(
            """
            select
              (select coalesce(json_agg(m order by m.id), '[]'::json) from (
                 select id, sender, name, kind, body, team, kit_colour, is_host,
                        is_watcher, hidden, extract(epoch from created_at) as at
                   from room_messages
                  where room_code = %(code)s and (id > %(after)s or hidden)
                  order by id desc limit %(limit)s) m),
              (select coalesce(json_agg(json_build_object('id', u.id, 'sender', u.sender,
                                                          'name', u.name) order by u.id),
                               '[]'::json)
                 from room_chat_mutes u where u.room_code = %(code)s),
              (select chat_watchers from rooms where code = %(code)s)
            """,
            dict(code=room.code, after=max(0, int(after)), limit=FETCH_LIMIT)).fetchone()
    is_host = caller_id is not None and caller_id == room.host_id
    out = []
    for m in msgs:
        mine = caller_id is not None and m["sender"] == caller_id
        out.append(dict(
            id=m["id"], name=m["name"], kind=m["kind"],
            body=None if m["hidden"] else m["body"], hidden=m["hidden"],
            team=m["team"], kit_colour=m["kit_colour"], host=m["is_host"],
            watcher=m["is_watcher"], mine=mine, at=float(m["at"]),
            # Only the host may act on a message, and never on their own or a system line.
            can_mute=is_host and m["kind"] == "text" and not mine,
        ))
    muted_ids = {u["sender"] for u in mutes}
    try:
        who = sender_of(room, caller_id)
    except rooms.RoomError:
        who = None
    if who is None:
        may_post, why = False, "Join the room to chat."
    elif caller_id in muted_ids:
        may_post, why = False, "The host has muted you in this chat."
    elif who["is_watcher"] and not watchers_ok:
        may_post, why = False, "The host has turned the chat off for people watching."
    else:
        may_post, why = True, None
    return dict(
        messages=out, may_post=may_post, why_not=why, is_host=is_host,
        watchers_can_post=bool(watchers_ok),
        # The host's list of who is muted, by name, with a handle to unmute by. Never ids.
        muted=[dict(id=u["id"], name=u["name"]) for u in mutes] if is_host else [],
        seq=room.chat_seq,
    )


def _require_host(room: rooms.Room, player_id: str | None) -> None:
    if player_id is None or player_id != room.host_id:
        raise rooms.RoomError("only the host can do that")


def remove(conn, room: rooms.Room, player_id: str | None, message_id: int) -> None:
    """The host removes a message. The row stays, hidden, and a system line moves the
    chat on so every page fetches and sees it gone."""
    _require_host(room, player_id)
    row = conn.execute(
        "update room_messages set hidden = true where room_code = %s and id = %s "
        "and kind = 'text' and not hidden returning id", (room.code, int(message_id))).fetchone()
    if row is None:
        raise rooms.RoomError("no such message")
    _system(conn, room.code, "The host removed a message.")


def mute(conn, room: rooms.Room, player_id: str | None, message_id: int) -> None:
    """The host mutes whoever sent a message. Muting by message, not by id, because a page
    never holds anybody's id."""
    _require_host(room, player_id)
    row = conn.execute(
        "select sender, name from room_messages where room_code = %s and id = %s "
        "and kind = 'text'", (room.code, int(message_id))).fetchone()
    if row is None:
        raise rooms.RoomError("no such message")
    sender, name = row
    if sender == room.host_id:
        raise rooms.RoomError("the host cannot mute themselves")
    added = conn.execute(
        "insert into room_chat_mutes (room_code, sender, name) values (%s, %s, %s) "
        "on conflict (room_code, sender) do nothing returning id",
        (room.code, sender, name)).fetchone()
    if added:
        _system(conn, room.code, f"{name} was muted by the host.")


def unmute(conn, room: rooms.Room, player_id: str | None, mute_id: int) -> None:
    _require_host(room, player_id)
    row = conn.execute(
        "delete from room_chat_mutes where room_code = %s and id = %s returning name",
        (room.code, int(mute_id))).fetchone()
    if row is None:
        raise rooms.RoomError("that person is not muted")
    _system(conn, room.code, f"{row[0]} can chat again.")


def set_watchers(conn, room: rooms.Room, player_id: str | None, on: bool) -> None:
    """The host turns posting on or off for people watching."""
    _require_host(room, player_id)
    row = conn.execute(
        "update rooms set chat_watchers = %s where code = %s and chat_watchers <> %s "
        "returning code", (bool(on), room.code, bool(on))).fetchone()
    if row:
        _system(conn, room.code, "People watching can chat again." if on
                else "The host turned the chat off for people watching.")
