"""Predict the Auction over HTTP [A379]. Rules in `game/predict.py`, storage in
`web/predict.py`.

`GET /api/predict` carries the caller's own card, so it is `no-store`. The board is
public once results are loaded; before then it says only how many have entered. Admin
routes answer 404 to anybody else (A154).
"""
from __future__ import annotations

import datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from game import predict as pr
from web import admin as admin_lib
from web import auth, db
from web import predict as store

router = APIRouter()

BOARD_ROWS = 50


def _me(request: Request) -> int | None:
    token = request.cookies.get(auth.COOKIE_NAME)
    return auth.verify_session_cookie(token) if token is not None else None


def _field():
    try:
        return store.field()
    except store.PredictUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _contest(conn) -> store.Contest:
    try:
        return store.contest(conn)
    except store.PredictUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _score_out(s: pr.Score) -> dict:
    return {"points": s.points, "biggest": s.biggest, "record": s.record, "band": s.band,
            "sold": s.sold, "sold_off": s.sold_off, "unsold": s.unsold}


def _results_out(res: pr.Results) -> dict:
    top = res.top_price
    return {"sold": res.sold, "top_price": top,
            "band": pr.band_of(top) if top is not None else None,
            "record": sorted(res.record),
            "biggest": {t: sorted(res.biggest(t)) for t in pr.TEAMS},
            "sales": [{"p": p, "team": t, "lakh": lk} for p, t, lk in res.sales]}


@router.get("/api/predict")
def predict_state(request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    _choices, players, teams, places = _field()
    me = _me(request)
    with db.connection() as conn:
        c = _contest(conn)
        card = store.card_of(conn, me)
        n = store.counted(conn)
        crowd = store.crowd(conn) if c.locked else None
        mine = None
        if c.results is not None and card is not None:
            mine = _score_out(pr.score(card, c.results))
    return {
        "signed_in": me is not None,
        "lock_at": c.lock_at.isoformat(), "now": c.now.isoformat(), "locked": c.locked,
        "results": _results_out(c.results) if c.results is not None else None,
        "entries": n, "min_entries": pr.MIN_ENTRIES, "prizes": pr.PRIZES,
        "prize_on": n > pr.MIN_ENTRIES,
        "players": players, "teams": teams, "places": places,
        "bands": list(pr.BAND_LABELS), "star_reserve": pr.STAR_RESERVE,
        "points": {"biggest": pr.PTS_BIGGEST, "record": pr.PTS_RECORD, "band": pr.PTS_BAND,
                   "sold": pr.PTS_SOLD, "sold_step": pr.SOLD_STEP, "unsold": pr.PTS_UNSOLD,
                   "max": pr.MAX_POINTS},
        "card": card, "score": mine, "crowd": crowd,
    }


class CardIn(BaseModel):
    answers: dict


@router.post("/api/predict")
def predict_save(body: CardIn, request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    if me is None:
        raise HTTPException(status_code=401, detail="sign in to enter")
    choices, _players, _teams, places = _field()
    try:
        card = pr.check(body.answers, choices, places)
    except pr.PredictError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with db.connection() as conn:
        if not store.save(conn, me, card):
            raise HTTPException(status_code=409, detail="predictions have closed")
        n = store.counted(conn)
    return {"card": card, "entries": n}


@router.get("/api/predict/board")
def predict_board(request: Request, response: Response) -> dict:
    """The ranked board, once results are in. No account ids, only usernames."""
    response.headers["Cache-Control"] = "no-store"
    me = _me(request)
    with db.connection() as conn:
        c = _contest(conn)
        if c.results is None:
            return {"ready": False, "entries": store.counted(conn)}
        placed = pr.board(store.entries(conn), c.results)
    n = pr.counted([p.entry for p in placed])

    def row(p: pr.Placed) -> dict:
        return {"rank": p.rank, "name": p.entry.name, "points": p.score.points,
                "sold_off": p.score.sold_off, "prize": p.prize,
                "you": p.entry.account_id == me}

    rows = [row(p) for p in placed[:BOARD_ROWS]]
    mine = next((row(p) for p in placed if p.entry.account_id == me), None)
    return {"ready": True, "entries": n, "prize_on": n > pr.MIN_ENTRIES, "rows": rows,
            "me": mine, "total": len(placed)}


# --- admin -------------------------------------------------------------------------------

def _admin(request: Request, response: Response) -> int:
    me = _me(request)
    if not admin_lib.is_admin(me):
        raise HTTPException(status_code=404, detail="not found")
    response.headers["Cache-Control"] = "no-store"
    return me


@router.get("/api/admin/predict")
def admin_predict(request: Request, response: Response) -> dict:
    """Every entry with its account id, who may win, and -- once results are in -- the
    standings with the winners marked, for the admin to grant the passes by hand (A338)."""
    _admin(request, response)
    with db.connection() as conn:
        c = _contest(conn)
        ents = store.entries(conn)
    out = {"lock_at": c.lock_at.isoformat(), "locked": c.locked,
           "results_at": c.results_at.isoformat() if c.results_at else None,
           "entries": len(ents), "counted": pr.counted(ents),
           "min_entries": pr.MIN_ENTRIES, "prize_on": pr.prize_on(ents)}
    if c.results is None:
        ents.sort(key=lambda e: e.saved)
        out["rows"] = [{"account_id": e.account_id, "name": e.name, "admin": e.admin,
                        "founder": e.founder} for e in ents]
    else:
        out["rows"] = [{"rank": p.rank, "account_id": p.entry.account_id,
                        "name": p.entry.name, "points": p.score.points,
                        "sold_off": p.score.sold_off, "admin": p.entry.admin,
                        "founder": p.entry.founder, "prize": p.prize}
                       for p in pr.board(ents, c.results)]
    return out


class LockIn(BaseModel):
    at: str


@router.post("/api/admin/predict/lock")
def admin_predict_lock(body: LockIn, request: Request, response: Response) -> dict:
    """Move when entries close. An ISO time with a zone, e.g. 2026-12-16T10:30+05:30."""
    actor = _admin(request, response)
    try:
        at = datetime.datetime.fromisoformat(body.at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="a time like 2026-12-16T10:30+05:30") from exc
    if at.tzinfo is None:
        raise HTTPException(status_code=400, detail="give the time zone, e.g. +05:30")
    with db.connection() as conn:
        store.set_lock(conn, at)
    print(f"[predict] account {actor} moved the lock to {at.isoformat()}", flush=True)
    return {"lock_at": at.isoformat()}
