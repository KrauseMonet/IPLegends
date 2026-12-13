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
EMOJI = ("🔥", "😂", "👏", "😮", "🏏")   # [A365] the reactions, as migration 071 allows
REACT_BURST = 20          # [A365] reactions (and taking them back) a member may make ...
REACT_WINDOW_S = 20       # ... in this many seconds
EVENT_NAME = "Auction"    # [A365] who an event line is from, so a page can hide them all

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


def _system(conn, code: str, body: str, name: str = "Room") -> int:
    row = conn.execute(
        "insert into room_messages (room_code, sender, name, kind, body) "
        "values (%s, null, %s, 'system', %s) returning id", (code, name, body[:BODY_MAX])).fetchone()
    return row[0]


def _private_to(conn, room: rooms.Room, player_id: str, who: dict, to: str) -> str:
    """[A366] Whom a private message goes to: another seated person, named by handle
    (A364), who has not turned private messages off -- and the sender must have them on
    too, or the conversation could only ever go one way."""
    if who["is_watcher"]:
        raise rooms.RoomError("private messages are between the people playing")
    target = rooms.resolve_member(room, to)
    p = room.players.get(target) if target else None
    if p is None or p.is_cpu or target == player_id:
        raise rooms.RoomError("choose another person playing in this room")
    off = {m for (m,) in conn.execute(
        "select member from room_dm_off where room_code = %s and member in (%s, %s)",
        (room.code, player_id, target)).fetchall()}
    if player_id in off:
        raise rooms.RoomError("turn your private messages on to send one")
    if target in off:
        raise rooms.RoomError(f"{p.name} is not taking private messages")
    return target


