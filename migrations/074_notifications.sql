-- Notifications, phase N1: when an account last opened its bell, and what it has muted [A382].
--
-- No table of notifications. Every N1 notification is a row that already exists with a
-- timestamp -- a follow (follows.created_at, 066) or a decision on a pass
-- (premium_passes.decided_at, 058) -- so web/notifications.py reads those when the bell is
-- asked, and the only thing stored is when this account last looked. Anything newer is
-- unread. A stored copy of each notification would be a second copy of the follow or the
-- decision, which drifts the day one is undone (an unfollow, a block, an account deleted).
--
-- `notif_seen_at` is NULL for an account that has never opened its bell, which counts
-- every item still inside the window as unread: the point of N1 is to tell players about
-- follows that happened before there was anywhere to tell them.
--
-- `notif_off` lists the kinds the player has muted. A muted kind is neither shown nor
-- counted. The list of kinds is held equal to web/notifications.py by a test.

alter table accounts
    add column notif_seen_at timestamptz,
    add column notif_off text[] not null default '{}';

alter table accounts
    add constraint accounts_notif_off_ck
        check (notif_off <@ array['follow', 'pass', 'news']::text[]);

comment on column accounts.notif_seen_at is
    '[A382] When this account last opened its notifications; anything newer is unread. NULL: never opened.';
comment on column accounts.notif_off is
    '[A382] Notification kinds this account has muted (follow, pass, news).';
