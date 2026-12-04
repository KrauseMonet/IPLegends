-- Scheduling a room, and who is here [A361].
--
-- Planned with the user 2026-12-04 and built straight after room chat (A360): a host may
-- set a date and time for the room, people join and choose their franchise before it, and
-- the room still starts only when the host presses Start -- the time is for people to see,
-- not a hard start.
--
-- `scheduled_at` is NULL for a room nobody scheduled. It moves the room's lifetime: a
-- scheduled room is kept until a day after its time rather than a day after it was made,
-- and an open one is not swept as idle until two hours after its time (web/rooms.py).
-- Written only by its own statement, never by the room's full save.
--
-- `room_presence` is one row per member (a seat or a watcher) of a room: when a poll from
-- them last arrived (refreshed at most every 20 seconds, so presence costs one small write
-- per member per 20 seconds) and whether a seat has marked itself ready. `member` is the
-- seat's or watcher's id, the only proof of who someone is in a room (A233); a page gets
-- only online/ready flags against seats it already knows, never a watcher's id. Cascades
-- with the room.

alter table rooms add column scheduled_at timestamptz;

create table room_presence (
    room_code   text not null references rooms(code) on delete cascade,
    member      text not null,
    seen_at     timestamptz not null default now(),
    ready       boolean not null default false,
    primary key (room_code, member)
);

create index rooms_scheduled_idx on rooms (scheduled_at) where scheduled_at is not null;

comment on column rooms.scheduled_at is
    'A361: when the host plans to start; shown to everyone, never enforced. Written by its own statement.';
comment on table room_presence is
    'A361: when each room member last polled, and whether a seat is ready. Cascades with the room.';
