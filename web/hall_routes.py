"""The Hall of Fame's routes [A388].

    GET  /api/hall-of-fame?period=all|month      every board's top five, achievements (public)
    GET  /api/hall-of-fame/me?period=all|month   your standing on every board (signed in)
    POST /api/account/hall-hidden {hidden}       keep yourself off it, or come back

The public answer is the same for everybody, so it is cached at the edge; your own standing
depends on who is asking and is never cached.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from web import auth, db
from web import hall_of_fame as hall

router = APIRouter()

Period = Literal["all", "month"]


def _me(request: Request) -> int | None:
    token = request.cookies.get(auth.COOKIE_NAME)
    return auth.verify_session_cookie(token) if token is not None else None


@router.get("/api/hall-of-fame")
def hall_of_fame(response: Response, period: Period = "all") -> dict:
    response.headers["Cache-Control"] = "public, max-age=60, s-maxage=300"
    with db.connection() as conn:
        return hall.public(hall.data(conn), period)


@router.get("/api/hall-of-fame/me")
def my_standing(request: Request, response: Response, period: Period = "all") -> dict:
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    if me is None:
        raise HTTPException(status_code=401, detail="sign in to see where you stand")
    with db.connection() as conn:
        return hall.standing(hall.data(conn), me, period)


class HiddenIn(BaseModel):
    hidden: bool


@router.get("/api/account/hall-hidden")
def get_hidden(request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    if me is None:
        raise HTTPException(status_code=401, detail="sign in first")
    with db.connection() as conn:
        return {"hidden": hall.is_hidden(conn, me)}


@router.post("/api/account/hall-hidden")
def set_hidden(body: HiddenIn, request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    if me is None:
        raise HTTPException(status_code=401, detail="sign in first")
    with db.connection() as conn:
        hall.set_hidden(conn, me, body.hidden)
    return {"hidden": body.hidden}
