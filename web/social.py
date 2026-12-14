"""Follows, blocks, reports and rivalries [A344].

Ratified with the user 2026-12-01: anyone may follow anyone without asking; two players who
follow EACH OTHER ("mutual") see each other's career card and their head-to-head record from
rooms; a block removes the follow both ways and stops it happening again, and a blocked
player cannot see your player page. Every function takes a bare connection, like
web/accounts.py, and raises SocialError for anything a player should see as a 4xx.
"""

from __future__ import annotations

from dataclasses import dataclass

REPORT_REASONS = {
    "name": "Offensive username",
    "kit": "Offensive team kit",
    "cheating": "Cheating",
    "other": "Something else",
}
SEARCH_LIMIT = 10
LIST_LIMIT = 200


class SocialError(ValueError):
    """A follow, block or report the player should see refused, never a 500."""


@dataclass(frozen=True)
class Relation:
    you_follow: bool
    follows_you: bool
    you_blocked: bool
    blocked_you: bool

    @property
    def mutual(self) -> bool:
        return self.you_follow and self.follows_you


def find(conn, username: str) -> tuple[int, str, tuple | None] | None:
    """(account_id, username, kit row) for a username, case-insensitively, or None."""
    row = conn.execute(
        "select account_id, username, kit_name, kit_monogram, kit_colour from accounts "
        "where lower(username) = lower(%s)", (username.strip(),)).fetchone()
    if row is None:
        return None
    return row[0], row[1], (row[2], row[3], row[4]) if row[2] is not None else None


def relation(conn, me: int, other: int) -> Relation:
    """How `me` and `other` stand, in one round trip."""
    row = conn.execute(
        """
        select exists(select 1 from follows where follower_id = %(me)s and followed_id = %(o)s),
               exists(select 1 from follows where follower_id = %(o)s and followed_id = %(me)s),
               exists(select 1 from blocks where blocker_id = %(me)s and blocked_id = %(o)s),
               exists(select 1 from blocks where blocker_id = %(o)s and blocked_id = %(me)s)
        """, {"me": me, "o": other}).fetchone()
    return Relation(*row)


def follow(conn, me: int, other: int) -> None:
    if me == other:
        raise SocialError("you can't follow yourself")
    rel = relation(conn, me, other)
    if rel.you_blocked:
        raise SocialError("you've blocked this player -- unblock them first")
    if rel.blocked_you:
        # Said plainly rather than faked: a follow that silently does nothing would look broken.
        raise SocialError("you can't follow this player")
    conn.execute("insert into follows (follower_id, followed_id) values (%s, %s) "
                 "on conflict do nothing", (me, other))


def unfollow(conn, me: int, other: int) -> None:
    conn.execute("delete from follows where follower_id = %s and followed_id = %s", (me, other))


def block(conn, me: int, other: int) -> None:
    """Blocks `other`, and removes any follow between the two, in both directions."""
    if me == other:
        raise SocialError("you can't block yourself")
    conn.execute("insert into blocks (blocker_id, blocked_id) values (%s, %s) "
                 "on conflict do nothing", (me, other))
    conn.execute("delete from follows where (follower_id = %s and followed_id = %s) "
                 "or (follower_id = %s and followed_id = %s)", (me, other, other, me))


def unblock(conn, me: int, other: int) -> None:
    """Lifts the block. Follows it removed stay removed."""
    conn.execute("delete from blocks where blocker_id = %s and blocked_id = %s", (me, other))


def following_ids(conn, me: int) -> set[int]:
    return {r[0] for r in conn.execute(
        "select followed_id from follows where follower_id = %s", (me,))}


def _people(rows) -> list[dict]:
    return [{"username": u, "kit": {"name": kn, "monogram": km, "colour": kc}
             if kn is not None else None, "mutual": bool(m)}
            for u, kn, km, kc, m in rows]


def lists(conn, me: int) -> dict:
    """Who `me` follows, who follows them, and who they have blocked, each by username."""
    following = conn.execute(
        """
        select a.username, a.kit_name, a.kit_monogram, a.kit_colour,
               exists(select 1 from follows b where b.follower_id = f.followed_id
                       and b.followed_id = f.follower_id)
          from follows f join accounts a on a.account_id = f.followed_id
         where f.follower_id = %s order by lower(a.username) limit %s
        """, (me, LIST_LIMIT)).fetchall()
    followers = conn.execute(
        """
        select a.username, a.kit_name, a.kit_monogram, a.kit_colour,
               exists(select 1 from follows b where b.follower_id = f.followed_id
                       and b.followed_id = f.follower_id)
          from follows f join accounts a on a.account_id = f.follower_id
         where f.followed_id = %s order by lower(a.username) limit %s
        """, (me, LIST_LIMIT)).fetchall()
    blocked = conn.execute(
        """
        select a.username from blocks b join accounts a on a.account_id = b.blocked_id
         where b.blocker_id = %s order by lower(a.username) limit %s
        """, (me, LIST_LIMIT)).fetchall()
    return {"following": _people(following), "followers": _people(followers),
            "blocked": [u for (u,) in blocked]}


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search(conn, me: int, query: str) -> list[dict]:
    """Players whose username starts with `query`, leaving out yourself and anyone either of
    you has blocked. Usernames are already public on every board, so this shows nothing new."""
    query = query.strip()
    if len(query) < 2:
        return []
    rows = conn.execute(
        """
        select a.username, a.kit_name, a.kit_monogram, a.kit_colour,
               exists(select 1 from follows f where f.follower_id = %(me)s
                       and f.followed_id = a.account_id)
          from accounts a
         where lower(a.username) like lower(%(q)s) escape '\\'
           and a.account_id <> %(me)s
           and not exists(select 1 from blocks b where
                 (b.blocker_id = %(me)s and b.blocked_id = a.account_id)
              or (b.blocker_id = a.account_id and b.blocked_id = %(me)s))
         order by length(a.username), lower(a.username) limit %(n)s
        """, {"me": me, "q": _escape_like(query) + "%", "n": SEARCH_LIMIT}).fetchall()
    return [{"username": u, "kit": {"name": kn, "monogram": km, "colour": kc}
             if kn is not None else None, "you_follow": bool(f)}
            for u, kn, km, kc, f in rows]


