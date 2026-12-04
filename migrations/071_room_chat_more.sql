-- Reactions, private messages and trade cards in a room's chat [A365, A366].
--
-- Phase 4 of the friends-room plan (A360 was chat, A361 scheduling, A363 the pre-auction
-- stage, A364 hid seat ids from pages). The user chose "chat polish" and "private messages
-- + trade cards" from the planned extras, 2026-12-04.
--
-- `room_messages.recipient`: a private message's one reader besides its sender (a seat's
-- id, never sent to a page -- A233/A364). NULL for a message to the whole room. Only the
-- sender and the recipient ever fetch it; the host cannot read it either.
--
-- `room_messages.card`: a trade offer posted into the chat, as the facts the card shows
-- (who gives whom for whom or for what). The body still carries the same offer in words,
-- so a page that cannot draw a card still reads the message.
--
-- `room_message_reactions`: one row per (message, member, emoji). Its id comes from
-- room_messages' own sequence so that one number, the room's newest id across both tables,
-- tells a page that anything in the chat changed -- a reaction included, and taking one
-- back too (that re-stamps the row with a fresh id and sets `active` false rather than
-- deleting it, or no page would ever learn it was taken back).
--
-- `room_dm_off`: a member who has turned private messages off in this room.
--
-- Everything cascades with its room, which ages out after a day (A361 keeps a scheduled
-- room a day past its time).

alter table room_messages add column recipient text;
alter table room_messages add column card jsonb;
alter table room_messages add constraint room_messages_private_ck
    check (recipient is null or (kind = 'text' and card is null));

create table room_message_reactions (
    id          bigint not null default nextval('room_messages_id_seq'),
    room_code   text not null references rooms(code) on delete cascade,
    message_id  bigint not null references room_messages(id) on delete cascade,
    member      text not null,
    emoji       text not null check (emoji in ('🔥', '😂', '👏', '😮', '🏏')),
    active      boolean not null default true,
    created_at  timestamptz not null default now(),
    primary key (message_id, member, emoji)
);

create index room_message_reactions_room_idx on room_message_reactions (room_code, id);

create table room_dm_off (
    room_code   text not null references rooms(code) on delete cascade,
    member      text not null,
    primary key (room_code, member)
);

comment on column room_messages.recipient is
    'A366: a private message''s one reader besides its sender. Never sent to a page.';
comment on column room_messages.card is
    'A366: a trade offer posted into the chat, as the facts its card shows.';
comment on table room_message_reactions is
    'A365: reactions; ids from room_messages_id_seq so one number tracks the whole chat.';
comment on table room_dm_off is
    'A366: members who have turned private messages off in a room.';
