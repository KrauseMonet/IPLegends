"""Email+password accounts and per-account career stats. Mirrors `web/rooms.py`'s own
shape: plain dataclasses, a `ValueError` subclass for failures the client should see as
a clean 4xx rather than a raw 500, load/query functions that take a bare psycopg
connection and nothing else.

Confirmed with the user directly: email+password only (no OAuth, no magic link), and no
login wall anywhere -- every route here is reached only when a player has actively chosen
to sign in or register, never as a gate in front of ordinary play.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from web import auth
from web.kit import Kit

_USERNAME_RE = re.compile(r"[A-Za-z0-9_]+")


class AccountError(ValueError):
    """A registration/login failure the client should see as a 400/401, never a 500."""


@dataclass(frozen=True)
class Account:
    account_id: int
    username: str
    email: str
    kit: Kit | None = None     # migration 036 [A151] -- read by get_account only
    email_verified: bool = False   # migration 065 [A343]
    # [A343] A short fingerprint of the password hash, carried in the session cookie, so a
    # changed password signs other devices out on their next page load (see GET /api/auth/me).
    fingerprint: str = ""


def validate_username(username: str) -> str:
    """The stripped username, or AccountError. Shared by registration and the admin
    rename, so the two can never disagree about what a legal name is."""
    username = username.strip()
    if not (3 <= len(username) <= 24):
        raise AccountError("username must be 3-24 characters")
    if not _USERNAME_RE.fullmatch(username):
        raise AccountError("username may only contain letters, numbers and underscores")
    return username


def validate_email(email: str) -> str:
    email = email.strip()
    if "@" not in email or len(email) < 3 or len(email) > 254 or any(c.isspace() for c in email):
        raise AccountError("enter a valid email address")
    return email


def password_fingerprint(password_hash: str) -> str:
    """[A343] Twelve hex characters of the hash's hash: changes whenever the password does,
    and reveals nothing usable about it."""
    return hashlib.sha256(password_hash.encode()).hexdigest()[:12]


def validate_password(password: str) -> str:
    if len(password) < 8:
        raise AccountError("password must be at least 8 characters")
    return password


def create_account(conn, username: str, email: str, password: str) -> Account:
    username = validate_username(username)
    email = validate_email(email)
    validate_password(password)

    # Checked in Python, not left to the database's own unique index, so a conflict
    # reads as a clean "that username is already taken" rather than a raw constraint-
    # violation error -- matches web/rooms.py's own style of explicit checks before a
    # write, not exception-driven control flow. The database's own unique indexes
    # (migration 026) remain the real guarantee against a genuine concurrent-registration
    # race; that residual, low-probability case surfaces as an ordinary 500 today, the
    # same as any other unhandled database error elsewhere in this file.
    existing = conn.execute(
        "select username, email from accounts "
        "where lower(username) = lower(%s) or lower(email) = lower(%s)",
        (username, email),
    ).fetchone()
    if existing is not None:
        existing_username, existing_email = existing
        if existing_username.lower() == username.lower():
            raise AccountError("that username is already taken")
        raise AccountError("that email is already registered")

    password_hash = auth.hash_password(password)
    (account_id,) = conn.execute(
        "insert into accounts (username, email, password_hash) values (%s, %s, %s) "
        "returning account_id",
        (username, email, password_hash),
    ).fetchone()
    return Account(account_id=account_id, username=username, email=email,
                   fingerprint=password_fingerprint(password_hash))


def authenticate(conn, identifier: str, password: str) -> Account | None:
    """`identifier` is a username or an email -- the sign-in form doesn't ask which."""
    identifier = identifier.strip()
    row = conn.execute(
        "select account_id, username, email, password_hash, email_verified_at is not null "
        "from accounts where lower(username) = lower(%s) or lower(email) = lower(%s)",
        (identifier, identifier),
    ).fetchone()
    if row is None:
        return None
    account_id, username, email, password_hash, verified = row
    if not auth.verify_password(password, password_hash):
        return None
    return Account(account_id=account_id, username=username, email=email,
                   email_verified=verified, fingerprint=password_fingerprint(password_hash))


def get_account(conn, account_id: int) -> Account | None:
    row = conn.execute(
        "select account_id, username, email, kit_name, kit_monogram, kit_colour,"
        "       email_verified_at is not null, password_hash"
        "  from accounts where account_id = %s",
        (account_id,),
    ).fetchone()
    if row is None:
        return None
    account_id, username, email, name, monogram, colour, verified, password_hash = row
    # Migration 036's CHECK makes the three columns null together, so testing one is
    # testing all three.
    kit = Kit(name, monogram, colour) if name is not None else None
    return Account(account_id, username, email, kit, verified,
                   password_fingerprint(password_hash))


