-- Predict the Auction [A379]: one prediction card per account per contest, scored once the
-- real auction's results are loaded.
--
-- A contest row holds the two things an admin may change without a deploy: when entries
-- close (`lock_at`) and the real results (`results`, written by `tools.predict_results`
-- from a committed CSV). Scores are never stored: they are derived from the answers and
-- the results whenever the board is read, so loading corrected results re-scores everybody.
--
-- One card per account is the PRIMARY KEY, not a rule in a route. Saving again before the
-- lock replaces the card; the lock itself is checked against the database's own clock in
-- the same statement that writes, so a page whose clock is wrong cannot sneak one in.

create table predict_contests (
    contest_id   text primary key,
    lock_at      timestamptz not null,
    results      jsonb,
    results_at   timestamptz,
    constraint predict_contests_results_ck
        check (results is null or jsonb_typeof(results) = 'object')
);

create table predictions (
    contest_id  text not null references predict_contests (contest_id) on delete cascade,
    account_id  integer not null references accounts (account_id) on delete cascade,
    answers     jsonb not null,
    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now(),
    primary key (contest_id, account_id),
    constraint predictions_answers_ck check (jsonb_typeof(answers) = 'object'),
    constraint predictions_size_ck check (length(answers::text) <= 4000)
);

-- The IPL 2027 auction starts at 11:00 IST on 16 December 2026 (IPL media release of
-- 18 November 2026); entries close half an hour before.
insert into predict_contests (contest_id, lock_at)
values ('ipl2027', '2026-12-16 10:30:00+05:30');
