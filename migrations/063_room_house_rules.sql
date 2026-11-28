-- House rules for Pro auction rooms, stage A [A331].
--
-- NULL is the standard rules; otherwise a small object of the rules the host changed,
-- keyed and valued from the fixed lists in `web/house_rules.py` (lot clock, time to answer
-- a bid, fill-round and twelve clocks, trades per team, and in a mega auction the number of
-- retentions and Right to Match cards). Set in the lobby by the host of a Pro room, locked
-- when the auction starts, and read by every replay, so a room plays the rules it started
-- with. Checked in code rather than here because the allowed values are game design that
-- will change; a CHECK would be a second copy of the list.

alter table rooms add column rules jsonb;

comment on column rooms.rules is
    'A331: a Pro auction room''s house rules, NULL for the standard ones; see web/house_rules.py';
