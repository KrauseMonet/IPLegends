-- Voice chat in a room [A362].
--
-- Asked for by the user 2026-12-04 after the cost was laid out: voice in draft and auction
-- rooms joined by CODE (never a room listed on the public Join page), for rooms whose host
-- holds a pass -- a Pro room (A311), the user's choice of "host's pass" over "each talker's
-- own pass". Seats only: a computer seat or somebody watching (A345) neither talks nor
-- listens.
--
-- The audio never touches this server: Cloudflare Realtime carries it. This table keeps
-- only who is in each room's call and the Cloudflare ids the server needs to act for them.
--
-- `member` is the seat's id, the only proof of who somebody is in a room (A233), and
-- `session_id`/`mic_mid` are Cloudflare's handles on that seat's call. NONE of the three is
-- ever sent to a page: Cloudflare checks nothing about who may listen to whom, so a page
-- that held another seat's session id could pull that seat's audio from any room. A page
-- names a member by `tag`, a random handle meaningful only to this server.
--
-- A row outlives a seat's time in the call: `session_id` NULL is "not in the call", and the
-- row is kept so a host's mute (`muted`) still holds when the seat comes back. `mic_rev`
-- moves every time the seat starts sending afresh (joining, or being unmuted), so listeners
-- know to pull the new track.
--
-- `rooms.voice_seq` is the call's change counter. The room poll reads it with the room (one
-- column, no extra round trip) and a page fetches the call only when it moves, as chat does
-- with `chat_seq` (A360). It is written only by its own statement, never by the room's full
-- save, and it does not move `rooms.version`: nothing in the game changed.

create table room_voice (
    room_code   text not null references rooms(code) on delete cascade,
    member      text not null,
    tag         text not null check (tag ~ '^[a-z0-9]{10}$'),
    session_id  text,
    mic_mid     text,
    mic_rev     integer not null default 0,
    muted       boolean not null default false,
    joined_at   timestamptz,
    primary key (room_code, member),
    unique (room_code, tag),
    check ((session_id is null) = (joined_at is null))
);

alter table rooms add column voice_seq bigint not null default 0;

comment on table room_voice is
    'A362: who is in a room''s voice call. member, session_id and mic_mid never reach a page.';
comment on column rooms.voice_seq is
    'A362: the voice call''s change counter. Written only by its own statement.';
