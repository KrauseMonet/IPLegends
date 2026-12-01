-- Social, stage S1+S2: follows, blocks, reports, and where a player finished a room game [A344].
--
-- Ratified with the user 2026-12-01: anyone may FOLLOW anyone without asking; following
-- puts someone on your Following tab of the public boards, which reveals nothing those
-- boards do not already show. Two players who follow EACH OTHER see each other's career
-- card and their head-to-head record from rooms. A block removes the follow both ways and
-- stops either following the other again; a blocked player cannot see your player page.
-- No messages: the only text one player shows another is still a username or a kit.
--
-- A follow and a block are both one row keyed on the pair, so following twice or blocking
-- twice is the same as doing it once. Deleting an account deletes its rows (cascade).

create table follows (
    follower_id  integer not null references accounts (account_id) on delete cascade,
    followed_id  integer not null references accounts (account_id) on delete cascade,
    created_at   timestamptz not null default now(),
    primary key (follower_id, followed_id),
    constraint follows_not_self_ck check (follower_id <> followed_id)
);

create index follows_followed_idx on follows (followed_id);

create table blocks (
    blocker_id  integer not null references accounts (account_id) on delete cascade,
    blocked_id  integer not null references accounts (account_id) on delete cascade,
    created_at  timestamptz not null default now(),
    primary key (blocker_id, blocked_id),
    constraint blocks_not_self_ck check (blocker_id <> blocked_id)
);

create index blocks_blocked_idx on blocks (blocked_id);

create table player_reports (
    report_id    bigint generated always as identity primary key,
    reporter_id  integer not null references accounts (account_id) on delete cascade,
    reported_id  integer not null references accounts (account_id) on delete cascade,
    reason       text not null,
    note         text not null default '',
    created_at   timestamptz not null default now(),
    handled_at   timestamptz,
    handled_by   integer references accounts (account_id) on delete set null,
    constraint player_reports_reason_ck check (reason in ('name', 'kit', 'cheating', 'other')),
    constraint player_reports_note_ck check (char_length(note) <= 300 and note !~ '[<>[:cntrl:]]'),
    constraint player_reports_not_self_ck check (reporter_id <> reported_id)
);

-- One open report per reporter and player: reporting the same person again while the first
-- is unhandled is the same report, not a second vote.
create unique index player_reports_open_idx on player_reports (reporter_id, reported_id)
    where handled_at is null;

comment on table player_reports is
    'A player reporting another for an offensive name or kit, cheating, or other [A344]. Read and closed in the admin console; never shown to the reported player.';

-- Where a player finished a room tournament: 1 the champion, 2 the beaten finalist, then the
-- round they went out in, then (league only) their table position. Two players knocked out in
-- the same round share a place. NULL for every game saved before A344, and for solo games;
-- rivalries fall back to the title, then matches won, for those.
alter table game_results add column finish smallint;
alter table game_results add constraint game_results_finish_ck
    check (finish is null or (finish between 1 and 20 and source = 'room'));

comment on column game_results.finish is
    'Room games only, from A344: 1 champion, 2 beaten finalist, then the round of exit, then league table position. NULL before A344.';
