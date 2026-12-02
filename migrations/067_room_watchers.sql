-- Watching an auction room [A345].
--
-- Ratified by the user 2026-12-03: in a Pro auction room (its host holds a pass, A311) the
-- host may run the auction without playing in it, and anyone with the code may join to
-- watch at any stage, with a name and no account.
--
-- `spectators` maps a watcher's id to the name they gave. A watcher is never a seat and
-- never a row of `room_players`, so nothing keyed to seats (the snake order, franchises,
-- the auction's "every person has passed" rule, saved results) sees one. The host is in
-- here, and not in `room_players`, while hosting without playing.
--
-- Written only by its own one-column statements, never by the room's full save, so a
-- watcher arriving cannot be overwritten by a bid saved a moment later from an older read.
--
-- Checked against the code BEFORE this was applied (the CLAUDE.md standing rule):
-- tests/test_room_schema.py failed with "spectators" until this file existed.

alter table rooms add column spectators jsonb not null default '{}'::jsonb;

comment on column rooms.spectators is
    'Watchers of a Pro auction room (A345): {watcher_id: name}. Includes the host while hosting without a seat. Never a seat; written only by its own one-column statements.';