def set_kit(conn, account_id: int, kit: Kit) -> None:
    """The account's team kit [A151]. The caller has already validated it (web/kit.py
    parse_kit); migration 036's CHECKs are the backstop for its shape."""
    conn.execute(
        "update accounts set kit_name = %s, kit_monogram = %s, kit_colour = %s"
        " where account_id = %s",
        (kit.name, kit.monogram, kit.colour, account_id),
    )


@dataclass(frozen=True)
class LeaderRow:
    person_id: str
    name: str
    total: int


@dataclass(frozen=True)
class ProfileStats:
    username: str
    games_played: int
    titles_won: int
    # Career totals across every saved game. `runs`/`wickets` sum the per-player figures
    # 027 already stored; the four below need 028's match record. Each is a plain int with
    # nulls skipped, so a game saved before 028 contributes to the totals it CAN answer
    # (runs, wickets, titles) and silently sits out the ones it cannot.
    total_runs: int
    total_wickets: int
    matches_won: int
    friend_matches_won: int
    solo_titles: int
    friend_titles: int
    top_batters: list[LeaderRow]
    top_bowlers: list[LeaderRow]


def profile_stats(conn, account_id: int) -> ProfileStats:
    """Games played, titles won, and the top 5 batters / top 5 bowlers by total runs/
    wickets across every game this account has saved. Reads only `game_results`/
    `game_result_players` (migration 027) -- nothing here re-simulates anything.

    **Five and five.** It was 5 and 4 from the feature's original request onward, and that
    asymmetry rested on nothing: no cricketing rule, no measurement, and no note anywhere
    in CLAUDE.md or SPEC.md justifying it. The layout argued against it too -- the two
    lists render side by side as Orange Cap and Purple Cap columns, so a four-row column
    beside a five-row one simply looked short. The Purple Cap is no less a season-long
    award than the Orange Cap, and this table aggregates across every saved game rather
    than one XI, so the "a side has more batters than bowlers" rationalisation does not
    apply here either.

    The `is not null` filters matter: a pure bowler who never batted in any saved game
    must never appear in `top_batters` with a manufactured 0 (A23/A71's rule, carried
    into this table by migration 027's own comment)."""
    # ONE round trip for the username and every scalar tally, where this used to take
    # four: `get_account`, a games/titles count, a `totals` aggregate and a `tallies`
    # aggregate -- all filtered by the same `account_id` over the same two tables. Each
    # was a separate query and therefore a separate round trip, and a round trip is what
    # this costs: measured against the real database, one trivial query is 0.52s from here
    # and the whole of `profile_stats` was 1.56s, so the shape was almost entirely
    # latency rather than work.
    #
    # The child-table sums stay a SCALAR SUBQUERY rather than a join, for the reason the
    # old `tallies` comment already gave: joining `game_result_players` would multiply the
    # parent rows and inflate every count beside it. A subquery is evaluated independently,
    # so the two grains cannot contaminate each other.
    row = conn.execute(
        """
        select
            (select username from accounts where account_id = %(id)s),
            count(*),
            count(*) filter (where gr.champion),
            coalesce(sum(gr.matches_won), 0),
            coalesce(sum(gr.matches_won) filter (where gr.source = 'room'), 0),
            count(*) filter (where gr.champion and gr.source = 'solo'),
            count(*) filter (where gr.champion and gr.source = 'room'),
            (select coalesce(sum(sim_bat_runs), 0) from game_result_players grp
              join game_results g2 on g2.game_result_id = grp.game_result_id
             where g2.account_id = %(id)s),
            (select coalesce(sum(sim_bowl_wickets), 0) from game_result_players grp
              join game_results g2 on g2.game_result_id = grp.game_result_id
             where g2.account_id = %(id)s)
        from game_results gr
        where gr.account_id = %(id)s
        """,
        {"id": account_id},
    ).fetchone()

    # `count(*)` over an empty set is 0, not no-row, so `row` is always present -- but the
    # username subquery is NULL when the account does not exist, which is the real test.
    if row is None or row[0] is None:
        raise AccountError(f"no account {account_id!r}")
    username, games_played, titles_won = row[0], row[1], row[2]
    totals, tallies = row[3:7], row[7:9]

    top_batters = [
        LeaderRow(person_id=pid, name=name, total=total)
        for pid, name, total in conn.execute(
            """
            select p.person_id, coalesce(p.display_name, p.primary_name), sum(grp.sim_bat_runs) as total_runs
              from game_result_players grp
              join game_results gr on gr.game_result_id = grp.game_result_id
              join people p on p.person_id = grp.person_id
             where gr.account_id = %s and grp.sim_bat_runs is not null
             group by p.person_id
             order by total_runs desc, 2
             limit 5
            """,
            (account_id,),
        )
    ]

    top_bowlers = [
        LeaderRow(person_id=pid, name=name, total=total)
        for pid, name, total in conn.execute(
            """
            select p.person_id, coalesce(p.display_name, p.primary_name), sum(grp.sim_bowl_wickets) as total_wickets
              from game_result_players grp
              join game_results gr on gr.game_result_id = grp.game_result_id
              join people p on p.person_id = grp.person_id
             where gr.account_id = %s and grp.sim_bowl_wickets is not null
             group by p.person_id
             order by total_wickets desc, 2
             limit 5
            """,
            (account_id,),
        )
    ]

    # One pass for the six career figures. `matches_won` counts EVERY saved game, room and
    # solo alike; `friend_matches_won` narrows to rooms. The two title counts split on
    # `source` rather than on a stored format, because "friend titles" is defined as every
    # room title -- final, cup and league alike -- which is exactly what source='room' says.
    return ProfileStats(
        username=username, games_played=games_played, titles_won=titles_won,
        total_runs=int(tallies[0]), total_wickets=int(tallies[1]),
        matches_won=int(totals[0]), friend_matches_won=int(totals[1]),
        solo_titles=int(totals[2]), friend_titles=int(totals[3]),
        top_batters=top_batters, top_bowlers=top_bowlers,
    )


