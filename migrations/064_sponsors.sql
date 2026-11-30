-- The sponsor slot on the daily puzzles [A337].
--
-- A booking is one sponsor's run: name, link, logo, colour, one line about them, the button's
-- words, and when it starts and ends. One booking at a time is a rule in web/sponsor.py,
-- not an exclusion constraint here, because that needs the btree_gist extension and this
-- project uses none (Neon). The logo is stored HERE and served from our own address, so a
-- visitor's browser never asks the sponsor's server for anything until they click.
--
-- Counts are per booking, UTC day and page, never per person: a browser reports a view once
-- a day per page (it remembers that itself), and a click is counted by our redirect. No
-- account, device id or address is stored.

create table sponsor_bookings (
    booking_id  bigint generated always as identity primary key,
    name        text not null,
    url         text not null,
    tagline     text not null default '',
    cta         text not null default '',
    colour      text not null default '#c9a227',
    logo        bytea,
    logo_type   text,
    starts_at   timestamptz not null,
    ends_at     timestamptz not null,
    cancelled   boolean not null default false,
    created_by  bigint references accounts (account_id) on delete set null,
    created_at  timestamptz not null default now(),
    constraint sponsor_name_ck check (char_length(name) between 1 and 40 and name !~ '[<>[:cntrl:]]'),
    constraint sponsor_url_ck check (url ~ '^https://[^\s<>"]+$' and char_length(url) <= 300),
    constraint sponsor_tagline_ck check (char_length(tagline) <= 90 and tagline !~ '[<>[:cntrl:]]'),
    constraint sponsor_cta_ck check (char_length(cta) <= 24 and cta !~ '[<>[:cntrl:]]'),
    constraint sponsor_colour_ck check (colour ~ '^#[0-9a-f]{6}$'),
    constraint sponsor_logo_ck check (
        (logo is null and logo_type is null)
        or (logo is not null and octet_length(logo) <= 150000
            and logo_type in ('image/png', 'image/webp', 'image/jpeg'))),
    constraint sponsor_times_ck check (ends_at > starts_at)
);

create index sponsor_bookings_ends_idx on sponsor_bookings (ends_at) where not cancelled;

create table sponsor_counts (
    booking_id  bigint not null references sponsor_bookings on delete cascade,
    day         date not null,
    page        text not null,
    views       integer not null default 0,
    clicks      integer not null default 0,
    primary key (booking_id, day, page),
    constraint sponsor_counts_page_ck check (page in ('puzzles', 'bingo', 'guess', 'common', 'xi', 'trio')),
    constraint sponsor_counts_nonneg_ck check (views >= 0 and clicks >= 0)
);

create table sponsor_enquiries (
    enquiry_id  bigint generated always as identity primary key,
    name        text not null,
    brand       text not null,
    email       text not null,
    website     text not null default '',
    message     text not null default '',
    handled     boolean not null default false,
    created_at  timestamptz not null default now(),
    constraint enquiry_name_ck check (char_length(name) between 1 and 80),
    constraint enquiry_brand_ck check (char_length(brand) between 1 and 80),
    constraint enquiry_email_ck check (char_length(email) between 3 and 200 and email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    constraint enquiry_website_ck check (char_length(website) <= 200),
    constraint enquiry_message_ck check (char_length(message) <= 2000)
);

create index sponsor_enquiries_created_idx on sponsor_enquiries (created_at);

comment on table sponsor_bookings is 'A337: a sponsor''s run on the daily puzzles; one at a time (web/sponsor.py)';
comment on table sponsor_counts is 'A337: views (once per browser per day per page) and clicks, per booking, UTC day and page';
comment on table sponsor_enquiries is 'A337: enquiries from the /sponsor page, read in the admin console';
