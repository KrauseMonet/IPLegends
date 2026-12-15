-- The Hall of Fame: one switch a player can use to keep off it [A388].
--
-- Ratified with the user 2026-12-15. The Hall of Fame (/hall-of-fame) ranks players across
-- the whole site, derived from the results tables every time it is read, so nothing about a
-- ranking is stored. The one thing that cannot be derived is a player's wish not to be on
-- it: this column holds that, and only that.
--
-- Admins are kept off by the environment's admin list (web/admin.py), not by this column,
-- so naming or removing an admin needs no write here.

alter table accounts add column hall_hidden boolean not null default false;

comment on column accounts.hall_hidden is
    'The player asked to be kept off the Hall of Fame [A388]: left out of every board, '
    'every achievement count and the recently-earned list, as an admin is.';