def save_game_result(conn, account_id: int, source: str, natural_key: str,
                      champion: bool, squad, matches_played=None, matches_won=None,
                      finish: int | None = None) -> bool:
    """True if this call newly saved the game; False if `(account_id, source,
    natural_key)` already existed (idempotent no-op, not an error -- see migration 027's
    own header for why each source's natural_key is what it is).

    One `insert ... on conflict do nothing returning` for the parent row; only if that
    returns a row (i.e. this really is new), ONE multi-row insert for the child rows --
    mirrors `web/rooms.py`'s own `_save_room` batched-insert fix, never one round trip
    per squad member. `squad` is a list of `JourneySquadEntryOut`-shaped objects (solo
    and room both already build these at completion time -- see web/app.py's two save
    routes); a member who neither batted nor bowled contributes no row at all."""
    row = conn.execute(
        """
        insert into game_results
            (account_id, source, natural_key, champion, matches_played, matches_won, finish)
        values (%s, %s, %s, %s, %s, %s, %s)
        on conflict (account_id, source, natural_key) do nothing
        returning game_result_id
        """,
        (account_id, source, natural_key, champion, matches_played, matches_won, finish),
    ).fetchone()
    if row is None:
        return False
    (game_result_id,) = row

    rows = [
        (game_result_id, c.person_id, c.sim_bat_runs, c.sim_bat_balls,
         c.sim_bowl_wickets, c.sim_bowl_runs, c.sim_bowl_balls)
        for c in squad
        if c.sim_bat_runs is not None or c.sim_bowl_wickets is not None
    ]
    if rows:
        values_sql = ", ".join(["(%s, %s, %s, %s, %s, %s, %s)"] * len(rows))
        params = [v for row in rows for v in row]
        conn.execute(
            f"""
            insert into game_result_players
                (game_result_id, person_id, sim_bat_runs, sim_bat_balls,
                 sim_bowl_wickets, sim_bowl_runs, sim_bowl_balls)
            values {values_sql}
            on conflict (game_result_id, person_id) do nothing
            """,
            params,
        )
    return True


@dataclass(frozen=True)
class ProfileHistory:
    solo_games: int
    room_games: int
    recent_games: list[dict]    # newest first: source, champion, matches_played/won, completed_at
    daily_dates: list           # every day this account played, oldest first -- for streaks
    recent_dailies: list[dict]  # newest first: challenge_date, objective_met


RECENT_GAMES = 8
RECENT_DAILIES = 14


def profile_history(conn, account_id: int) -> ProfileHistory:
    """What the profile shows beyond the career totals: games by kind, the last few saved
    games and the daily record. ONE round trip, for A108's reason -- this page's cost was
    almost entirely latency, so a second query costs what a second statement would.

    A saved game records only its kind, whether it was won and its match record, so that is
    all a recent game can say; finishing position and team name were never stored, and
    nothing here invents them."""
    row = conn.execute(
        """
        select
            (select count(*) from game_results
              where account_id = %(id)s and source = 'solo'),
            (select count(*) from game_results
              where account_id = %(id)s and source = 'room'),
            (select coalesce(json_agg(g order by g.completed_at desc), '[]'::json) from (
                select source, champion, matches_played, matches_won, completed_at
                  from game_results where account_id = %(id)s
                 order by completed_at desc limit %(games)s) g),
            (select coalesce(array_agg(challenge_date order by challenge_date), '{}')
               from daily_results where account_id = %(id)s),
            (select coalesce(json_agg(d order by d.challenge_date desc), '[]'::json) from (
                select challenge_date, objective_met
                  from daily_results where account_id = %(id)s
                 order by challenge_date desc limit %(dailies)s) d)
        """,
        {"id": account_id, "games": RECENT_GAMES, "dailies": RECENT_DAILIES},
    ).fetchone()
    return ProfileHistory(solo_games=row[0], room_games=row[1], recent_games=list(row[2]),
                          daily_dates=list(row[3]), recent_dailies=list(row[4]))
