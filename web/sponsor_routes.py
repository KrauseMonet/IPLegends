"""The sponsor slot over HTTP [A337]. Every rule lives in `web/sponsor.py`; this module only
maps it onto HTTP.

- `GET /api/sponsor` is what every puzzle page asks: the running booking, or nothing. It is
  edge-cached for a minute, so the pages stay off the database for all but one visitor a
  minute, and a booking that ends shows up to a minute late.
- `POST /api/sponsor/seen` always answers 204, like the failure reports (A180): a counting
  request must never become something a player sees go wrong.
- `GET /go/sponsor/{id}` takes a booking id and a page name and NOTHING else, so our address
  cannot be made to send anybody somewhere a stranger chose.
- Admin routes answer 404 to anybody who is not an admin (A154) and are `no-store`.
"""

from __future__ import annotations

import datetime

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from web import admin as admin_lib
from web import auth, db
from web import sponsor as S

router = APIRouter()


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _admin(request: Request, response: Response) -> int:
    token = request.cookies.get(auth.COOKIE_NAME)
    account_id = auth.verify_session_cookie(token) if token is not None else None
    if not admin_lib.is_admin(account_id):
        raise HTTPException(status_code=404, detail="not found")
    response.headers["Cache-Control"] = "no-store"
    return account_id


def _refused(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except S.SponsorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- what every puzzle page reads --------------------------------------------------------

@router.get("/api/sponsor")
def sponsor_now(response: Response) -> dict:
    with db.connection() as conn, db.outside_transaction(conn):
        run = S.active(conn, _now())
    response.headers["Cache-Control"] = "public, max-age=60, s-maxage=60"
    return {"sponsor": S.public(run) if run else None}


@router.get("/api/sponsor/logo/{booking_id}")
def sponsor_logo(booking_id: int) -> Response:
    with db.connection() as conn, db.outside_transaction(conn):
        found = S.logo(conn, booking_id)
    if found is None:
        raise HTTPException(status_code=404, detail="no logo")
    data, kind = found
    # The URL carries the logo's own hash (`?v=`), so a changed logo is a changed address.
    return Response(content=data, media_type=kind, headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff"})


class SeenIn(BaseModel):
    booking: int
    page: str = Field(max_length=20)


@router.post("/api/sponsor/seen", status_code=204)
def sponsor_seen(body: SeenIn) -> Response:
    try:
        with db.connection() as conn:
            S.count_view(conn, body.booking, body.page, _now())
    except Exception as exc:            # a count must never become an error a player sees
        print(f"[sponsor] view not counted: {exc!r}", flush=True)
    return Response(status_code=204)


@router.get("/go/sponsor/{booking_id}", include_in_schema=False)
def sponsor_go(booking_id: int, request: Request) -> Response:
    page = request.query_params.get("from")
    with db.connection() as conn:
        target = S.click(conn, booking_id, page, _now())
    if target is None:
        raise HTTPException(status_code=404, detail="no such sponsor")
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


class EnquiryIn(BaseModel):
    name: str = Field(max_length=200)
    brand: str = Field(max_length=200)
    email: str = Field(max_length=300)
    website: str = Field(default="", max_length=300)
    message: str = Field(default="", max_length=4000)
    fax: str = Field(default="", max_length=300, description="left empty by people; a bot fills it")


@router.post("/api/sponsor/enquiry", status_code=204)
def sponsor_enquiry(body: EnquiryIn) -> Response:
    if body.fax.strip():
        return Response(status_code=204)          # a bot: say thanks, keep nothing
    with db.connection() as conn:
        _refused(S.enquire, conn, body.model_dump())
    return Response(status_code=204)


# --- the admin console -------------------------------------------------------------------

class BookingIn(BaseModel):
    name: str = Field(max_length=200)
    url: str = Field(max_length=400)
    tagline: str = Field(default="", max_length=200)
    cta: str = Field(default="", max_length=100)
    colour: str = Field(default=S.DEFAULT_COLOUR, max_length=20)
    starts_at: str = Field(max_length=40)
    ends_at: str = Field(max_length=40)
    logo: str | None = Field(default=None, max_length=S.LOGO_MAX_BYTES * 2,
                             description="base64 of a PNG, WebP or JPEG")
    drop_logo: bool = False


def _booking_fields(body: BookingIn) -> dict:
    return body.model_dump(exclude={"logo", "drop_logo"})


def _out(row: dict) -> dict:
    out = dict(row)
    for k in ("starts_at", "ends_at"):
        out[k] = out[k].isoformat()
    return out


@router.get("/api/admin/sponsors")
def admin_sponsors(request: Request, response: Response) -> dict:
    _admin(request, response)
    with db.connection() as conn:
        run = S.active(conn, _now())
        return {"bookings": [_out(b) for b in S.bookings(conn)],
                "running": run.booking_id if run else None,
                "enquiries": S.enquiries(conn)}


@router.post("/api/admin/sponsors")
def admin_book(body: BookingIn, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with db.connection() as conn:
        b = _refused(S.create, conn, actor, _booking_fields(body), _now(), body.logo)
    return {"booking_id": b.booking_id}


@router.post("/api/admin/sponsors/{booking_id}")
def admin_change(booking_id: int, body: BookingIn, request: Request,
                 response: Response) -> dict:
    actor = _admin(request, response)
    with db.connection() as conn:
        _refused(S.update, conn, actor, booking_id, _booking_fields(body), _now(),
                 body.logo, body.drop_logo)
    return {"booking_id": booking_id}


@router.post("/api/admin/sponsors/{booking_id}/cancel")
def admin_cancel(booking_id: int, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with db.connection() as conn:
        _refused(S.cancel, conn, actor, booking_id)
    return {"booking_id": booking_id}


@router.get("/api/admin/sponsors/{booking_id}/report")
def admin_report(booking_id: int, request: Request, response: Response) -> dict:
    _admin(request, response)
    with db.connection() as conn:
        return _refused(S.report, conn, booking_id)


class HandledIn(BaseModel):
    handled: bool = True


@router.post("/api/admin/sponsor-enquiries/{enquiry_id}")
def admin_enquiry(enquiry_id: int, body: HandledIn, request: Request,
                  response: Response) -> dict:
    _admin(request, response)
    with db.connection() as conn:
        _refused(S.mark_handled, conn, enquiry_id, body.handled)
    return {"enquiry_id": enquiry_id}
