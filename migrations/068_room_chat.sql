-- Chat inside a room [A360].
--
-- Asked for by the user 2026-12-04, built before scheduled auctions at their direction
-- ("chat first"): a chat in every draft and auction room, for trade talk between strangers
-- in public rooms and for fun during the games.
--
-- A message lives exactly as long as its room: both tables cascade from `rooms`, which
-- ages out after a day (ROOM_TTL_HOURS), so nothing said in a room outlives it.
--
-- `sender` is the seat's or watcher's id, which is the only proof of who somebody is in a
-- room (A233). It is kept to check who may post, to mark a viewer's own messages and to
-- mute a sender, and it is NEVER sent to a page: messages go out with the name and the
-- team colours snapshotted when they were posted. NULL for a line the room itself writes
-- (a mute, a removal).
--
-- `hidden` is the host removing a message: the row stays so the conversation keeps its
-- shape, and pages show that a message was removed rather than what it said.
--
-- `chat_watchers` lets the host turn posting off for people watching (A345); seats can
-- always post unless muted.

create table room_messages (
    id          bigserial primary key,
    room_code   text not null references rooms(code) on delete cascade,
    sender      text,
    name        text not null check (char_length(name) between 1 and 40),
    kind        text not null default 'text' check (kind in ('text', 'system')),
    body        text not null check (char_length(body) between 1 and 280),
    team        text check (team is null or team ~ '^[A-Z0-9]{2,5}$'),
    kit_colour  text check (kit_colour is null or kit_colour ~ '^[a-z_]{2,20}$'),
    is_host     boolean not null default false,
    is_watcher  boolean not null default false,
    hidden      boolean not null default false,
    created_at  timestamptz not null default now(),
    check ((kind = 'system') = (sender is null))
);

create index room_messages_room_idx on room_messages (room_code, id);

create table room_chat_mutes (
    id          bigserial primary key,
    room_code   text not null references rooms(code) on delete cascade,
    sender      text not null,
    name        text not null,
    unique (room_code, sender)
);

alter table rooms add column chat_watchers boolean not null default true;

comment on table room_messages is
    'A360: chat in a room. Cascades with the room. sender is never sent to a page.';
comment on column rooms.chat_watchers is
    'A360: people watching (A345) may post in the chat. Written only by its own statement.';
