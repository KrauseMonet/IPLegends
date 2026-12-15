"""Player pages, follows, blocks and reports [A344]. Rules in web/social.py.

Everything here depends on who is asking, so every response is `no-store`: a cached player
page could hand one viewer's view (a career card, a rivalry) to another.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from web import accounts, auth, db, social

router = APIRouter()


def _me(request: Request) -> int | None:
    token = request.cookies.get(auth.COOKIE_NAME)
    return auth.verify_session_cookie(token) if token is not None else None


def _signed_in(request: Request, response: Response) -> int:
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    if me is None:
        raise HTTPException(status_code=401, detail="sign in first")
    return me


def _kit(row) -> dict | None:
    return {"name": row[0], "monogram": row[1], "colour": row[2]} if row else None


class LeaderOut(BaseModel):
    name: str
    total: int


class CardOut(BaseModel):
    games_played: int
    titles_won: int
    total_runs: int
    total_wickets: int
    matches_won: int
    solo_titles: int
    friend_titles: int
    top_batters: list[LeaderOut]
    top_bowlers: list[LeaderOut]


class RivalryOut(BaseModel):
    games: int = Field(description="room games both of you saved")
    won: int
    lost: int
    drawn: int
    estimated: int = Field(description="games decided by the title or matches won, because "
                                       "a finishing place was not stored then (before A344)")


class PlayerOut(BaseModel):
    username: str
    kit: dict | None = None
    you: bool = False
    signed_in: bool = False
    you_follow: bool = False
    follows_you: bool = False
    mutual: bool = False
    you_blocked: bool = False
    card: CardOut | None = Field(default=None, description="yours, or a mutual follow's")
    rivalry: RivalryOut | None = Field(default=None, description="a mutual follow only")
    achievements: list[dict] = Field(default_factory=list, description="[A388] yours, or a mutual "
                                     "follow's; never an admin's")


def _achievements(conn, account_id: int) -> list[dict]:
    """[A388] The Hall of Fame's achievements for one player. Admins are kept away from the
    Hall of Fame, so their page shows none."""
    from web import admin, hall_of_fame
    if admin.is_admin(account_id):
        return []
    return hall_of_fame.achievements_of(hall_of_fame.data(conn), account_id)


def _card(conn, account_id: int) -> CardOut:
    s = accounts.profile_stats(conn, account_id)
    return CardOut(
        games_played=s.games_played, titles_won=s.titles_won, total_runs=s.total_runs,
        total_wickets=s.total_wickets, matches_won=s.matches_won, solo_titles=s.solo_titles,
        friend_titles=s.friend_titles,
        top_batters=[LeaderOut(name=b.name, total=b.total) for b in s.top_batters],
        top_bowlers=[LeaderOut(name=b.name, total=b.total) for b in s.top_bowlers])


@router.get("/api/players/{username}", response_model=PlayerOut)
def player(username: str, request: Request, response: Response) -> PlayerOut:
    """Anybody sees the username and kit. A mutual follow also sees the career card and the
    rivalry. Someone this player has blocked gets a 404, the same as a name that does not
    exist, so a block cannot be detected by looking."""
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    with db.connection() as conn:
        found = social.find(conn, username)
        if found is None:
            raise HTTPException(status_code=404, detail="no such player")
        other, name, kit = found
        out = PlayerOut(username=name, kit=_kit(kit), signed_in=me is not None)
        if me is None:
            return out
        if me == other:
            out.you = True
            out.card = _card(conn, other)
            out.achievements = _achievements(conn, other)
            return out
        rel = social.relation(conn, me, other)
        if rel.blocked_you:
            raise HTTPException(status_code=404, detail="no such player")
        out.you_follow, out.follows_you = rel.you_follow, rel.follows_you
        out.mutual, out.you_blocked = rel.mutual, rel.you_blocked
        if rel.mutual:
            out.card = _card(conn, other)
            out.rivalry = RivalryOut(**social.rivalry(conn, me, other))
            out.achievements = _achievements(conn, other)
        return out


def _target(conn, me: int, username: str) -> int:
    found = social.find(conn, username)
    if found is None:
        raise HTTPException(status_code=404, detail="no such player")
    if found[0] != me and social.relation(conn, me, found[0]).blocked_you:
        raise HTTPException(status_code=404, detail="no such player")
    return found[0]


def _act(fn, *args):
    try:
        return fn(*args)
    except social.SocialError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/players/{username}/follow")
def follow(username: str, request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        _act(social.follow, conn, me, _target(conn, me, username))
    return {"ok": True}


@router.delete("/api/players/{username}/follow")
def unfollow(username: str, request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        found = social.find(conn, username)
        if found is not None:
            social.unfollow(conn, me, found[0])
    return {"ok": True}


@router.post("/api/players/{username}/block")
def block(username: str, request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        found = social.find(conn, username)
        if found is None:
            raise HTTPException(status_code=404, detail="no such player")
        _act(social.block, conn, me, found[0])
    return {"ok": True}


@router.delete("/api/players/{username}/block")
def unblock(username: str, request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        found = social.find(conn, username)
        if found is not None:
            social.unblock(conn, me, found[0])
    return {"ok": True}


class ReportIn(BaseModel):
    reason: str
    note: str = Field(default="", max_length=300)


@router.post("/api/players/{username}/report")
def report(username: str, body: ReportIn, request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        found = social.find(conn, username)
        if found is None:
            raise HTTPException(status_code=404, detail="no such player")
        new = _act(social.report, conn, me, found[0], body.reason, body.note)
    return {"ok": True, "already": not new}


@router.get("/api/players")
def search(request: Request, response: Response, q: str = "") -> list[dict]:
    me = _signed_in(request, response)
    with db.connection() as conn:
        return social.search(conn, me, q[:24])


@router.get("/api/me/social")
def my_lists(request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        return social.lists(conn, me)


@router.get("/api/rooms/{code}/people")
def room_people(code: str, request: Request, response: Response) -> dict:
    """[A382] The signed-in players from the room game you just saved, to follow. Empty for
    anyone who did not save a result in it (web/social.py, room_mates)."""
    me = _signed_in(request, response)
    with db.connection() as conn:
        return {"people": social.room_mates(conn, me, code.upper()[:12])}


@router.get("/api/me/following")
def my_following(request: Request, response: Response) -> dict:
    """[A382] Just the usernames you follow, so a public board -- cached for everyone -- can
    put a Follow button on the rows you don't follow without becoming per-viewer itself."""
    me = _signed_in(request, response)
    with db.connection() as conn:
        rows = conn.execute(
            "select a.username from follows f join accounts a on a.account_id = f.followed_id "
            "where f.follower_id = %s order by lower(a.username) limit %s",
            (me, social.LIST_LIMIT)).fetchall()
    return {"following": [u for (u,) in rows]}
