"""Live multiplayer rooms: friends draft together, live, turn by turn, from one shared
competitive pool.

[Shared-pool, v3.] Rooms began in-memory (v1), then moved to Neon while keeping a
round-based design where every seat was dealt its own private, unrelated sequence of
franchise-seasons -- nobody could ever compete for the same card, and there was no turn
order at all, just a shared per-round deadline. This version replaces that: going first
now genuinely means first dibs. Once any seat drafts a real person, no other seat in the
room can ever draft that same person, and picks proceed strictly one seat at a time in
snake order (1234 4321 1234...).

A shared pool means a seat's own progress now depends on every OTHER seat's moves too --
so there is no more "one seat, one independent (seed, moves) pair" to store. Instead the
whole room is ONE shared, ordered move log (`rooms.moves`, migration 020): every entry is
`{"seat": player_id, "index": int, "slot": int}`, position in the array is the move
number, and the entire room -- every seat's order/impact, the one shared taken-person-id
set, the one shared rng stream -- is rebuilt from scratch by replaying that log from move
0 (`replay_room`), the same "resolve on read" pattern `web.session.replay` already used
for a single seat (SPEC 11.3/A62), generalised here to N seats sharing one pool.

A room still does not reimplement the draft's legality rules. `replay_room` calls
`etl.feasibility.eligible`/`could_still_complete`/`choose_slot` directly, unmodified --
none of that logic needed to change for a shared pool, since `eligible` already takes an
arbitrary `taken` set as a plain parameter with no assumption about whose picks are in it.
A room only orchestrates WHOSE turn it is, what a shared deal looks like, and what
happens when a turn's clock runs out.

Every human seat's turn has its own deadline (`rooms.turn_started_at`, reset each time a
new turn becomes pending), resolved LAZILY: whichever request next touches the room first
resolves any CPU turn at the front of the queue (instantly -- there is no round-by-round
experience to give a CPU, and nobody is watching it deliberate) and any human turn whose
clock has actually expired (auto-picking a RANDOM eligible candidate via
`etl.feasibility.pick_afk`, reused directly rather than reimplemented) before doing
anything else. Nothing runs in the background (A62).

A CPU seat can no longer be pre-drafted whole at room start -- its pick at each of its
own turns now depends on what humans have already taken by that point in the shared
sequence, so it is computed once, exactly when its turn arrives, and appended to
`rooms.moves` as a real recorded move, just like a human's. This is a deliberate,
explicit departure from A19's "never store what's derivable": under the old independent-
per-seat model a CPU's twelve was a pure function of (deck, seed) and never needed
storing; under a shared pool it depends on the live taken-set at the moment its turn
arrives -- itself a function of every human decision before it -- so it is no longer
derivable from (deck, seed) alone.

Rerolls and repositions are still deliberately NOT part of a room draft -- unchanged from
the prior design, and what keeps `replay_room`'s dealing loop simple (no exception-driven
pool-narrowing to replicate): every recorded move is a plain index into whatever was
dealt for that turn, nothing more.

Raised again on 2026-08-16 ("you aren't able to change the batting order in play with
friends") and confirmed to stay out, so it is a standing choice rather than an oversight
nobody got to. What it would cost, for whoever weighs it next: a room move would stop
being a plain index and gain a KIND, and `turn_seat_index` derives whose turn it is from
the raw `len(room.moves)` -- so a non-pick move in that log silently shifts the snake
order for every seat, not just the one repositioning. That is the change to plan for, and
it is why this cannot be a small patch.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import random
import secrets
import string
import time
import unicodedata
from dataclasses import dataclass, field

from psycopg.types.json import Json

from etl.feasibility import (
    ALL_SLOTS, IMPACT_SLOT, REDRAW_CAP, TWELVE_SIZE, XI_SIZE, Card, Deck,
    DraftState, eligible, pick_afk,
)
from game.season import historical_sides
from web.db import outside_transaction
from web import session as sess
from web.kit import Kit, KitError, default_kit, parse_kit

ROOM_FORMATS = {"final": 2, "cup": 4, "league": 10}
TIMER_CHOICES = (15, 30, 45)
# A public, anonymous browse list (this app has no accounts, A62) needs a bound so it
# can't grow without limit -- rooms are few and short-lived (ROOM_TTL_HOURS below), so
# this is generous rather than a real constraint in practice.
OPEN_ROOMS_LIMIT = 30
# A pure display choice, exactly the solo draft's own client-side DRAFT_MODE distinction
# (web/static/index.html) -- 'stat' shows a rating badge and lets a name be clicked for
# his season stats, 'memory' shows neither. Chosen once by the host at creation and
# binding on every seat (migration 023); the join flow gets no choice of its own.
DRAFT_MODES = ("stat", "memory")
GAMES = ("draft", "auction", "mega", "mini")   # 'mega' = retentions and Right to Match
                                               # [A140]; 'mini' = the 2027 mini auction [A301]
_CODE_ALPHABET = string.ascii_uppercase + string.digits
_CODE_LENGTH = 6


class RoomError(ValueError):
    """A room request that cannot be honoured -- refused with a 4xx, never a 500."""


@dataclass
class RoomPlayer:
    """A seat's identity only. Its draft progress is never stored per-seat any more --
    see `SeatProgress`/`replay_room` -- so there is nothing else to carry here."""

    player_id: str
    name: str
    is_cpu: bool
    franchise: str | None = None    # migration 033 -- auction rooms only
    kit: Kit | None = None          # migration 036 -- a draft room seat's chosen kit [A151]


@dataclass
class Room:
    code: str
    format: str
    timer_seconds: int
    seed: int
    host_id: str
    players: dict = field(default_factory=dict)   # player_id -> RoomPlayer, join order
    status: str = "lobby"          # "lobby" | "drafting" | "complete" | "failed"
    moves: list = field(default_factory=list)      # the one shared, ordered turn log
    turn_started_at: float = 0.0
    failure_reason: str | None = None
    # The match-phase shared move log (migration 022) -- see web/room_match.py. Empty
    # for a room that hasn't reached "complete" yet, and generally still empty for a
    # while after: nothing here starts consuming it until the first `/match` poll.
    match_moves: list = field(default_factory=list)
    draft_mode: str = "stat"       # migration 023 -- see DRAFT_MODES above
    # migration 025 -- true lists this room for anyone to join without the code
    # (list_open_rooms below). Set once at creation, never updated afterward, same as
    # format/timer_seconds/draft_mode.
    is_open: bool = False
    # migration 031 -- how long since this room was last active, as READ. Computed by
    # the database rather than carried as a timestamp, so no clock comparison ever crosses
    # between Postgres and Python (migration 019's own header makes the same point about
    # `turn_started_at` going the other way). Never written from here; `_save_room` and
    # `_touch_room` are what move it.
    idle_seconds: float = 0.0
    # migration 030 -- the stored monotonic state counter, as READ. Never incremented
    # here: `_save_room` increments it in the database and writes the new value back onto
    # this field, so the number a request serves is always the one the write produced
    # rather than an in-memory guess at it.
    version: int = 0
    # migration 033 -- 'draft' or 'auction' (web/room_auction.py). Set once at creation.
    game: str = "draft"
    # migration 044 -- an auction room's trade window between its people [A174]. The host
    # may change it in the lobby (`set_trades`); it locks when the auction starts.
    trades: bool = False
    # migration 050 -- career legends [A215]: None is off; otherwise {player_id: legend},
    # the legend each seat chose (a copy of its saved card). Set in the lobby, like trades.
    legends: dict | None = None
    # migration 061 -- [A311] a Pro room (a pass-holding host made it one: two legends a
    # seat, three trades, Run it back for everyone), and [A312] pass perks, on by default.
    pro: bool = False
    perks: bool = True
    # migration 063 -- [A331] a Pro auction room's house rules: None is the standard rules,
    # otherwise only the rules the host changed (web/house_rules.py). Set in the lobby.
    rules: dict | None = None
    # [A180] What `room_players` held when this room was READ, in `_seat_rows` form, so
    # `_save_room` can skip rewriting seats nothing changed -- one round trip on every
    # bid and pick. None for a room never read (just created), which always writes them.
    loaded_seats: tuple | None = field(default=None, compare=False, repr=False)
    # migration 067 -- [A345] the people WATCHING this room, watcher id -> name. Never a
    # seat: a watcher is not in `players`, so the snake order, the franchises, the
    # auction's "every person has passed" rule and the saved results never see one. The
    # host is in here, and not in `players`, while hosting without playing. Written only
    # by its own one-column statements (`watch_room`, `set_host_watch`), never by
    # `_save_room`, so a watcher joining cannot be overwritten by a bid saved a moment
    # later from an older read.
    spectators: dict = field(default_factory=dict)
    # [A360] The newest chat message's id, as READ (0 for none) -- a subquery in the same
    # statement, so the poll learns there is something new to fetch at no extra round
    # trip. Never written: messages live in `room_messages` (web/room_chat.py).
    chat_seq: int = field(default=0, compare=False)
    # migration 069 -- [A361] when the host plans to start (epoch seconds), or None. Shown,
    # never enforced. Written only by `set_schedule`, never by `_save_room`.
    scheduled_at: float | None = None
    # [A361] member id -> {"age": seconds since their last poll, "ready": bool}, as READ
    # from `room_presence`. Never written from here.
    presence: dict = field(default_factory=dict, compare=False)
    # [A362] The voice call's change counter, as READ -- the poll's cue to fetch the call
    # (web/voice.py). Never written from here: only `voice._bump` moves it.
    voice_seq: int = field(default=0, compare=False)

    @property
    def host_watching(self) -> bool:
        """[A345] The host is hosting without a seat."""
        return self.host_id in self.spectators and self.host_id not in self.players

    @property
    def host_name(self) -> str:
        if self.host_id in self.players:
            return self.players[self.host_id].name
        return self.spectators.get(self.host_id) or "Host"

    @property
    def watchers(self) -> dict:
        """[A345] The people watching who are not the host."""
        return {k: v for k, v in self.spectators.items() if k != self.host_id}

    @property
    def seats(self) -> int:
        return ROOM_FORMATS[self.format]

    @property
    def full(self) -> bool:
        return len(self.players) >= self.seats

    @property
    def round(self) -> int:
        """Which snake wave we're in, for display only -- derived from the shared move
        log, never stored (A19: `len(moves) // seat_count` says the same thing a stored
        counter would, and a stored one could drift from the log it's supposed to track).
        Divided by the DRAFTING seat count, not every seat -- a filler (`is_cpu`) seat
        never takes a turn, so counting it here would understate which wave the actual
        drafters are in."""
        n = sum(1 for p in self.players.values() if not p.is_cpu)
        return len(self.moves) // n if n else 0


# A room is a short-lived social thing; nothing here schedules a sweep, it just happens
# to run whenever someone next starts a new one (A62's "resolve on read" stance, extended
# to cleanup).
ROOM_TTL_HOURS = 24

# An OPEN room still sitting in the lobby is deleted once it has been inactive this long.
# Scoped deliberately narrowly, and each half of the scope is doing work:
#   * `is_open`, because these are the rooms a stranger can walk into off the public Join
#     list -- a dead private room harms nobody and its host may be about to share the code.
#   * `lobby`, because an open room that has STARTED is no longer listed anyway
#     (`list_open_rooms` filters on status), so deleting one would destroy a game in
#     progress for no benefit to anybody browsing.
# Everything outside that scope keeps ROOM_TTL_HOURS.
OPEN_ROOM_IDLE_MINUTES = 15

# [A361] Scheduling. A room may be scheduled up to SCHEDULE_MAX_DAYS ahead and no sooner
# than SCHEDULE_MIN_LEAD_S from now. A scheduled room lives until ROOM_TTL_HOURS after its
# time (not after it was made), and an open one is not swept as idle until
# SCHEDULE_GRACE_HOURS after its time -- nobody is in a room booked for Saturday on Tuesday,
# and that is exactly the room the idle rule would otherwise delete.
SCHEDULE_MAX_DAYS = 14
SCHEDULE_MIN_LEAD_S = 60
SCHEDULE_GRACE_HOURS = 2

# [A361] Presence. A member's poll refreshes `room_presence` at most every
# PRESENCE_EVERY_S, and they read as online for ONLINE_WINDOW_S after it -- a little over
# two refreshes, so one slow poll does not blink them offline. Once a scheduled room is
# HOST_GRACE_S past its time and its host has not been seen for HOST_AWAY_S, any seated
# player may take over as host and start it.
PRESENCE_EVERY_S = 20
ONLINE_WINDOW_S = 45
HOST_GRACE_S = 600
HOST_AWAY_S = 300

# How stale `updated_at` may get before a plain poll refreshes it. This is what makes
# "inactive" mean "nobody is here" rather than "nobody has written recently" -- polls do
# not write (A119), so an occupied lobby waiting on one more player generates no writes at
# all and would otherwise be swept out from under the people sitting in it.
#
# A THIRD of the idle window, so a room with anybody present refreshes about three times
# before it could ever be considered idle -- one missed heartbeat cannot delete a live
# room. The cost is bounded and tiny: at most one write per room per five minutes, however
# many seats are polling and however often, against the ~0.5 writes/second/seat that
# updating on every poll would have cost.
PRESENCE_HEARTBEAT_MINUTES = 5

# [A146] How long past a clock's displayed zero the server still accepts the move. A click
# made with a second on the clock reaches the server a round trip later -- ~0.4s from
# India to the function's region on a warm path, more on a cold one -- and used to find
# the turn already auto-picked (or the lot already closed), so the move the player SAW
# themselves make was refused or, worse, never happened. Every page shows the clock
# reaching zero at the real deadline; only the server's own cut-off moves, so nobody sees
# a longer turn, they just stop losing the last second of it.
CLOCK_GRACE_S = 2.0

# [A363] The pre-auction stage. A mega or Pro mini room the host opens under this flow
# starts its move log with PRE_MARK; its retentions (and a mini room's trades) then run with
# no clock, and the first lot waits for a BID_START move, which only the host records. A
# room started before A363 has no mark and keeps its timed flow, so nothing in flight moves.
PRE_MARK = "pre"
BID_START = "bid_start"


# [A364] A seat's or watcher's id is the only proof of who somebody is in a room (A233),
# so a page is sent only its OWN id; everybody else appears as a handle, a keyed hash of
# their id in this room. A handle cannot be turned back into an id (the id is 8 random
# bytes), so knowing one lets you name a seat -- as a kick, a handover or a trade must --
# and never act as it. Derived on the fly, never stored.

def seat_handle(room, member: str) -> str:
    key = (os.environ.get("SESSION_SECRET") or "fineleg-rooms").encode()
    return "h" + hmac.new(key, f"seat:{room.code}:{member}".encode(),
                          hashlib.sha256).hexdigest()[:16]


def resolve_member(room, value: str | None) -> str | None:
    """The member a page named: a handle, or (from an older page) a raw id."""
    if not value:
        return None
    members = list(room.players) + list(room.spectators)
    if value in members:
        return value
    return next((m for m in members if seat_handle(room, m) == value), None)


def pre_flow(room) -> bool:
    return bool(room.moves) and room.moves[0].get("k") == PRE_MARK


def in_pre_auction(room) -> bool:
    """Opened, and the bidding not yet started: no clock runs, people may still join."""
    return (room.status == "auctioning" and pre_flow(room)
            and not any(m.get("k") == BID_START for m in room.moves))


def _sweep_stale_rooms(conn) -> None:
    """Two rules, one statement. Every room ages out after ROOM_TTL_HOURS whatever it was
    doing; an OPEN room still in the lobby goes much sooner once nobody is there, because
    it is the one kind a stranger can find and walk into off the public list.

    `updated_at`, not `created_at`, for the second rule -- the rooms this exists to remove
    are exactly the ones created and then abandoned, so creation time says nothing about
    whether anyone is still around."""
    conn.execute(
        """
        delete from rooms
         where greatest(created_at, coalesce(scheduled_at, created_at))
                 < now() - make_interval(hours => %s)
            or (is_open and status = 'lobby'
                and updated_at < now() - make_interval(mins => %s)
                and (scheduled_at is null
                     or scheduled_at < now() - make_interval(hours => %s)))
        """,
        (ROOM_TTL_HOURS, OPEN_ROOM_IDLE_MINUTES, SCHEDULE_GRACE_HOURS),
    )


def _new_code(conn) -> str:
    while True:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))
        if conn.execute("select 1 from rooms where code = %s", (code,)).fetchone() is None:
            return code


def _load_room(conn, code: str, *, lock: bool = True) -> Room:
    """Locks the room row for the rest of the caller's transaction by default -- every
    mutating function below pairs a locked call with a `_save_room` before the
    connection commits, so two requests that both intend to WRITE serialise through
    this lock rather than racing. `lock=False` is for a caller that only needs to
    look, not write (`room_state`'s own fast path) -- see its docstring for why a
    plain poll doesn't need this lock at all most of the time."""
    # ONE round trip, not two. This used to read `rooms` and then `room_players` as
    # separate statements; on a remote database a round trip is the dominant cost of a
    # request (the queries themselves are a primary-key lookup and a ten-row index scan),
    # and every seat polling every 2s pays this on a connection of its own. The join is
    # `for update of r` rather than a bare `for update`: the lock this function exists to
    # take is on the ROOM row, and Postgres refuses `for update` on the nullable side of
    # an outer join anyway -- which is the right restriction here, since a room with no
    # seats yet must still load rather than erroring.
    # The lock wait is bounded INSIDE this statement [A180], by `set_config(..., true)` in
    # a materialized CTE, rather than by a separate `set local lock_timeout` beforehand --
    # one round trip fewer on every move. It still applies to this statement's own lock:
    # the CTE is joined below the row-locking step, so it runs before any lock is
    # requested (verified under real contention: the wait ends at the timeout). `true` is
    # LOCAL -- scoped to this transaction, which matters under transaction-mode pooling
    # (Neon's pooled endpoint is PgBouncer), where a session-level setting could reach
    # the next client handed the same server connection. Only when locking: a read-only
    # poll waits on no lock.
    bound = ("with _lock_bound as materialized "
             "(select set_config('lock_timeout', '5s', true))" if lock else "")
    sql = f"""
        {bound}
        select r.code, r.format, r.timer_seconds, r.seed, r.host_id, r.status,
               r.turn_started_at, r.failure_reason, r.moves, r.match_moves,
               r.draft_mode, r.is_open, r.version,
               extract(epoch from (now() - r.updated_at)) as idle_seconds,
               p.player_id, p.name, p.is_cpu, r.game, p.franchise,
               p.kit_name, p.kit_monogram, p.kit_colour, r.trades, r.legends, r.pro, r.perks,
               r.rules, r.spectators,
               -- [A365] a reaction (or one taken back) moves this too: both tables draw
               -- their ids from one sequence
               greatest((select coalesce(max(m.id), 0) from room_messages m
                          where m.room_code = r.code),
                        (select coalesce(max(x.id), 0) from room_message_reactions x
                          where x.room_code = r.code)) as chat_seq,
               extract(epoch from r.scheduled_at) as scheduled_at,
               (select coalesce(json_object_agg(x.member, json_build_object(
                         'age', extract(epoch from now() - x.seen_at), 'ready', x.ready)),
                         '{{}}'::json)
                  from room_presence x where x.room_code = r.code) as presence,
               r.voice_seq
          from rooms r
          left join room_players p on p.room_code = r.code
          {"cross join _lock_bound" if lock else ""}
         where r.code = %s
         order by p.seat_order
        {"for update of r" if lock else ""}
        """
    if lock:
        rows = conn.execute(sql, (code,)).fetchall()
    else:
        # A lock-free read needs no transaction, so it is one round trip, not three
        # [A180]. Inside a transaction the caller already opened this changes nothing.
        with outside_transaction(conn):
            rows = conn.execute(sql, (code,)).fetchall()
    if not rows:
        raise RoomError(f"no room {code!r}")
    (code, fmt, timer_seconds, seed, host_id, status,
     turn_started_at, failure_reason, moves, match_moves, draft_mode, is_open,
     version, idle_seconds) = rows[0][:14]
    room = Room(code=code, format=fmt, timer_seconds=timer_seconds, seed=seed,
                host_id=host_id, status=status,
                turn_started_at=turn_started_at or 0.0, failure_reason=failure_reason,
                moves=list(moves or []), match_moves=list(match_moves or []),
                draft_mode=draft_mode, is_open=is_open, version=version,
                idle_seconds=float(idle_seconds or 0.0), game=rows[0][17],
                trades=bool(rows[0][22]),
                legends=dict(rows[0][23]) if rows[0][23] is not None else None,
                pro=bool(rows[0][24]), perks=bool(rows[0][25]),
                rules=dict(rows[0][26]) if rows[0][26] is not None else None,
                spectators=dict(rows[0][27] or {}),
                chat_seq=int(rows[0][28] or 0),
                scheduled_at=float(rows[0][29]) if rows[0][29] is not None else None,
                presence=dict(rows[0][30] or {}),
                voice_seq=int(rows[0][31] or 0))
    for row in rows:
        player_id, name, is_cpu, franchise = row[14], row[15], row[16], row[18]
        kit_name, kit_monogram, kit_colour = row[19], row[20], row[21]
        # NULL on every column of the right-hand side means the outer join matched no
        # seat at all -- a room that exists with nobody in it, which is a real state
        # (`leave_room` can empty a lobby), not a missing row to guess at.
        if player_id is None:
            continue
        # Migration 036 makes the three kit columns null together.
        kit = Kit(kit_name, kit_monogram, kit_colour) if kit_name is not None else None
        room.players[player_id] = RoomPlayer(player_id, name, is_cpu, franchise, kit)
    room.loaded_seats = _seat_rows(room)
    return room


def _seat_rows(room: Room) -> tuple:
    """Every value `_save_room` writes to `room_players`, one tuple per seat in seat
    order. Comparing two of these is how a save knows whether a seat changed, so it must
    carry EVERY written column -- a column left out here would be a change that never
    reaches the database."""
    return tuple(
        (player_id, seat_order, p.name, p.is_cpu, p.franchise,
         p.kit.name if p.kit else None, p.kit.monogram if p.kit else None,
         p.kit.colour if p.kit else None)
        for seat_order, (player_id, p) in enumerate(room.players.items()))


def _save_room(conn, room: Room) -> None:
    # draft_mode and is_open join format/timer_seconds/seed/host_id as "set once at
    # creation, never updated" -- deliberately absent from the ON CONFLICT clause
    # below, same as those already are.
    # `version = rooms.version + 1` reads the CURRENT stored value and increments it in
    # the same statement, so two concurrent writers cannot both produce the same number --
    # this is the database's own counter, not one carried in from the caller's `Room`
    # object, which could be an arbitrarily stale read. RETURNING writes it straight back
    # onto the object so whatever serialises this room afterwards serves the version its
    # own write produced, without a second SELECT to go and fetch it.
    room.version = conn.execute(
        """
        insert into rooms (code, format, timer_seconds, seed, host_id, status,
                            turn_started_at, failure_reason, moves, match_moves,
                            draft_mode, is_open, version, game, trades, legends, pro, perks,
                            rules)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s, %s, %s, %s)
        on conflict (code) do update set
            status = excluded.status, turn_started_at = excluded.turn_started_at,
            -- [A174, A215] the settings the host may change after creation, in the lobby
            trades = excluded.trades, legends = excluded.legends,
            pro = excluded.pro, perks = excluded.perks, rules = excluded.rules,
            failure_reason = excluded.failure_reason, moves = excluded.moves,
            match_moves = excluded.match_moves,
            version = rooms.version + 1,
            -- Every write is activity by definition: a join, a leave, a pick, a toss,
            -- an advance. The poll path adds the missing half (somebody merely PRESENT)
            -- via `_touch_room` below.
            updated_at = now()
        returning version
        """,
        (room.code, room.format, room.timer_seconds, room.seed, room.host_id,
         room.status, room.turn_started_at, room.failure_reason, Json(room.moves),
         Json(room.match_moves), room.draft_mode, room.is_open, room.game, room.trades,
         Json(room.legends) if room.legends is not None else None, room.pro, room.perks,
         Json(room.rules) if room.rules is not None else None),
    ).fetchone()[0]
    # ONE multi-row insert, not one round trip per seat -- this used to loop and issue a
    # separate `conn.execute` per player, but every existing player's row is a guaranteed
    # ON CONFLICT DO NOTHING no-op (a seat's identity never changes after it's created:
    # `RoomPlayer`'s own docstring), so a 10-seat league room was paying up to nine wasted
    # round trips on EVERY single write -- a pick, an auto-resolve, anything that touches
    # `_save_room` -- for zero effect. Measured directly against this project's own Neon
    # connection: ~0.3-0.5s per additional round trip on an already-open connection, which
    # is most of why a pick in a full room felt slow rather than any lock contention (that
    # was the earlier, separate fix -- A92). Values are still individually conflict-
    # checked/skipped exactly as before; only the round-trip count changes.
    # [A180] And none at all when no seat changed since the read -- every bid, pick and
    # clock catch-up, which is nearly every write. Seats only change on a join, a
    # franchise or kit choice, or a start that fills CPU seats.
    seat_rows = _seat_rows(room)
    if room.players and seat_rows != room.loaded_seats:
        values_sql = ", ".join(["(%s, %s, %s, %s, %s, %s, %s, %s, %s)"] * len(room.players))
        params = []
        for seat_order, (player_id, p) in enumerate(room.players.items()):
            k = p.kit
            params.extend([room.code, player_id, seat_order, p.name, p.is_cpu, p.franchise,
                           k.name if k else None, k.monogram if k else None,
                           k.colour if k else None])
        # The franchise (chosen in an auction room's lobby, or assigned at start) and the
        # kit (chosen any time before the matches start) are the seat fields that change
        # after a seat exists, so they alone are updated on conflict; a seat's order, name
        # and CPU flag are still set once.
        conn.execute(
            f"""
            insert into room_players (room_code, player_id, seat_order, name, is_cpu,
                                      franchise, kit_name, kit_monogram, kit_colour)
            values {values_sql}
            on conflict (room_code, player_id) do update set
                -- [A345] the order too: a seat freed and another joined used to leave two
                -- rows with one seat number, so seat order on the next read was the
                -- database's arbitrary choice. Rewriting it keeps it the join order.
                seat_order = excluded.seat_order,
                franchise = excluded.franchise, kit_name = excluded.kit_name,
                kit_monogram = excluded.kit_monogram, kit_colour = excluded.kit_colour
            """,
            params,
        )
    room.loaded_seats = seat_rows   # what the database now holds


def clean_player_name(raw: str) -> str:
    """A seat name as typed, with runs of whitespace collapsed -- refused if it carries a
    control or format character, or an angle bracket.

    The page escapes every name it draws (common.js `esc`), and that is the fix for
    markup in a name. This is the second layer: a room can be listed publicly and its
    host's name shown to strangers, so a name that could only ever be an attempt at
    markup is turned away before it is stored, rather than trusted to every render site
    that exists now and every one written later."""
    name = " ".join(str(raw).split())
    if not name:
        raise RoomError("enter a name")
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        raise RoomError("a name cannot contain control characters")
    if "<" in name or ">" in name:
        raise RoomError("a name cannot contain < or >")
    return name


def create_room(conn, fmt: str, timer_seconds: int, host_name: str,
                 draft_mode: str = "stat", is_open: bool = False,
                 game: str = "draft", kit: dict | None = None,
                 trades: bool = False, legends: bool = False,
                 kit_premium_ok: bool = False, pro: bool = False) -> tuple[Room, str]:
    if game not in GAMES:
        raise RoomError(f"unknown game {game!r}: choose one of {GAMES}")
    if game != "draft" and fmt != "league":
        # Ten franchises bid, so ten sides play: ratified as league only [A139].
        raise RoomError("an auction room plays the ten-team league")
    if fmt not in ROOM_FORMATS:
        raise RoomError(f"unknown format {fmt!r}: choose one of {sorted(ROOM_FORMATS)}")
    if timer_seconds not in TIMER_CHOICES:
        raise RoomError(f"timer must be one of {TIMER_CHOICES}")
    if draft_mode not in DRAFT_MODES:
        raise RoomError(f"unknown draft_mode {draft_mode!r}: choose one of {DRAFT_MODES}")
    host_name = clean_player_name(host_name)
    _sweep_stale_rooms(conn)
    room_seed = sess.new_seed()
    host_id = secrets.token_urlsafe(8)
    room = Room(code=_new_code(conn), format=fmt, timer_seconds=timer_seconds,
                seed=room_seed, host_id=host_id, draft_mode=draft_mode, is_open=is_open,
                game=game, trades=bool(trades) and game not in ("draft", "mini"),
                legends={} if legends and game not in ("draft", "mini") else None,
                pro=bool(pro))
    room.players[host_id] = RoomPlayer(host_id, host_name, is_cpu=False)
    room.players[host_id].kit = _arriving_kit(room, host_id, kit, kit_premium_ok)
    _save_room(conn, room)
    return room, host_id


def join_room(conn, code: str, name: str, deck: Deck,
              kit: dict | None = None, kit_premium_ok: bool = False) -> tuple[Room, str]:
    name = clean_player_name(name)
    room = _load_room(conn, code)
    franchise = None
    if in_pre_auction(room):
        # [A363] Until the bidding starts a newcomer takes over a franchise a computer team
        # holds -- the first in the usual order; they may switch to another one still free.
        cpu = _free_cpu_seat(room)
        if cpu is None:
            raise RoomError("every franchise has a person already")
        franchise = room.players[cpu].franchise
        _remove_seat(conn, room, code, cpu)
    elif room.status != "lobby":
        if arrival_open(room):
            # [A374] the bidding has started: in without a seat, for the host to give one
            return _add_spectator(conn, room, name)
        raise RoomError("this room has already started")
    elif room.full:
        raise RoomError("this room is full")
    player_id = secrets.token_urlsafe(8)
    room.players[player_id] = RoomPlayer(player_id, name, is_cpu=False, franchise=franchise)
    room.players[player_id].kit = _arriving_kit(room, player_id, kit, kit_premium_ok)
    _save_room(conn, room)
    return room, player_id


# --- team kits [A151] ------------------------------------------------------------------
#
# A draft room's drafted sides are mixes of franchises and so have no crest; each wears a
# kit instead (web/kit.py). A seat that never chose one wears a default computed on read,
# never stored -- so a default can make way for a kit somebody else chooses later, and the
# first thing a player chooses is the first thing written. Auction seats are franchises
# and filler seats historical squads: neither has a kit, both have a crest.

def seat_kits(room: Room) -> dict[str, Kit]:
    """player_id -> the kit that seat's side wears, for every drafting seat of a draft
    room; empty for an auction room. Chosen kits first, then defaults in seat order, each
    default avoiding every monogram and colour already worn -- so two seats in one room
    never carry the same badge."""
    if room.game != "draft":
        return {}
    drafting = [(i, pid, p) for i, (pid, p) in enumerate(room.players.items())
                if not p.is_cpu]
    out = {pid: p.kit for _, pid, p in drafting if p.kit is not None}
    taken_monograms = {k.monogram for k in out.values()}
    taken_colours = {k.colour for k in out.values()}
    for i, pid, p in drafting:
        if pid in out:
            continue
        k = default_kit(p.name, i, taken_monograms, taken_colours)
        out[pid] = k
        taken_monograms.add(k.monogram)
        taken_colours.add(k.colour)
    return out


def _arriving_kit(room: Room, player_id: str, raw: dict | None,
                  premium_ok: bool = False) -> Kit | None:
    """The kit a player brings into a room from their account or browser. Never a reason
    to refuse a join: an invalid one is dropped (the seat wears a default), and one whose
    monogram another seat already wears keeps its name and colour with the monogram made
    unique, exactly as a default would be."""
    if raw is None or room.game != "draft":
        return None
    try:
        k = parse_kit(raw, premium_ok)
    except KitError:
        return None
    taken = {kk.monogram for pid, kk in seat_kits(room).items() if pid != player_id}
    if k.monogram in taken:
        k = Kit(k.name, default_kit(k.name, 0, taken, set()).monogram, k.colour)
    return k


def set_kit(conn, code: str, player_id: str, raw: dict, premium_ok: bool = False) -> Room:
    """A seat chooses its kit. Any time until the room's matches start -- through the
    lobby, the draft and the squad review -- and locked after, so a side cannot change
    its name halfway through a tournament it is already on the scoreboard of."""
    room = _load_room(conn, code)
    if player_id not in room.players:
        raise RoomError("you are not in this room")
    if room.game != "draft":
        raise RoomError("in an auction your side is its franchise")
    if room.players[player_id].is_cpu:
        raise RoomError("a filler seat has no kit")
    if any(isinstance(mv, dict) and mv.get("kind") == "start" for mv in room.match_moves):
        raise RoomError("the matches have started -- kits are locked")
    try:
        k = parse_kit(raw, premium_ok)
    except KitError as exc:
        raise RoomError(str(exc)) from exc
    for pid, other in seat_kits(room).items():
        if pid != player_id and other.monogram == k.monogram:
            raise RoomError(f"another side in this room already wears {k.monogram}")
    room.players[player_id].kit = k
    _save_room(conn, room)
    return room


def choose_franchise(conn, code: str, player_id: str, short: str) -> Room:
    """An auction room's lobby: a seat claims a franchise. Refused if another seat holds
    it -- checked here for a clear message, and by a unique index in the database for the
    case of two people choosing in the same instant (migration 033)."""
    from game.auction import FRANCHISES
    room = _load_room(conn, code)
    if room.game == "draft":
        raise RoomError("only an auction room has franchises")
    if room.status != "lobby" and not in_pre_auction(room):
        raise RoomError("franchises are chosen in the lobby")
    if player_id not in room.players:
        raise RoomError("you are not seated in this room")
    if short not in {s for s, _ in FRANCHISES}:
        raise RoomError(f"unknown franchise {short!r}")
    holder = next((pid for pid, p in room.players.items()
                   if p.franchise == short and pid != player_id), None)
    if in_pre_auction(room):
        # [A363] Only to a franchise a computer team holds, and only before you have traded:
        # a retention made for your old franchise is simply set aside.
        if holder is None or not room.players[holder].is_cpu:
            raise RoomError(f"{short} is already taken")
        _refuse_if_traded(room, player_id, "change franchise")
        old = room.players[player_id].franchise
        _remove_seat(conn, room, code, holder)
        conn.execute("update room_players set franchise = %s where room_code = %s "
                     "and player_id = %s", (short, code, player_id))
        room.players[player_id].franchise = short
        _add_cpu_seat(room, old)
        _save_room(conn, room)
        return room
    if holder is not None:
        raise RoomError(f"{short} is already taken")
    room.players[player_id].franchise = short
    _save_room(conn, room)
    return room


def randomise_franchises(conn, code: str, player_id: str, rng=None) -> Room:
    """The host hands every person in an auction room's lobby a random franchise, all at
    once. Optional and repeatable: anyone may still pick their own afterwards, and pressing
    it again rerolls. A reroll never hands back the exact assignment already held, so the
    button always visibly does something.

    The franchises are cleared before the new ones are written, because two seats swapping
    franchises in one statement would trip migration 033's unique index on the first row
    -- Postgres checks a non-deferrable unique index row by row, not at the statement's
    end. Both writes are in this request's one transaction, so nobody sees the gap."""
    from game.auction import FRANCHISES
    rng = rng or random.SystemRandom()
    room = _load_room(conn, code)
    if room.game == "draft":
        raise RoomError("only an auction room has franchises")
    if player_id != room.host_id:
        raise RoomError("only the host can hand out franchises")
    if room.status != "lobby":
        raise RoomError("franchises are chosen in the lobby")
    people = list(room.players)   # a lobby holds only people; computer seats come at start
    shorts = [s for s, _ in FRANCHISES]
    before = {pid: room.players[pid].franchise for pid in people}
    for _ in range(20):
        drawn = dict(zip(people, rng.sample(shorts, len(people))))
        if drawn != before:
            break
    conn.execute("update room_players set franchise = null where room_code = %s",
                 (room.code,))
    for pid, short in drawn.items():
        room.players[pid].franchise = short
    room.loaded_seats = None   # the clear above makes every seat row a change to write
    _save_room(conn, room)
    return room


def set_trades(conn, code: str, player_id: str, on: bool) -> Room:
    """[A174] The host turns an auction room's trade window on or off -- in the lobby
    only, because a window decided after bidding began would change the rules of an
    auction people are already playing."""
    room = _load_room(conn, code)
    if room.game == "draft":
        raise RoomError("only an auction room has a trade window")
    if room.game == "mini":           # [A301] the squads are the real retained ones
        raise RoomError("the 2027 mini auction has no trade window")
    if player_id != room.host_id:
        raise RoomError("only the host can change the trade window")
    if room.status != "lobby":
        raise RoomError("the trade window is decided before the auction starts")
    room.trades = bool(on)
    _save_room(conn, room)
    return room


def set_legends(conn, code: str, player_id: str, on: bool) -> Room:
    """[A215] The host turns career legends on or off, in the lobby only, as `set_trades`.
    Turning them off forgets every legend chosen."""
    room = _load_room(conn, code)
    if room.game == "draft":
        raise RoomError("only an auction room has career legends")
    if room.game == "mini":           # [A301] the squads are the real retained ones
        raise RoomError("the 2027 mini auction has no career legends")
    if player_id != room.host_id:
        raise RoomError("only the host can change career legends")
    if room.status != "lobby":
        raise RoomError("career legends are decided before the auction starts")
    room.legends = ({} if room.legends is None else room.legends) if on else None
    _save_room(conn, room)
    return room


def set_pro(conn, code: str, player_id: str, on: bool) -> Room:
    """[A311] The host makes the room a Pro room or not, in the lobby. That the host holds a
    pass is the route's business (a seat has no account); this only keeps the setting.
    Turning it off drops every legend past each seat's first."""
    room = _load_room(conn, code)
    if player_id != room.host_id:
        raise RoomError("only the host can make this a Pro room")
    if room.status != "lobby":
        raise RoomError("a Pro room is decided before the room starts")
    if not on and room.host_watching:
        raise RoomError("take a seat before turning Pro off: watching is a Pro room's")
    room.pro = bool(on)
    if not room.pro and room.spectators:
        # [A345] watching comes with a Pro room; the people watching it stop watching
        conn.execute("update rooms set spectators = '{}'::jsonb where code = %s", (room.code,))
        room.spectators = {}
    if not room.pro and room.legends:
        room.legends = {pid: seat_legends(room, pid)[:1] for pid in room.legends}
    if not room.pro:
        room.rules = None              # [A331] house rules are a Pro room's
    _save_room(conn, room)
    return room


def set_rules(conn, code: str, player_id: str, raw: dict) -> Room:
    """[A331] The host of a Pro auction room sets its house rules, in the lobby. Every rule
    is checked against its fixed list (`web.house_rules.parse`); only the ones that differ
    from the standard are kept. Locked when the auction starts, like every lobby setting."""
    from web import house_rules
    room = _load_room(conn, code)
    if player_id != room.host_id:
        raise RoomError("only the host can change the house rules")
    if room.status != "lobby":
        raise RoomError("house rules are decided before the auction starts")
    if not room.pro:
        raise RoomError("house rules come with a Pro room")
    try:
        room.rules = house_rules.parse(raw, room.game)
    except house_rules.HouseRuleError as exc:
        raise RoomError(str(exc)) from exc
    _save_room(conn, room)
    return room


# --- watching [A345] -------------------------------------------------------------------
#
# Ratified by the user 2026-12-03: in a Pro auction room (its host holds a pass) the host
# may run the auction without playing in it, and anyone with the code may join to watch, at
# any time, with a name and no account. A watcher is never a seat (see `Room.spectators`).

WATCHERS_MAX = 20                    # [A345] each one polls; a cap keeps a room's reads bounded
WATCH_GAMES = ("auction", "mega", "mini")


def can_watch_game(game: str, pro: bool) -> bool:
    return bool(pro) and game in WATCH_GAMES


def can_watch(room: Room) -> bool:
    """Watching is a Pro auction room's: who may make a room Pro is the route's business
    (the host's pass, A311), so this only reads the setting."""
    return can_watch_game(room.game, room.pro)


def arrival_open(room: Room) -> bool:
    """[A374] Someone may arrive in an auction room whose bidding has started, without a
    seat, so the host can hand them one: in a Pro room they watch; in any other they wait
    for a seat and see nothing of the floor until they have one."""
    return (room.game in WATCH_GAMES and room.status == "auctioning"
            and not in_pre_auction(room))


def waiting_for_seat(room: Room, member: str | None) -> bool:
    """[A374] An arrival in a room that cannot be watched: they wait for the host."""
    return (member is not None and member in room.spectators and member not in room.players
            and not can_watch(room))


def watch_room(conn, code: str, name: str) -> tuple[Room, str]:
    """Join to watch, at any stage of the room. ONE statement that appends the watcher and
    checks the cap together, so two people arriving in the same instant cannot both take
    the twentieth place. It does NOT bump `version`: nothing a player sees has changed,
    and a version bump would make every seat refetch for a stranger arriving (the
    heartbeat's reasoning, A124). The watcher count reaches pages with the next real
    change."""
    name = clean_player_name(name)
    room = _load_room(conn, code, lock=False)
    if not can_watch(room) and not arrival_open(room):
        raise RoomError("only a Pro auction room can be watched")
    return _add_spectator(conn, room, name)


def _add_spectator(conn, room: Room, name: str) -> tuple[Room, str]:
    watcher_id = secrets.token_urlsafe(8)
    row = conn.execute(
        """
        update rooms set spectators = spectators || jsonb_build_object(%s::text, %s::text),
                         updated_at = now()
         where code = %s
           and (select count(*) from jsonb_object_keys(spectators) k where k <> host_id) < %s
        returning spectators
        """,
        (watcher_id, name, room.code, WATCHERS_MAX),
    ).fetchone()
    if row is None:
        raise RoomError(f"this room already has {WATCHERS_MAX} people watching")
    room.spectators = dict(row[0] or {})
    return room, watcher_id


def unwatch(conn, code: str, watcher_id: str) -> None:
    """A watcher leaves. The host watching does not leave this way: they take a seat
    (`set_host_watch`) or the room ends with them."""
    room = _load_room(conn, code, lock=False)
    if watcher_id == room.host_id:
        raise RoomError("the host can't leave -- there's no one to hand the room off to")
    conn.execute("update rooms set spectators = spectators - %s::text where code = %s",
                 (watcher_id, room.code))


def set_host_watch(conn, code: str, player_id: str, on: bool) -> Room:
    """The host gives up their seat to run the room without playing, or takes one back. In
    the lobby only, like every setting: once the auction starts the seats are a fixed set
    the move log is keyed to. Giving the seat up frees it, so ten people can play; taking it
    back needs a free one. A seat taken back joins at the end of the seat order."""
    room = _load_room(conn, code)
    if player_id != room.host_id:
        raise RoomError("only the host can choose to watch")
    if room.status != "lobby":
        raise RoomError("the host chooses to play or watch before the room starts")
    if not can_watch(room):
        raise RoomError("hosting without playing comes with a Pro auction room")
    if bool(on) == room.host_watching:
        return room
    if on:
        name = room.players[room.host_id].name
        legends = dict(room.legends or {})
        if legends.pop(room.host_id, None) is not None:   # a legend comes with a seat
            room.legends = legends
        _remove_seat(conn, room, room.code, room.host_id)
        _save_room(conn, room)
        conn.execute(
            "update rooms set spectators = spectators || jsonb_build_object(%s::text, %s::text)"
            " where code = %s", (room.host_id, name, room.code))
        room.spectators = {**room.spectators, room.host_id: name}
    else:
        if room.full:
            raise RoomError("every seat is taken: there is no seat to take back")
        name = room.spectators.get(room.host_id) or "Host"
        room.players[room.host_id] = RoomPlayer(room.host_id, name, is_cpu=False)
        _save_room(conn, room)
        conn.execute("update rooms set spectators = spectators - %s::text where code = %s",
                     (room.host_id, room.code))
        room.spectators = {k: v for k, v in room.spectators.items() if k != room.host_id}
    return room


LEGENDS_BASE = 1        # [A215] one legend a seat
LEGEND_SLOTS_MAX = 3    # [A311, A312] one, a Pro room's second, a pass holder's extra


def seat_legends(room: Room, player_id: str) -> list[dict]:
    """[A311] A seat's legends in order. A room from before stored one object, which reads
    as a list of one; every room since stores a list."""
    v = (room.legends or {}).get(player_id)
    if v is None:
        return []
    return [x for x in v if x] if isinstance(v, list) else [v]


def legend_slots(room: Room, holder: bool = False) -> int:
    """How many legends a seat may bring: one, plus one in a Pro room [A311], plus one for a
    pass holder while the room's pass perks are on [A312]."""
    return LEGENDS_BASE + (1 if room.pro else 0) + (1 if room.perks and holder else 0)


def _shared_slots(room: Room) -> int:
    """Legends every seat may bring, pass or no pass; a legend past these is a pass perk."""
    return LEGENDS_BASE + (1 if room.pro else 0)


def is_perk(legend: dict) -> bool:
    """[A312] A legend only pass perks let in: a pass holder's extra one, or one from a
    career played with pass boosts (A310). Marked so everyone in the room can see it."""
    return bool(legend.get("perk") or legend.get("boosted"))


def set_perks(conn, code: str, player_id: str, on: bool) -> Room:
    """[A312] The host turns pass perks on or off, in the lobby (on by default, ratified by
    the user). Turning them off drops every legend that only perks let in."""
    room = _load_room(conn, code)
    if player_id != room.host_id:
        raise RoomError("only the host can change pass perks")
    if room.status != "lobby":
        raise RoomError("pass perks are decided before the room starts")
    room.perks = bool(on)
    if not room.perks and room.legends:
        kept = {pid: [x for x in seat_legends(room, pid) if not is_perk(x)]
                for pid in room.legends}
        room.legends = {pid: v for pid, v in kept.items() if v}
    _save_room(conn, room)
    return room


def set_legend(conn, code: str, player_id: str, legend: dict | None, slot: int = 0,
               holder: bool = False) -> Room:
    """[A215] A seat brings a legend (a copy of a saved career's best season), or none.
    Who owns the career is the route's business: this only places it. [A311] `slot` is
    which of the seat's legends this is (0 first); `holder`, whether the caller holds a
    pass, which only the route can know (a seat has no account)."""
    room = _load_room(conn, code)
    if room.legends is None:
        raise RoomError("career legends are off in this room")
    if player_id not in room.players or room.players[player_id].is_cpu:
        raise RoomError("you are not in this room")
    if room.status != "lobby":
        raise RoomError("legends are chosen before the auction starts")
    if legend is not None and not legend.get("skilled"):       # [A284]
        raise RoomError("only a legend built with skills can be brought into a room")
    if legend is not None and legend.get("boosted") and not room.perks:   # [A310, A312]
        raise RoomError("the host has turned pass perks off: a career played with pass "
                        "boosts cannot bring its legend into this room")
    slots = legend_slots(room, holder)
    if not 0 <= slot < min(slots, LEGEND_SLOTS_MAX):
        n = min(slots, LEGEND_SLOTS_MAX)
        raise RoomError(f"you may bring {n} legend{'s' if n != 1 else ''} in this room")
    mine = seat_legends(room, player_id)
    if legend is not None:
        base = str(legend.get("career") or "").partition("@")[0]
        if base and any(i != slot and str(x.get("career") or "").partition("@")[0] == base
                        for i, x in enumerate(mine)):
            raise RoomError("that career is already one of your legends")
    if legend is not None and slot >= _shared_slots(room):
        legend = {**legend, "perk": True}                    # [A312] a pass holder's extra
    if slot < len(mine):
        if legend is None:
            mine.pop(slot)
        else:
            mine[slot] = legend
    elif legend is not None:
        mine.append(legend)
    legends = dict(room.legends)
    if mine:
        legends[player_id] = mine
    else:
        legends.pop(player_id, None)
    room.legends = legends
    _save_room(conn, room)
    return room


@dataclass
class OpenRoom:
    """One row of the public browse list -- just enough to show and join it, never the
    full `Room` (a joiner has no business seeing another seat's own progress before
    they're even in)."""

    code: str
    format: str
    timer_seconds: int
    draft_mode: str
    host_name: str
    seats_filled: int
    game: str = "draft"
    trades: bool = False
    watchable: bool = False     # [A345] a Pro auction room: anyone may join to watch
    scheduled_at: float | None = None   # [A361] when the host plans to start


def list_open_rooms(conn) -> list[OpenRoom]:
    """Open, still-joinable rooms -- `is_open`, still in the lobby, and ACTIVE within
    `OPEN_ROOM_IDLE_MINUTES` -- most recently active first, capped at `OPEN_ROOMS_LIMIT`.

    The idle filter is here as well as in the sweep, and duplicating it is the point: the
    sweep only runs when somebody creates a room, so without this a dead room stays
    advertised until that happens to occur. Filtering on read makes the list correct
    immediately and costs no write.

    Ordered by activity rather than creation, which is a real change of meaning: a room
    somebody just joined is a better thing to show a stranger than one merely created more
    recently and since abandoned.

    A room already full is excluded here in Python, not SQL: capacity is
    `ROOM_FORMATS[format]`, a constant keyed by format, not a stored column, so there is
    nothing to compare against inside the query itself."""
    rows = conn.execute(
        """
        select r.code, r.format, r.timer_seconds, r.draft_mode,
               coalesce((select name from room_players
                          where room_code = r.code and player_id = r.host_id),
                        r.spectators ->> r.host_id) as host_name,
               (select count(*) from room_players
                 where room_code = r.code and not is_cpu) as seats_filled,
               r.game, r.trades, r.pro, extract(epoch from r.scheduled_at)
          from rooms r
         where r.is_open
           and (r.status = 'lobby'
                -- [A363] still joinable: opened into the pre-auction stage, no bidding yet
                or (r.status = 'auctioning' and r.moves -> 0 ->> 'k' = 'pre'
                    and not r.moves @> '[{"k": "bid_start"}]'::jsonb))
           and (r.updated_at > now() - make_interval(mins => %s)
                or r.scheduled_at > now() - make_interval(hours => %s))
         order by r.updated_at desc
         limit %s
        """,
        (OPEN_ROOM_IDLE_MINUTES, SCHEDULE_GRACE_HOURS, OPEN_ROOMS_LIMIT),
    ).fetchall()
    return [
        OpenRoom(code=code, format=fmt, timer_seconds=timer_seconds, draft_mode=draft_mode,
                 host_name=host_name or "Host", seats_filled=seats_filled, game=game,
                 trades=bool(trades), watchable=can_watch_game(game, pro),
                 scheduled_at=float(when) if when is not None else None)
        for code, fmt, timer_seconds, draft_mode, host_name, seats_filled, game, trades, pro,
            when in rows
        if seats_filled < ROOM_FORMATS[fmt]
    ]


def _remove_seat(conn, room: Room, code: str, target_id: str) -> None:
    """The one place a seat actually leaves `room_players` -- `_save_room`'s own write
    there is insert-or-do-nothing (never an update, never a delete), so removing an
    entry from `room.players` in memory and calling `_save_room` would never touch the
    corresponding row. Shared by `leave_room` and `kick_player`, which differ only in
    WHO is allowed to invoke it against WHOM, not in what removal itself does."""
    del room.players[target_id]
    conn.execute("delete from room_players where room_code = %s and player_id = %s",
                 (code, target_id))


def _free_cpu_seat(room: Room) -> str | None:
    """[A363] The computer seat a newcomer takes over: the first franchise in the usual order
    that a computer team holds."""
    from game.auction import FRANCHISES
    for short, _name in FRANCHISES:
        for pid, p in room.players.items():
            if p.is_cpu and p.franchise == short:
                return pid
    return None


def _add_cpu_seat(room: Room, short: str) -> None:
    from game.auction import FRANCHISES
    cpu_id = f"__cpu_{short}__"
    room.players[cpu_id] = RoomPlayer(cpu_id, dict(FRANCHISES)[short], is_cpu=True,
                                      franchise=short)


def _refuse_if_traded(room: Room, player_id: str, what: str) -> None:
    """[A363] Trade moves are a sequence -- offers are numbered, answers name a number -- so
    a seat that has made, answered or been offered a trade cannot leave or move franchise
    without changing what every later move means. Retentions are a set, and are dropped."""
    for m in room.moves:
        if m.get("k") in ("retain", "pre_retain", PRE_MARK):
            continue
        if player_id in (m.get("seat"), m.get("to")):
            raise RoomError(f"a player who has traded before the auction can't {what}")


def _free_seat(conn, room: Room, code: str, player_id: str) -> None:
    """A seat leaves: in the lobby it is simply gone; [A363] before the bidding its
    franchise goes back to a computer team."""
    if in_pre_auction(room):
        _refuse_if_traded(room, player_id, "leave")
        short = room.players[player_id].franchise
        if room.legends:
            room.legends.pop(player_id, None)
        _remove_seat(conn, room, code, player_id)
        _add_cpu_seat(room, short)
        _save_room(conn, room)
        return
    _remove_seat(conn, room, code, player_id)


def leave_room(conn, code: str, player_id: str) -> Room:
    """A non-host seat leaving the LOBBY is actually freed here, not just abandoned
    client-side. Without this, a seat lingered forever, and rejoining under the same
    code added a brand new player_id alongside the ghost rather than reclaiming it --
    the duplicate-seat bug this closes. Scoped to the lobby only: once drafting starts,
    seats are a fixed count the snake turn order and move log are keyed to (A73), and an
    inactive human's turn already times out into an auto-pick -- there is no seat to
    free."""
    room = _load_room(conn, code)
    if room.status != "lobby" and not in_pre_auction(room):
        raise RoomError("a seat can only be freed while the room is still in its lobby")
    if player_id == room.host_id:
        raise RoomError("the host can't leave -- there's no one to hand the room off to")
    if player_id not in room.players:
        raise RoomError("you are not seated in this room")
    _free_seat(conn, room, code, player_id)
    return room


def kick_player(conn, code: str, host_id: str, target_id: str) -> Room:
    """The host's mirror of `leave_room` -- the same removal, invoked against someone
    else's seat rather than the caller's own, for a seat that needs freeing by someone
    ELSE's decision (AFK, wrong lobby, whatever) rather than its own occupant's. Same
    scope as `leave_room`: lobby only, and the host itself can never be the target
    (nobody to hand the room off to)."""
    room = _load_room(conn, code)
    target_id = resolve_member(room, target_id) or target_id     # [A364] a handle
    if host_id != room.host_id:
        raise RoomError("only the host can remove another seat")
    if room.status != "lobby" and not in_pre_auction(room):
        raise RoomError("a seat can only be removed before the bidding starts")
    if target_id == room.host_id:
        raise RoomError("the host can't be removed")
    if target_id not in room.players or room.players[target_id].is_cpu:
        raise RoomError("that seat is not in this room")
    _free_seat(conn, room, code, target_id)
    return room


def start_room(conn, code: str, player_id: str, deck: Deck) -> Room:
    """Host-only. Fills every seat still empty with a CPU seat and starts the first
    turn's clock. Unlike the old per-seat-independent design, a CPU's twelve can no
    longer be validated as feasible up front -- it depends on what humans take at their
    own turns, interleaved with the CPU's, so there is nothing to pre-draft or check
    here any more. A draft that turns out to be unservable is discovered lazily, at
    whichever turn it actually happens on, and marks the room "failed" (`_resolve`)."""
    room = _load_room(conn, code)
    if player_id != room.host_id:
        raise RoomError("only the host can start the draft")
    if room.status != "lobby":
        raise RoomError("this room has already started")

    if room.game != "draft":
        if not any(not p.is_cpu for p in room.players.values()):
            # [A345] a watching host with nobody seated would start an auction of computer
            # teams alone, which resolves in one request with nothing to watch
            raise RoomError("nobody is playing yet: someone needs to take a seat")
        # [A284] a legend chosen before the skills rule (it carries no `skilled` mark) is not
        # played; the seat simply starts without one
        if room.legends:
            kept = {p: [x for x in seat_legends(room, p) if x.get("skilled")]
                    for p in room.legends}
            room.legends = {p: v for p, v in kept.items() if v}
        _start_auction(room, deck)
        _save_room(conn, room)
        return room

    n = 0
    while len(room.players) < room.seats:
        n += 1
        cpu_id = f"__cpu_{n}__"
        room.players[cpu_id] = RoomPlayer(cpu_id, f"CPU {n}", is_cpu=True)

    room.status = "drafting"
    room.turn_started_at = time.time()
    _save_room(conn, room)
    return room


def _start_auction(room: Room, deck: Deck) -> None:
    """Every human without a franchise is given the first one free; every franchise left
    over becomes a computer seat that bids for real -- not a historical squad dropped in,
    as a draft room's filler is, because in an auction the other teams are rivals for the
    same players [A139]."""
    from game.auction import FRANCHISES
    from web import room_auction
    held = {p.franchise for p in room.players.values() if p.franchise}
    free = [s for s, _ in FRANCHISES if s not in held]
    for p in room.players.values():
        if not p.franchise:
            p.franchise = free.pop(0)
    for short, name in FRANCHISES:
        if short in free:
            cpu_id = f"__cpu_{short}__"
            room.players[cpu_id] = RoomPlayer(cpu_id, name, is_cpu=True, franchise=short)
    room_auction.start(room, deck)


def play_again(conn, code: str, player_id: str) -> Room:
    """Any seated player, not the host only -- resets a finished room back to its own
    lobby, in place: same code, same host, same format/timer_seconds/draft_mode, same
    real seats, but a FRESH seed (so playing again is a genuinely new draft and match,
    not a rerun of the one just finished) and both move logs wiped. CPU seats are
    dropped rather than carried over -- `start_room` refills whatever's still empty when
    the host next clicks Start, so keeping last game's CPU count would misrepresent who
    actually showed up this time, the same reasoning `leave_room`/`kick_player` already
    apply to a departing seat.

    Idempotent by design: if the room is already back in 'lobby' -- because some OTHER
    seat's own "play again" click already reset it -- this is a no-op rather than a
    second reset, so several players clicking within the same couple of seconds converge
    on one shared lobby instead of racing or double-resetting each other's fresh seed.
    `_load_room`'s row lock (its own docstring) is what makes that convergence safe
    rather than a check-then-act gap: two concurrent calls serialise through it, and
    whichever runs second sees the first's already-'lobby' room and returns immediately.
    """
    room = _load_room(conn, code)
    if player_id not in room.players and player_id != room.host_id:   # [A345] or watching
        raise RoomError("you are not seated in this room")
    if room.status == "lobby":
        return room
    if room.status not in ("complete", "failed"):
        raise RoomError(f"cannot play again while the room is still {room.status}")

    for cpu_id in [pid for pid, p in room.players.items() if p.is_cpu]:
        _remove_seat(conn, room, code, cpu_id)

    room.status = "lobby"
    room.seed = sess.new_seed()
    # [A370] the host's accelerated-auction cutoff is a lobby setting, kept like the others
    room.moves = [m for m in room.moves if m.get("k") == "accel_at"][-1:]
    room.match_moves = []
    room.turn_started_at = 0.0
    room.failure_reason = None
    _save_room(conn, room)
    # `_save_room`'s own ON CONFLICT clause deliberately excludes `seed` -- it's "set
    # once at creation, never updated" for every OTHER mutator, and this is the one
    # place in the whole module that's meant to be the exception, so it gets its own
    # narrow write rather than loosening the general one for everybody.
    conn.execute("update rooms set seed = %s, scheduled_at = null where code = %s",
                 (room.seed, code))
    # [A361] A new game: the old schedule has passed, and nobody is ready for it yet.
    conn.execute("update room_presence set ready = false where room_code = %s", (code,))
    room.scheduled_at = None
    return room


# --- turn order -------------------------------------------------------------------------

def turn_seat_index(move_no: int, n_seats: int) -> int:
    """0-indexed seat position whose turn `move_no` (0-indexed, overall across the whole
    room) belongs to. Standard snake draft: ascending on even rounds, descending on odd
    -- 1234 4321 1234... Round 0 (even) ascending gives seat positions 0,1,2,3; round 1
    (odd) descending gives 3,2,1,0; round 2 ascending again. Every seat therefore gets an
    equal mix of firsts and lasts across a full draft, the standard snake fairness
    property -- seat order is left as join order (host first), unrandomised, since that
    property already makes it fair over the whole draft."""
    round_no, pos = divmod(move_no, n_seats)
    return pos if round_no % 2 == 0 else n_seats - 1 - pos


# --- the shared replay -------------------------------------------------------------------

@dataclass
class SeatProgress:
    """One seat's own progress, rebuilt fresh on every `replay_room` call -- the per-seat
    half of what used to live entirely in a `web.session.Session`, now interleaved with
    every other seat's against one shared `taken` set.

    `historical_name` is set only for a FILLER seat (see `replay_room`'s own comment) --
    a real franchise-season's display name, assigned once the room starts drafting and
    never touched again. `None` for every drafting seat."""

    order: list = field(default_factory=lambda: [None] * XI_SIZE)
    impact: Card | None = None
    picks: list = field(default_factory=list)
    open_slots: set = field(default_factory=lambda: set(ALL_SLOTS))
    keeper_have: bool = False
    bowl_have: int = 0
    overseas_taken: int = 0
    historical_name: str | None = None

    @property
    def done(self) -> bool:
        return len(self.picks) >= TWELVE_SIZE


@dataclass
class RoomReplay:
    """The whole room's state at this instant, rebuilt from scratch by replaying
    `room.moves` from move 0 -- the same 'resolve on read' pattern `web.session.replay`
    already used for one seat (SPEC 11.3), generalised to N seats sharing one pool."""

    seats: dict                                # player_id -> SeatProgress
    complete: bool
    stranded: bool = False
    pending_seat_id: str | None = None
    pending_deal: tuple | None = None          # (fs_id, candidates: list[Card])
    pending_blocked: list | None = None        # [(Card, reason)] -- the REST of the squad


def _apply(seat: SeatProgress, taken: set[str], card: Card, slot: int) -> None:
    """Mirrors `etl.feasibility.run_draft`'s own post-pick bookkeeping exactly, applied
    to one seat's progress plus the ONE shared taken set every seat draws against."""
    taken.add(card.person_id)
    if card.overseas is True:
        seat.overseas_taken += 1
    if card.keeper_eligible:
        seat.keeper_have = True
    if card.has_bowl:
        seat.bowl_have += 1
    seat.open_slots.discard(slot)
    seat.picks.append(card)
    if slot == IMPACT_SLOT:
        seat.impact = card
    else:
        seat.order[slot - 1] = card


def replay_room(room: Room, deck: Deck) -> RoomReplay:
    """Rebuild the whole room from scratch: one shared `rng` seeded from `room.seed`,
    one shared `taken` person-id set, and one `SeatProgress` per seat. Replays every
    recorded move in `room.moves` in order, dealing exactly one franchise-season per
    turn (the same deal-time redraw guarantee `run_draft` uses, via `eligible` from
    `etl.feasibility`, unmodified) against whichever DRAFTING seat's turn it is and the
    shared `taken` set. After the recorded history, deals the next pending turn the same
    way, which is what becomes visible (options included, to that seat only) or hidden
    (franchise/season only, to everyone else) at the API layer.

    A filler (`is_cpu`) seat never takes a turn at all -- it is handed a real historical
    franchise-season's algorithmic best eleven the instant the room starts drafting,
    reusing `game.season.historical_sides` (the exact mechanism solo's own season
    opposition is built from, A63) rather than drafting from the shared pool. That
    assignment is a pure function of `(room.seed, how many filler seats there are)`,
    independent of `room.moves` -- a filler's opposition is no more related to what
    humans draft than solo's nine opponents are related to the human's own twelve, so it
    can legally overlap a human's picks and never competes with them for a card.
    """
    seat_ids = list(room.players)
    drafting_ids = [pid for pid in seat_ids if not room.players[pid].is_cpu]
    filler_ids = [pid for pid in seat_ids if room.players[pid].is_cpu]
    n = len(drafting_ids)
    rng = random.Random(room.seed)
    taken: set[str] = set()
    seats = {pid: SeatProgress() for pid in seat_ids}

    if filler_ids:
        filler_rng = random.Random(f"{room.seed}-fillers")
        sides = historical_sides(deck, filler_rng, len(filler_ids))
        if len(sides) < len(filler_ids):
            raise RoomError("not enough legal historical squads to fill this room")
        for pid, side in zip(filler_ids, sides):
            seat = seats[pid]
            seat.order = list(side.xi)
            seat.impact = side.impact
            seat.picks = list(side.xi) + ([side.impact] if side.impact else [])
            seat.historical_name = side.name

    def _deal_for(pid: str):
        seat = seats[pid]
        remaining = TWELVE_SIZE - len(seat.picks)
        for _ in range(REDRAW_CAP):
            fs_id = rng.choice(deck.fs_ids)
            cards = deck.cards_by_fs.get(fs_id, ())
            candidates = list(eligible(
                cards, taken, frozenset(seat.open_slots), seat.keeper_have,
                seat.bowl_have, seat.overseas_taken, remaining,
            ))
            if candidates:
                return fs_id, candidates
        return None

    for move_no, mv in enumerate(room.moves):
        pid = drafting_ids[turn_seat_index(move_no, n)]
        if mv["seat"] != pid:
            raise sess.InvalidState(
                f"move {move_no} recorded for {mv['seat']!r}, expected {pid!r}")
        dealt = _deal_for(pid)
        if dealt is None:
            return RoomReplay(seats, complete=False, stranded=True, pending_seat_id=pid)
        fs_id, candidates = dealt
        if not (0 <= mv["index"] < len(candidates)):
            raise sess.InvalidState(
                f"choice {mv['index']} not among {len(candidates)} options dealt")
        card = candidates[mv["index"]]
        if mv["slot"] not in (card.slots & seats[pid].open_slots):
            raise sess.InvalidState(f"{card.name} cannot be placed at {mv['slot']}")
        _apply(seats[pid], taken, card, mv["slot"])

    if len(room.moves) >= n * TWELVE_SIZE:
        return RoomReplay(seats, complete=True)

    pid = drafting_ids[turn_seat_index(len(room.moves), n)]
    dealt = _deal_for(pid)
    if dealt is None:
        return RoomReplay(seats, complete=False, stranded=True, pending_seat_id=pid)
    fs_id, _candidates = dealt
    # The WHOLE squad, not just the pickable part -- same as solo's own deal (A64),
    # via the identical `sess._blocked` a solo session already uses, so the reasons
    # ("already drafted", "overseas quota full", the forward-check diagnoses) can never
    # drift between the two modes.
    blocked = sess._blocked(deck, fs_id, _draft_state(seats[pid]))
    return RoomReplay(seats, complete=False, pending_seat_id=pid, pending_deal=dealt,
                       pending_blocked=blocked)


def _draft_state(seat: SeatProgress) -> DraftState:
    """The one shape `etl.feasibility`'s own policies/`_blocked` need, built from a
    room seat's own progress -- identical to what `web.session.replay` builds from a
    solo `DraftState` at pause time, just sourced from `SeatProgress` instead."""
    return DraftState(
        picks=tuple(seat.picks), order=tuple(seat.order), impact=seat.impact,
        open_slots=frozenset(seat.open_slots), keeper_have=seat.keeper_have,
        bowl_have=seat.bowl_have, remaining=TWELVE_SIZE - len(seat.picks),
    )


def stranded_reason(room: Room, pid: str) -> str:
    """Why a draft room stranded, in words every seat may read. [A233]

    It names the PLAYER, never the seat id: a seat id is the only thing that proves who
    owns a seat (A231 -- no cookie), and this text is sent to every seat. It used to read
    "stranded on seat {player_id}'s turn", which handed every player in the room the id
    they would need to act as that player after "Play again" (A84 keeps the seats).
    """
    seat = room.players.get(pid)
    return f"stranded on {seat.name if seat else 'a player'}'s turn"


def public_failure_reason(room: Room) -> str | None:
    """`room.failure_reason` with any seat id replaced by that seat's name. [A233]

    `stranded_reason` no longer writes an id, but a room that stranded before it did,
    and a room lives 24 hours (ROOM_TTL_HOURS), so the stored text is cleaned on the way
    out as well rather than trusted to be new."""
    reason = room.failure_reason
    if not reason:
        return reason
    for pid, p in room.players.items():
        reason = reason.replace(pid, p.name)
    return reason


def _resolve(room: Room, deck: Deck) -> None:
    """Lazily catch the room up to the present: auto-pick (via `pick_afk`) for whoever's
    turn has actually timed out, before doing anything else. Called at the top of every
    room route, so no background scheduler is needed (A62).

    Filler (`is_cpu`) seats never reach this function at all -- `replay_room` only ever
    assigns `pending_seat_id` to a drafting seat, since a filler's historical squad is
    fixed the instant the room starts drafting rather than built turn by turn.

    A room can genuinely strand -- the same wildcard-optimism gap A73 documents for the
    solo draft (the forward check is an OPTIMISTIC bound: with one pick left it assumes
    a hypothetical future pick can be a keeper AND a bowler AND eligible wherever
    remains, and real archive data does not always supply one). Under a shared pool this
    is a materially broader failure surface than before: one seat's earlier picks can
    now strand a DIFFERENT seat by exhausting a card that seat specifically needed.
    Either way there is no undo and no reroll to recover with, so the room is marked
    "failed" and stops resolving -- reported to every seat, never a crash.
    """
    while room.status == "drafting":
        replay = replay_room(room, deck)
        if replay.stranded:
            room.status = "failed"
            room.failure_reason = stranded_reason(room, replay.pending_seat_id)
            return
        if replay.complete:
            room.status = "complete"
            return

        pid = replay.pending_seat_id
        if time.time() - room.turn_started_at <= room.timer_seconds + CLOCK_GRACE_S:
            return  # still within this seat's own window (and its grace, A146)

        fs_id, candidates = replay.pending_deal
        seat = replay.seats[pid]
        state = _draft_state(seat)
        # Seeded from the room's own state rather than left to ambient entropy. The pick
        # is recorded into `room.moves` immediately below, so replay determinism (A62)
        # holds either way -- but an unseeded draw made the choice unreproducible for
        # anyone debugging a room after the fact, and this codebase has already been bitten
        # once by a policy drawing from global `random` (A73). Keyed on the move count so
        # successive timeouts in one room do not all draw from the same stream position.
        rng = random.Random(f"{room.seed}:afk:{len(room.moves)}")
        card, slot = pick_afk(candidates, state, rng)
        index = next(i for i, c in enumerate(candidates) if c.person_id == card.person_id)
        room.moves = room.moves + [{"seat": pid, "index": index, "slot": slot}]
        room.turn_started_at = time.time()


def _mutable_state(room: Room):
    """Everything `_resolve` is capable of changing, as a comparable value -- used to tell
    "this poll actually caught the room up" from "another poll got here first".

    Deliberately NOT `room.version`: that only moves when a write happens, so comparing it
    across a resolve would always report no change and the room would never be saved at
    all. These are the four fields `_resolve` assigns to, and it assigns to nothing else.
    `moves` is compared by LENGTH because `_resolve` only ever appends -- it never edits a
    recorded move, and a length is cheap where a deep comparison of the whole log is not.
    """
    return (room.status, room.turn_started_at, len(room.moves), room.failure_reason)


class StaleMove(RoomError):
    """[A146] The move was made against a state the room has since left -- the clock
    auto-picked for this seat, or a lot closed -- so it is refused rather than applied to a
    deal the player never saw. Carries the caught-up room, so the page can show where the
    room really is at once instead of waiting for its next poll."""

    def __init__(self, message: str, room: "Room"):
        super().__init__(message)
        self.room = room


def submit_pick(conn, code: str, player_id: str, index: int, slot: int, deck: Deck,
                picks_made: int | None = None) -> Room:
    """`picks_made` is how many picks this seat had when the player chose [A146]. An index
    only means something against the deal it was read from, and in a snake draft the same
    seat can be on the clock twice running (A-B-B-A), so a pick that arrives after the
    clock auto-picked for it would otherwise land on the NEXT deal -- a player the person
    never clicked. With it, that pick is refused as stale instead. Optional so an old
    client still works exactly as before."""
    room = _load_room(conn, code)
    before = _mutable_state(room)
    _resolve(room, deck)
    if picks_made is not None and player_id in room.players:
        seat = replay_room(room, deck).seats.get(player_id)
        if seat is not None and len(seat.picks) != picks_made:
            if _mutable_state(room) != before:
                _save_room(conn, room)     # the catch-up is real whatever this pick does
            raise StaleMove("the clock ran out and a pick was made for you", room)
    if room.status != "drafting":
        raise RoomError(f"this room is not drafting (status: {room.status})")
    player = room.players.get(player_id)
    if player is None:
        raise RoomError("you are not seated in this room")
    if player.is_cpu:
        raise RoomError("a CPU seat cannot be picked for")

    replay = replay_room(room, deck)
    if replay.pending_seat_id != player_id:
        raise RoomError("it is not your turn")
    fs_id, candidates = replay.pending_deal
    if not (0 <= index < len(candidates)):
        raise RoomError(f"choice {index} not among {len(candidates)} options dealt")
    card = candidates[index]
    seat = replay.seats[player_id]
    if slot not in (card.slots & seat.open_slots):
        raise RoomError(f"{card.name} cannot be placed at {slot}")

    room.moves = room.moves + [{"seat": player_id, "index": index, "slot": slot}]
    room.turn_started_at = time.time()
    _resolve(room, deck)   # the next turn may already be a CPU's -- fast-forward it
    _save_room(conn, room)
    return room


def _touch_room(conn, room: Room) -> None:
    """Record that somebody is still here, at most once per PRESENCE_HEARTBEAT_MINUTES.

    A single UPDATE of one column, not a `_save_room`: nothing about the room has changed,
    so re-writing its moves and bumping `version` would be a lie to every client watching
    the version to order responses (A119) -- a heartbeat is not a state change and must not
    read as one.

    Guarded on `idle_seconds` from the read the caller already did, so the common poll
    costs nothing extra: a room being actively used writes once every five minutes,
    whatever its seat count and however fast anyone polls."""
    conn.execute("update rooms set updated_at = now() where code = %s", (room.code,))
    room.idle_seconds = 0.0


def room_state(conn, code: str, deck: Deck, caller: str | None = None) -> Room:
    """Read-only poll: resolve any expired turn first, so a client that polls slowly
    still sees an up-to-date room rather than one waiting on a clock nobody is checking.

    Answered from a LOCK-FREE read whenever possible -- this used to always take
    `_load_room`'s FOR UPDATE lock and always write back, even though the overwhelming
    majority of polls find nothing to resolve. With every connected seat polling every
    2 seconds (`ROOM_POLL`), that meant every poll serialised against every OTHER poll
    AND against a real pick submission for the same room, for no reason most of the
    time -- diagnosed as the cause of drafts intermittently freezing on a pick: a pick
    is a write that needs the lock, and if it landed while a concurrent poll already
    held it (or was queued behind one), the pick just waited.

    Safe because every WRITE path already resolves before saving: `submit_pick` calls
    `_resolve` before appending a move and again before `_save_room`, so the stored
    `status`/`moves` can only go stale by time passing with nobody writing -- exactly
    the condition `_resolve`'s own loop acts on (a pending turn's clock has run out).
    Checking that clock here, without a lock, is therefore equivalent to asking "would
    `_resolve` do anything at all" without needing the full replay to answer it. If the
    clock HASN'T run out, resolving is guaranteed to be a no-op and this returns the
    lock-free read directly. If it HAS, this escalates to a locked re-read and does the
    real resolve-and-save -- but only if the resolve actually changed something. Another
    poll may have caught the room up between this one's two reads, in which case there is
    nothing left to do and NOTHING IS WRITTEN; see the comment on that branch below for
    why that case is the common one at a timeout rather than a rare one."""
    room = _load_room(conn, code, lock=False)
    # Presence, before anything else and regardless of status: a lobby waiting on one more
    # player is exactly the case that generates no writes of its own, and is exactly the
    # case the idle sweep would otherwise delete out from under the people sitting in it.
    if room.idle_seconds > PRESENCE_HEARTBEAT_MINUTES * 60:
        # One self-contained UPDATE, so it needs no transaction either [A180].
        with outside_transaction(conn):
            _touch_room(conn, room)
    if room.status == "auctioning":
        if in_pre_auction(room):
            return room                   # [A363] no clock before the host starts the bidding
        from web import room_auction
        _here(room, caller)
        # `turn_started_at` is a DEADLINE in an auction room, not a start time. [A373] A
        # room held up only by seats nobody is at is caught up too.
        if (time.time() <= room.turn_started_at + CLOCK_GRACE_S
                and not room_auction.stalled_on_absent(room, deck)):
            return room
        room = _load_room(conn, code, lock=True)
        _here(room, caller)
        first = room_auction.replay(room, deck)            # [A365] for the chat's event lines
        if room_auction.resolve(room, deck):
            _save_room(conn, room)
            room_auction.note_chat(conn, room, deck, first)
        return room
    if (room.status != "drafting"
            or time.time() - room.turn_started_at <= room.timer_seconds + CLOCK_GRACE_S):
        return room
    room = _load_room(conn, code, lock=True)
    before = _mutable_state(room)
    _resolve(room, deck)
    if _mutable_state(room) == before:
        # Nothing to do after all, so nothing is written. This is the COMMON case at a
        # timeout rather than a rare one: every connected seat polls on its own 2s timer,
        # so when a turn's clock runs out they all escalate to the locked read at once and
        # queue behind each other -- but only the FIRST one through finds work. The rest
        # used to each perform a full write of identical content, serialised one after
        # another, with any real pick submitted in that window queuing behind the lot of
        # them (and able to hit `lock_timeout` and fail outright). Skipping the write does
        # not skip the lock, so this is not a correctness shortcut: the read is still
        # serialised against a concurrent writer, and a caller that DOES find work still
        # writes under the lock exactly as before.
        return room
    _save_room(conn, room)
    return room


def room_sides(room: Room, deck: Deck):
    """(player_id, RoomPlayer, order, impact) for every seat, in join order -- the raw
    material for `game.season.Side`. A drafting seat's `RoomPlayer` is returned as
    stored; a filler seat's is returned with its `.name` overridden to the historical
    squad's own display name (`SeatProgress.historical_name`, set by `replay_room`) --
    the one place that override happens, so it shows up correctly everywhere downstream
    that reads a seat's name: the draft-lobby roster AND the match-phase `Side` naming
    used in scorecards and results alike."""
    if room.game != "draft":
        from web import room_auction
        return room_auction.room_sides(room, deck)
    replay = replay_room(room, deck)
    out = []
    for pid, p in room.players.items():
        seat = replay.seats[pid]
        display = RoomPlayer(p.player_id, seat.historical_name, p.is_cpu) \
            if seat.historical_name else p
        out.append((pid, display, list(seat.order), seat.impact))
    return out


# --- scheduling, presence and the host [A361] ----------------------------------------------

def _bump(conn, code: str, sets: str, params: tuple) -> int:
    """One statement that changes a room and moves its `version` (A119), so every page
    applies the change; returns the new version."""
    row = conn.execute(f"update rooms set {sets}, version = version + 1 where code = %s "
                       "returning version", params + (code,)).fetchone()
    return row[0]


def set_schedule(conn, code: str, player_id: str, when: float | None) -> Room:
    """The host sets (or clears, with None) when the room is planned to start. The room
    still starts only when somebody presses Start."""
    room = _load_room(conn, code)
    if player_id != room.host_id:
        raise RoomError("only the host can schedule the room")
    if room.status != "lobby":
        raise RoomError("the room has already started")
    if when is not None:
        lead = float(when) - time.time()
        if lead < SCHEDULE_MIN_LEAD_S:
            raise RoomError("choose a time at least a minute from now")
        if lead > SCHEDULE_MAX_DAYS * 86400:
            raise RoomError(f"a room can be scheduled at most {SCHEDULE_MAX_DAYS} days ahead")
    room.version = _bump(conn, code, "scheduled_at = to_timestamp(%s)",
                         (float(when) if when is not None else None,))
    room.scheduled_at = float(when) if when is not None else None
    return room


def _here(room: Room, member: str | None) -> None:
    """[A373] The member polling is here now, whatever their stored `seen_at` says -- their own
    presence is written only after this poll is answered, and a seat back from a minute away
    must not have the lot it came back for closed by its own first poll."""
    # A flag beside the stored age, never the age itself: `note_presence` reads the age to
    # decide whether this poll should write `seen_at`, and must still see the real one.
    if member and member in room.players:
        room.presence[member] = {**(room.presence.get(member) or {}), "here": True}


def is_online(room: Room, member: str | None) -> bool:
    info = room.presence.get(member) if member else None
    return bool(info) and (bool(info.get("here")) or float(info.get("age", 1e9)) <= ONLINE_WINDOW_S)


def is_ready(room: Room, member: str) -> bool:
    return bool((room.presence.get(member) or {}).get("ready"))


def note_presence(conn, room: Room, member: str | None) -> None:
    """A poll from a member marks them here, at most every PRESENCE_EVERY_S. Only a seat or
    a watcher of this room counts; anything else is ignored rather than refused, since a
    poll should never fail over presence."""
    if not member or not (member in room.players or member in room.spectators):
        return
    info = room.presence.get(member)
    if info and float(info.get("age", 1e9)) < PRESENCE_EVERY_S:
        return
    with outside_transaction(conn):
        conn.execute(
            "insert into room_presence (room_code, member) values (%s, %s) "
            "on conflict (room_code, member) do update set seen_at = now()",
            (room.code, member))
    # The answer to this very poll should already count its caller as here.
    room.presence[member] = {"age": 0.0, "ready": bool(info and info.get("ready"))}


def set_ready(conn, code: str, player_id: str, on: bool) -> Room:
    """A seated player marks themselves ready (or not) in the lobby."""
    room = _load_room(conn, code)
    p = room.players.get(player_id)
    if p is None or p.is_cpu:
        raise RoomError("you are not seated in this room")
    if room.status != "lobby":
        raise RoomError("the room has already started")
    conn.execute(
        "insert into room_presence (room_code, member, ready) values (%s, %s, %s) "
        "on conflict (room_code, member) do update set ready = excluded.ready, seen_at = now()",
        (code, player_id, bool(on)))
    room.version = _bump(conn, code, "updated_at = now()", ())
    room.presence[player_id] = {"age": 0.0, "ready": bool(on)}
    return room


def hand_host(conn, code: str, player_id: str, target_id: str) -> Room:
    """The host hands the room to another seated player."""
    room = _load_room(conn, code)
    target_id = resolve_member(room, target_id) or target_id     # [A364] a handle
    if player_id != room.host_id:
        raise RoomError("only the host can hand over the room")
    t = room.players.get(target_id)
    if t is None or t.is_cpu or target_id == player_id:
        raise RoomError("choose another player seated in this room")
    room.version = _bump(conn, code, "host_id = %s", (target_id,))
    room.host_id = target_id
    return room


def host_away(room: Room, now: float | None = None) -> bool:
    """A scheduled room whose time is HOST_GRACE_S past, still in its lobby, whose host has
    not been seen for HOST_AWAY_S: the host has not turned up."""
    now = time.time() if now is None else now
    if (room.status != "lobby" and not in_pre_auction(room)) or room.scheduled_at is None:
        return False
    if now < room.scheduled_at + HOST_GRACE_S:
        return False
    info = room.presence.get(room.host_id)
    return not info or float(info.get("age", 1e9)) > HOST_AWAY_S


def claim_host(conn, code: str, player_id: str) -> Room:
    """A seated player takes over a scheduled room whose host has not turned up."""
    room = _load_room(conn, code)
    p = room.players.get(player_id)
    if p is None or p.is_cpu:
        raise RoomError("you are not seated in this room")
    if player_id == room.host_id:
        raise RoomError("you are already the host")
    if not host_away(room):
        raise RoomError("the host can only be replaced once they are well past the "
                        "scheduled time and away")
    room.version = _bump(conn, code, "host_id = %s", (player_id,))
    room.host_id = player_id
    return room