def post(conn, room: rooms.Room, player_id: str | None, raw, to: str | None = None,
         card: dict | None = None) -> int:
    """Post a message and return its id. One statement checks the mute, the watcher
    setting, the rate limits and the room's cap together; only a refused post pays a
    second query, to say which of them refused it. [A366] `to` (a handle) makes it a
    private message; `card` is a trade card's facts."""
    from psycopg.types.json import Json
    who = sender_of(room, player_id)
    body = clean_body(raw)
    recipient = _private_to(conn, room, player_id, who, to) if to else None
    row = conn.execute(
        """
        insert into room_messages (room_code, sender, name, body, team, kit_colour,
                                   is_host, is_watcher, recipient, card)
        select %(code)s, %(pid)s, %(name)s, %(body)s, %(team)s, %(kit)s, %(host)s, %(watcher)s,
               %(to)s, %(card)s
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
             to=recipient, card=Json(card) if card is not None else None,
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
    caller may do. One statement, read without a transaction.

    [A365] Also the reactions of every message whose reactions changed since `after` (all
    of them on a first fetch). [A366] A private message is fetched only by its sender and
    its recipient -- nobody else, the host included."""
    me = caller_id or ""
    with outside_transaction(conn):
        msgs, mutes, watchers_ok, reacts, dm_off = conn.execute(
            """
            select
              (select coalesce(json_agg(m order by m.id), '[]'::json) from (
                 select id, sender, recipient, name, kind, body, team, kit_colour, is_host,
                        is_watcher, hidden, card, extract(epoch from created_at) as at
                   from room_messages
                  where room_code = %(code)s and (id > %(after)s or hidden)
                    and (recipient is null or sender = %(me)s or recipient = %(me)s)
                  order by id desc limit %(limit)s) m),
              (select coalesce(json_agg(json_build_object('id', u.id, 'sender', u.sender,
                                                          'name', u.name) order by u.id),
                               '[]'::json)
                 from room_chat_mutes u where u.room_code = %(code)s),
              (select chat_watchers from rooms where code = %(code)s),
              (select coalesce(json_agg(json_build_object('message', g.message_id,
                         'emoji', g.emoji, 'n', g.n, 'mine', g.mine)), '[]'::json) from (
                 select x.message_id, x.emoji, count(*) filter (where x.active) as n,
                        coalesce(bool_or(x.active and x.member = %(me)s), false) as mine
                   from room_message_reactions x
                  where x.room_code = %(code)s
                    and x.message_id in (select message_id from room_message_reactions
                                          where room_code = %(code)s and id > %(after)s)
                  group by x.message_id, x.emoji) g),
              exists (select 1 from room_dm_off where room_code = %(code)s and member = %(me)s)
            """,
            dict(code=room.code, after=max(0, int(after)), limit=FETCH_LIMIT,
                 me=me)).fetchone()
    is_host = caller_id is not None and caller_id == room.host_id
    names = {pid: p.name for pid, p in room.players.items()}
    out = []
    for m in msgs:
        mine = caller_id is not None and m["sender"] == caller_id
        private = m["recipient"] is not None
        out.append(dict(
            id=m["id"], name=m["name"], kind=m["kind"],
            body=None if m["hidden"] else m["body"], hidden=m["hidden"],
            team=m["team"], kit_colour=m["kit_colour"], host=m["is_host"],
            watcher=m["is_watcher"], mine=mine, at=float(m["at"]),
            # Only the host may act on a message, and never on their own or a system line.
            # (The host is never sent a private message, so never offered to moderate one;
            # remove and mute refuse one by id too.)
            can_mute=is_host and m["kind"] == "text" and not mine,
            private=private,
            # the other side of a private message, by name: never anybody's id
            with_name=(names.get(m["recipient"], "someone") if mine
                       else m["name"]) if private else None,
            card=None if m["hidden"] else m["card"],
            event=m["kind"] == "system" and m["name"] == EVENT_NAME,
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
    seated = who is not None and not who["is_watcher"] and caller_id in room.players
    return dict(
        messages=out, may_post=may_post, why_not=why, is_host=is_host,
        watchers_can_post=bool(watchers_ok),
        # The host's list of who is muted, by name, with a handle to unmute by. Never ids.
        muted=[dict(id=u["id"], name=u["name"]) for u in mutes] if is_host else [],
        seq=room.chat_seq,
        reactions=reacts,                                           # [A365]
        # [A366] whom the caller may message privately: other people playing, by handle
        dm_off=bool(dm_off),
        dm_to=[dict(to=rooms.seat_handle(room, pid), name=p.name)
               for pid, p in room.players.items()
               if seated and not p.is_cpu and pid != caller_id],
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
        "and kind = 'text' and recipient is null and not hidden returning id",
        (room.code, int(message_id))).fetchone()
    if row is None:
        raise rooms.RoomError("no such message")
    _system(conn, room.code, "The host removed a message.")


def mute(conn, room: rooms.Room, player_id: str | None, message_id: int) -> None:
    """The host mutes whoever sent a message. Muting by message, not by id, because a page
    never holds anybody's id."""
    _require_host(room, player_id)
    row = conn.execute(
        "select sender, name from room_messages where room_code = %s and id = %s "
        "and kind = 'text' and recipient is null", (room.code, int(message_id))).fetchone()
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


# --- reactions [A365] -------------------------------------------------------------------

def react(conn, room: rooms.Room, player_id: str | None, message_id: int, emoji: str) -> bool:
    """Add a reaction, or take it back if it is already there; returns whether it is now on.
    Only on a message the whole room can see. Taking one back re-stamps its row with a new
    id (from the messages' own sequence) so every page learns of it."""
    who = sender_of(room, player_id)
    if emoji not in EMOJI:
        raise rooms.RoomError("choose one of the reactions on offer")
    row = conn.execute(
        """
        insert into room_message_reactions (room_code, message_id, member, emoji)
        select %(code)s, m.id, %(pid)s, %(emoji)s
          from room_messages m
         where m.id = %(msg)s and m.room_code = %(code)s and m.kind = 'text'
           and m.recipient is null and not m.hidden
           and not exists (select 1 from room_chat_mutes
                            where room_code = %(code)s and sender = %(pid)s)
           and (not %(watcher)s or (select chat_watchers from rooms where code = %(code)s))
           and (select count(*) from room_message_reactions
                 where room_code = %(code)s and member = %(pid)s
                   and created_at > now() - make_interval(secs => %(window)s)) < %(burst)s
        on conflict (message_id, member, emoji) do update
           set active = not room_message_reactions.active,
               id = nextval('room_messages_id_seq'), created_at = now()
         -- a toggle reuses its row, so the count above cannot see it: one change a
         -- second per reaction instead
         where room_message_reactions.created_at < now() - interval '1 second'
        returning active
        """,
        dict(code=room.code, pid=player_id, emoji=emoji, msg=int(message_id),
             watcher=who["is_watcher"], window=REACT_WINDOW_S, burst=REACT_BURST)).fetchone()
    if row is None:
        raise rooms.RoomError("you can't react to that just now")
    return bool(row[0])


# --- private messages [A366] --------------------------------------------------------------

def set_dm(conn, room: rooms.Room, player_id: str | None, on: bool) -> None:
    """A seated person turns private messages to them on or off in this room."""
    if player_id not in room.players or room.players[player_id].is_cpu:
        raise rooms.RoomError("private messages are between the people playing")
    if on:
        conn.execute("delete from room_dm_off where room_code = %s and member = %s",
                     (room.code, player_id))
    else:
        conn.execute("insert into room_dm_off (room_code, member) values (%s, %s) "
                     "on conflict do nothing", (room.code, player_id))


# --- trade cards [A366] -------------------------------------------------------------------

def post_trade_card(conn, room: rooms.Room, deck, player_id: str | None, n: int) -> int:
    """Post one of your own open trade offers into the chat, for the room to see. The
    facts come from the room's own replay, never from the page."""
    from game.auction import crore
    from web import room_auction as ra
    if not ra.is_auction(room):
        raise rooms.RoomError("trade cards are for auction rooms")
    try:
        r = ra.replay(room, deck)
    except ra.AuctionRoomError as exc:
        raise rooms.RoomError(str(exc)) from exc
    h = r.team_of.get(player_id)
    if h is None or not isinstance(n, int) or not 0 <= n < len(r.offers):
        raise rooms.RoomError("no such offer")
    o = r.offers[n]
    if o.a != h:
        raise rooms.RoomError("only the side that made an offer can post it")
    if o.state != "open":
        raise rooms.RoomError("that offer is no longer on the table")
    teams = r.auction.teams
    a, b = teams[o.a].short, teams[o.b].short
    give = dict(name=o.give.name, season=o.give.season_year)
    if o.get is not None:
        get = dict(name=o.get.name, season=o.get.season_year)
        words = f"Offer: {a} send {o.give.name} to {b} for {o.get.name}"
        cash = None
    else:
        pay = r.preset.salary.get(o.give.person_id, 0) if r.preset is not None else 0
        get, cash = None, pay
        words = f"Offer: {a} send {o.give.name} to {b} for {crore(pay)}"
    return post(conn, room, player_id, words,
                card=dict(type="trade", a=a, b=b, give=give, get=get, cash=cash))


# --- event lines [A365] -------------------------------------------------------------------

def _trade_words(r, t) -> str:
    from game.auction import crore
    teams = r.auction.teams
    a, b = teams[t.a].short, teams[t.b].short
    if t.b_gave is not None:
        return f"🔁 Trade: {a} send {t.a_gave.name} to {b} for {t.b_gave.name}."
    return f"🔁 Trade: {a} sell {t.a_gave.name} to {b} for {crore(t.a_paid)}."


PRE_PHASES = ("retain", "pretrade", "preretain", "gate")


def _note_accel(conn, room: rooms.Room, before, after) -> None:
    """[A370] The accelerated auction by nomination, step by step."""
    lists_before = getattr(before.auction, "accel_lists", None) or []
    lists_after = getattr(after.auction, "accel_lists", None) or []
    for n, lots in enumerate(lists_after[len(lists_before):], start=len(lists_before) + 1):
        words = (f"{len(lots)} player{'s' if len(lots) != 1 else ''} named" if lots
                 else "nobody named anyone")
        _system(conn, room.code, f"⚡ Accelerated round {n}: {words}.", EVENT_NAME)
    if after.phase == "accel_gate" and before.phase != "accel_gate":
        _system(conn, room.code,
                "The sets are done: the host decides on the accelerated auction."
                if after.accel_window == 0 else
                f"Accelerated round {after.accel_window} is done: the host can ask for more "
                f"names or finish the auction.", EVENT_NAME)
    if after.phase == "nominate" and (before.phase != "nominate"
                                      or before.accel_window != after.accel_window):
        from web.room_auction import NOMINATE_MAX
        mins = after.nom_seconds // 60
        _system(conn, room.code, f"📋 Name up to {NOMINATE_MAX} players for the accelerated auction: "
                                 f"{mins} minute{'s' if mins != 1 else ''}.", EVENT_NAME)


def _finished_teams(r) -> set[int]:
    return {h for h, f in (getattr(r, "flags", None) or {}).items() if "finished" in f}


def _note_finished(conn, room: rooms.Room, before, after) -> None:
    """[A377] A person finishing their own auction, or coming back to it."""
    if before.phase in PRE_PHASES:
        return
    was, now = _finished_teams(before), _finished_teams(after)
    names = {after.team_of[pid]: p.name for pid, p in room.players.items()
             if pid in after.team_of}
    teams = after.auction.teams
    for h in sorted(now - was):
        _system(conn, room.code, f"{names.get(h, teams[h].short)} ({teams[h].short}) has finished "
                                 f"their auction.", EVENT_NAME)
    for h in sorted(was - now):
        if h in names:
            _system(conn, room.code, f"{names[h]} ({teams[h].short}) is back in the bidding.",
                    EVENT_NAME)


def note_auction(conn, room: rooms.Room, before, after) -> None:
    """Write what happened between two replays of a room's auction into its chat: every
    sale, every trade, the bidding starting and the auction ending. Written by the server
    as it happens, so every page and every reload sees the same lines."""
    from game.auction import crore
    if before is None or after is None:
        return
    if before.phase in PRE_PHASES and after.phase not in PRE_PHASES:
        _system(conn, room.code, "The bidding has started.", EVENT_NAME)
    teams = after.auction.teams
    old_sales = len(before.auction.sales) if before.phase not in PRE_PHASES else 0
    for sale in after.auction.sales[old_sales:]:
        if sale.winner is None:
            continue
        how = " with a Right to Match card" if getattr(sale.rtm, "matched", False) else \
            " in the fill round" if sale.round == "fill" else ""
        _system(conn, room.code, f"🔨 {sale.lot.card.name} to {teams[sale.winner].short} for "
                                 f"{crore(sale.price)}{how}.", EVENT_NAME)
    trades_before = list(before.trades or getattr(before.auction, "pre_trades", None) or [])
    trades_after = list(after.trades or getattr(after.auction, "pre_trades", None) or [])
    for t in trades_after[len(trades_before):]:
        _system(conn, room.code, _trade_words(after, t), EVENT_NAME)
    _note_accel(conn, room, before, after)
    _note_finished(conn, room, before, after)                           # [A377]
    if before.phase not in ("twelve", "complete") and after.phase == "twelve":
        _system(conn, room.code, "The auction is over: everyone picks a twelve.", EVENT_NAME)
