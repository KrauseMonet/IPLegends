"""Notifications, phase N1 [A382]: the bell beside a signed-in player's card.

Nothing here is stored per notification. Each item is a row that already exists -- a follow,
or an admin's decision on a pass -- read when the bell asks, so undoing the thing (an
unfollow, a block, which deletes follows both ways, A344) takes its notification with it and
the two can never disagree (A19). What IS stored is when the account last opened its bell
(`accounts.notif_seen_at`, migration 074): anything newer is unread.

Kinds:
  follow  someone followed you; "followed you back" when you were following them first,
          which is the moment you can see each other's card and rivalry (A344)
  pass    an admin approved, rejected or ended your pass, or turned one on for you (A305, A338)
  news    the newest announcement (A380). Read by the PAGE from the static feed, never
          here, because the function does not carry the site's static files; stored here
          only as a kind that can be muted, so the mute follows the player between devices.

Only the last WINDOW_DAYS are shown, at most LIMIT items, newest first.
"""

from __future__ import annotations

from web import premium

KINDS = ("follow", "pass", "news")
WINDOW_DAYS = 30
LIMIT = 30


class NotificationError(ValueError):
    """A request the player should see refused, never a 500."""


def _since(seen):
    return "greatest(coalesce({seen}, '-infinity'::timestamptz), now() - make_interval(days => %(days)s))".format(seen=seen)


def status(conn, account_id: int) -> tuple[int, list[str]]:
    """(unread count, muted kinds), in one statement. The count leaves out muted kinds and
    stops at LIMIT, since the bell never shows more than that."""
    row = conn.execute(
        f"""
        select least(%(limit)s,
                 case when 'follow' = any(a.notif_off) then 0 else
                   (select count(*) from follows f
                     where f.followed_id = a.account_id
                       and f.created_at > {_since('a.notif_seen_at')}) end
               + case when 'pass' = any(a.notif_off) then 0 else
                   (select count(*) from premium_passes p
                     where p.account_id = a.account_id
                       and p.status in ('approved', 'rejected', 'revoked')
                       and p.decided_at > {_since('a.notif_seen_at')}) end),
               a.notif_off
          from accounts a where a.account_id = %(me)s
        """, {"me": account_id, "days": WINDOW_DAYS, "limit": LIMIT}).fetchone()
    if row is None:
        return 0, []
    return int(row[0]), list(row[1])


def _kit(name, monogram, colour):
    return {"name": name, "monogram": monogram, "colour": colour} if name is not None else None


def _pass_text(kind: str, status_: str, granted: bool) -> str:
    p = premium.PASSES.get(kind)
    name = p.name if p is not None else "pass"
    if status_ == "approved":
        return (f"You've been given a {name}." if granted
                else f"Your payment was confirmed. Your {name} is on.")
    if status_ == "rejected":
        return f"Your {name} payment couldn't be matched, so it wasn't approved."
    return f"Your {name} was ended."


def feed(conn, account_id: int) -> dict:
    """The items the bell lists, newest first, each marked unread or not. Reading this does
    NOT mark anything seen: the page does that with `mark_seen` once the panel is shown,
    so a list fetched and never looked at leaves the badge alone."""
    seen, off = conn.execute(
        "select notif_seen_at, notif_off from accounts where account_id = %s",
        (account_id,)).fetchone() or (None, [])
    items: list[dict] = []
    if "follow" not in off:
        for at, username, kn, km, kc, back, you_follow in conn.execute(
            """
            select f.created_at, a.username, a.kit_name, a.kit_monogram, a.kit_colour,
                   exists(select 1 from follows m where m.follower_id = f.followed_id
                           and m.followed_id = f.follower_id and m.created_at < f.created_at),
                   exists(select 1 from follows m where m.follower_id = f.followed_id
                           and m.followed_id = f.follower_id)
              from follows f join accounts a on a.account_id = f.follower_id
             where f.followed_id = %(me)s
               and f.created_at > now() - make_interval(days => %(days)s)
             order by f.created_at desc limit %(limit)s
            """, {"me": account_id, "days": WINDOW_DAYS, "limit": LIMIT}):
            items.append({
                "kind": "follow", "at": at, "username": username, "kit": _kit(kn, km, kc),
                "back": bool(back), "you_follow": bool(you_follow),
                "text": (f"{username} followed you back. You can now see each other's "
                         "card and your rivalry." if back else f"{username} followed you."),
                "link": f"/u/{username}"})
    if "pass" not in off:
        for at, kind, st, utr in conn.execute(
            """
            select decided_at, kind, status, utr from premium_passes
             where account_id = %(me)s and status in ('approved', 'rejected', 'revoked')
               and decided_at > now() - make_interval(days => %(days)s)
             order by decided_at desc limit %(limit)s
            """, {"me": account_id, "days": WINDOW_DAYS, "limit": LIMIT}):
            items.append({"kind": "pass", "at": at,
                          "text": _pass_text(kind, st, granted=utr is None),
                          "link": "/premium"})
    items.sort(key=lambda i: i["at"], reverse=True)
    items = items[:LIMIT]
    for i in items:
        i["unread"] = seen is None or i["at"] > seen
    return {"items": items, "seen_at": seen, "off": list(off)}


def mark_seen(conn, account_id: int) -> None:
    """Everything up to now is read. The database's clock, like every timestamp compared."""
    conn.execute("update accounts set notif_seen_at = now() where account_id = %s",
                 (account_id,))


def set_muted(conn, account_id: int, kind: str, muted: bool) -> list[str]:
    if kind not in KINDS:
        raise NotificationError("no such kind of notification")
    row = conn.execute(
        """
        update accounts set notif_off = case
                 when %(muted)s then array(select distinct unnest(notif_off || array[%(k)s]::text[]) order by 1)
                 else array_remove(notif_off, %(k)s) end
         where account_id = %(me)s returning notif_off
        """, {"me": account_id, "k": kind, "muted": muted}).fetchone()
    return list(row[0]) if row else []
