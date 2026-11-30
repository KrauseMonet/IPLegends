-- Email: verification and password reset [A343].
--
-- Mail is sent through Resend (web/mail.py) from hello@fineleg.app. Ratified with the user
-- 2026-11-30: a verified email is REQUIRED to sign in. An account registered before this has
-- email_verified_at NULL and is asked to verify the next time it signs in; nothing is deleted.
--
-- A token is a random secret sent in a link. Only its SHA-256 is stored, so a copy of this
-- table cannot be used to verify or reset anything. A token records the address it was sent
-- to: a verify link only counts while that is still the account's address, so a link sent to
-- a mistyped address stops working the moment the address is corrected.
--
-- The tokens table doubles as the rate limit (how many emails an account was sent in the
-- last hour), so there is no separate counter to keep in step.

alter table accounts add column email_verified_at timestamptz;

comment on column accounts.email_verified_at is
    'When the account proved it owns its email (a verify link, a password reset link, or an admin marking it). NULL: unverified, and signing in is refused until it is set [A343].';

comment on table accounts is
    'Email+password sign-in (web/auth.py, web/accounts.py). Since A343 an account must verify its email before it can sign in, and can reset its password by email (email_tokens). Session identity is a signed cookie (web/auth.py), not a row in this or any other table.';

create table email_tokens (
    token_hash  text primary key,
    account_id  integer not null references accounts (account_id) on delete cascade,
    purpose     text not null,
    email       text not null,
    created_at  timestamptz not null default now(),
    expires_at  timestamptz not null,
    used_at     timestamptz,
    constraint email_tokens_hash_ck check (token_hash ~ '^[0-9a-f]{64}$'),
    constraint email_tokens_purpose_ck check (purpose in ('verify', 'reset')),
    constraint email_tokens_expiry_ck check (expires_at > created_at),
    constraint email_tokens_used_ck check (used_at is null or used_at >= created_at)
);

create index email_tokens_account_idx on email_tokens (account_id, created_at);

comment on table email_tokens is
    'One row per verification or password-reset email sent [A343]. token_hash is the SHA-256 of the secret in the link, never the secret. Also the send rate limit: rows per account in the last hour.';
