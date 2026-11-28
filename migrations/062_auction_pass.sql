-- The Auction Pass [A330]: a third kind of pass, everything premium until 31 December 2026,
-- for the 2027 mini auction on 16 December. Same rules as the Season Pass (it has an end
-- date, so premium_passes_approved_dates_ck already holds it); only the kind check widens.
--
-- The kinds are the code's (`web.premium.PASSES`); tests/test_premium.py reads this
-- constraint back out of the migrations and fails if the two disagree.

alter table premium_passes drop constraint premium_passes_kind_ck;
alter table premium_passes add constraint premium_passes_kind_ck
    check (kind in ('auction', 'season', 'founder'));
