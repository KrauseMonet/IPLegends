"""The bell's routes [A382]. Rules in web/notifications.py.

Every response depends on who is asking, so every response is `no-store`. The unread count
reaches pages through GET /api/auth/me (web/app.py), which every page already calls, so the
bell costs no request until it is opened.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from web import auth, db, notifications

router = APIRouter()


def _signed_in(request: Request, response: Response) -> int:
    response.headers["Cache-Control"] = "no-store"
    token = request.cookies.get(auth.COOKIE_NAME)
    me = auth.verify_session_cookie(token) if token is not None else None
    if me is None:
        raise HTTPException(status_code=401, detail="sign in first")
    return me


class NotifKitOut(BaseModel):
    name: str
    monogram: str
    colour: str


class NotifItemOut(BaseModel):
    kind: str
    at: str = Field(description="ISO time the thing happened")
    text: str
    link: str
    unread: bool
    username: str | None = None
    kit: NotifKitOut | None = None
    back: bool = Field(default=False, description="a follow that made you mutual")
    you_follow: bool = Field(default=False, description="you already follow them")


class NotifFeedOut(BaseModel):
    items: list[NotifItemOut]
    off: list[str]


class MuteIn(BaseModel):
    kind: str
    muted: bool


@router.get("/api/notifications", response_model=NotifFeedOut)
def get_notifications(request: Request, response: Response) -> NotifFeedOut:
    me = _signed_in(request, response)
    with db.connection() as conn:
        f = notifications.feed(conn, me)
    return NotifFeedOut(
        items=[NotifItemOut(**{**i, "at": i["at"].isoformat()}) for i in f["items"]],
        off=f["off"])


@router.post("/api/notifications/seen")
def notifications_seen(request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        notifications.mark_seen(conn, me)
    return {"ok": True}


@router.post("/api/notifications/mute")
def notifications_mute(body: MuteIn, request: Request, response: Response) -> dict:
    me = _signed_in(request, response)
    with db.connection() as conn:
        try:
            off = notifications.set_muted(conn, me, body.kind, body.muted)
        except notifications.NotificationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"off": off}