def report(conn, me: int, other: int, reason: str, note: str = "") -> bool:
    """Files a report; False if `me` already has one open on this player (the same report)."""
    if reason not in REPORT_REASONS:
        raise SocialError("choose a reason")
    if me == other:
        raise SocialError("you can't report yourself")
    note = " ".join((note or "").split())[:300]
    if any(c in note for c in "<>"):
        raise SocialError("a note can't contain < or >")
    row = conn.execute(
        "insert into player_reports (reporter_id, reported_id, reason, note) "
        "values (%s, %s, %s, %s) on conflict (reporter_id, reported_id) "
        "where handled_at is null do nothing returning report_id",
        (me, other, reason, note)).fetchone()
    return row is not None


# --- rivalries ---------------------------------------------------------------------------

def _game_of(natural_key: str) -> str:
    """A room game's identity without the seat: `code:seed[:runN]`. Two accounts' saves share
    it exactly when they played the same tournament (migration 027's key, A311's run)."""
    parts = natural_key.split(":")
    run = [p for p in parts[3:] if p.startswith("run")]
    return ":".join(parts[:2] + run)


def head_to_head(mine: dict, theirs: dict) -> str:
    """'win', 'loss' or 'draw' for one shared game, from `mine`'s side. Each is a dict with
    finish, champion and matches_won. Finishing place decides when both are known (A344);
    games saved before it fall back to the title, then matches won, equal being a draw."""
    if mine["finish"] is not None and theirs["finish"] is not None:
        a, b = mine["finish"], theirs["finish"]
        return "draw" if a == b else ("win" if a < b else "loss")
    if mine["champion"] != theirs["champion"]:
        return "win" if mine["champion"] else "loss"
    a, b = mine["matches_won"] or 0, theirs["matches_won"] or 0
    return "draw" if a == b else ("win" if a > b else "loss")


def rivalry(conn, me: int, other: int) -> dict:
    """Your record against `other` over every room game you both saved."""
    rows = conn.execute(
        """
        select account_id, natural_key, champion, matches_won, finish, completed_at
          from game_results where source = 'room' and account_id in (%s, %s)
        """, (me, other)).fetchall()
    by = {me: {}, other: {}}
    for acc, key, champ, won, finish, at in rows:
        by[acc][_game_of(key)] = {"champion": champ, "matches_won": won, "finish": finish,
                                  "at": at}
    shared = sorted(set(by[me]) & set(by[other]), key=lambda g: by[me][g]["at"])
    record = {"win": 0, "loss": 0, "draw": 0}
    estimated = 0
    for g in shared:
        record[head_to_head(by[me][g], by[other][g])] += 1
        if by[me][g]["finish"] is None or by[other][g]["finish"] is None:
            estimated += 1
    return {"games": len(shared), "won": record["win"], "lost": record["loss"],
            "drawn": record["draw"], "estimated": estimated}


ROOM_MATES_LIMIT = 9


def room_mates(conn, me: int, code: str) -> list[dict]:
    """[A382] The other signed-in players in the room game you most recently saved under
    this code, each with how you stand, so a finished room can offer to follow them.

    Read from saved results (A102), the one place a room seat meets an account: a seat only
    becomes an account when its player saves. So a player who has not saved yet is not
    listed, and -- the point of the rule -- nobody learns which accounts sat in a room they
    did not play themselves: without your own saved result for it, the list is empty.
    Players either of you has blocked are left out."""
    if not code.isalnum():          # a room code is letters and digits; nothing to escape
        return []
    mine = conn.execute(
        """select natural_key from game_results
            where account_id = %s and source = 'room' and natural_key like %s
            order by completed_at desc limit 1""",
        (me, code + ":%")).fetchone()
    if mine is None:
        return []
    game = _game_of(mine[0])
    seed = game.split(":")[1]
    rows = conn.execute(
        """
        select g.natural_key, a.username, a.kit_name, a.kit_monogram, a.kit_colour,
               exists(select 1 from follows f where f.follower_id = %(me)s and f.followed_id = a.account_id),
               exists(select 1 from follows f where f.follower_id = a.account_id and f.followed_id = %(me)s)
          from game_results g join accounts a on a.account_id = g.account_id
         where g.source = 'room' and g.natural_key like %(like)s and g.account_id <> %(me)s
           and not exists(select 1 from blocks b
                           where (b.blocker_id = %(me)s and b.blocked_id = a.account_id)
                              or (b.blocker_id = a.account_id and b.blocked_id = %(me)s))
         order by lower(a.username)
        """, {"me": me, "like": f"{code}:{seed}:%"}).fetchall()
    out, seen = [], set()
    for key, username, kn, km, kc, you_follow, follows_you in rows:
        if _game_of(key) != game or username in seen:
            continue
        seen.add(username)
        out.append({"username": username,
                    "kit": {"name": kn, "monogram": km, "colour": kc} if kn is not None else None,
                    "you_follow": bool(you_follow), "follows_you": bool(follows_you)})
    return out[:ROOM_MATES_LIMIT]
