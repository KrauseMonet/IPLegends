"""The sponsor slot on the daily puzzles [A337]: bookings, counting, enquiries.

A sponsor buys a run of days. While a booking runs, the five daily puzzles and the Puzzles
hub carry "Today's puzzles presented by <sponsor>" under the header and a card on the result
screen; when nobody has booked, the same space says "Your brand here?" and links to
/sponsor. Every rule about a booking lives here; `web/sponsor_routes.py` maps it onto HTTP.

What is decided here, and why:

- **One booking at a time.** Checked in `_overlapping` under a table lock rather than by an
  exclusion constraint, which needs the btree_gist extension (this project uses none).
  Times are half-open, so one booking may end at the instant the next begins.
- **The logo is ours to serve.** It is stored in the table and served from our address, so
  a visitor's browser asks the sponsor's server for nothing until they choose to click.
  Only PNG, WebP and JPEG, recognised by their bytes, never by a name or a declared type;
  SVG is refused because it can carry script.
- **The redirect takes nothing from the request but a booking id and a page name.** It sends
  the visitor to the link stored with the booking, so our address can never be used to send
  people somewhere a stranger chose.
- **Counts, never people.** A view is reported once a day per page by the browser itself
  (which remembers having done it), a click is counted by the redirect, and both land in a
  counter per booking, UTC day and page. Nothing identifies who viewed or clicked. The cost
  is that a script could inflate a view count; the admin report says so rather than
  pretending otherwise.
- **Who may advertise** (no betting, no real-money gaming, no tobacco or alcohol) is a human
  judgement made when a booking is taken, written on /sponsor and in the terms. Nothing
  here pretends a rule in code could decide it.
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import datetime
import hashlib
import re
import urllib.parse

from web import colours

PAGES = ("puzzles", "bingo", "guess", "common", "xi", "trio")

NAME_MAX = 40
TAGLINE_MAX = 90
CTA_MAX = 24
URL_MAX = 300
LOGO_MAX_BYTES = 150_000
DEFAULT_COLOUR = "#c9a227"
BUTTON_DARK = (11, 15, 28)          # #0b0f1c, the darkest text the site uses on a light button

# Enquiries the /sponsor form accepts across everybody in an hour; past it they are dropped
# quietly, so a script filling the form cannot fill the table.
ENQUIRY_HOURLY_CAP = 30

UTM = (("utm_source", "fineleg"), ("utm_medium", "sponsorship"), ("utm_campaign", "fineleg_puzzles"))

_FORBIDDEN = re.compile(r"[<>\x00-\x1f\x7f]")
_URL = re.compile(r'^https://[^\s<>"]+$')
_COLOUR = re.compile(r"^#[0-9a-f]{6}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SponsorError(Exception):
    """A booking or enquiry this module refuses, worded for whoever made it."""


@dataclasses.dataclass(frozen=True)
class Booking:
    booking_id: int
    name: str
    url: str
    tagline: str
    cta: str
    colour: str
    logo_type: str | None
    logo_version: str | None
    starts_at: datetime.datetime
    ends_at: datetime.datetime
    cancelled: bool


_COLUMNS = ("booking_id, name, url, tagline, cta, colour, logo_type, "
            "case when logo is null then null else encode(sha256(logo), 'hex') end, "
            "starts_at, ends_at, cancelled")


def _row(r) -> Booking:
    version = r[7][:10] if r[7] else None
    return Booking(r[0], r[1], r[2], r[3], r[4], r[5], r[6], version, r[8], r[9], r[10])


def utc_day(now: datetime.datetime) -> datetime.date:
    return now.astimezone(datetime.timezone.utc).date()


# --- what a booking may say --------------------------------------------------------------

def _text(value, field: str, limit: int, required: bool = False) -> str:
    value = " ".join(str(value or "").split())
    if required and not value:
        raise SponsorError(f"{field} is needed")
    if len(value) > limit:
        raise SponsorError(f"{field} is at most {limit} characters")
    if _FORBIDDEN.search(value):
        raise SponsorError(f"{field} cannot contain < or >")
    return value


def _when(value, field: str) -> datetime.datetime:
    if isinstance(value, datetime.datetime):
        when = value
    else:
        try:
            when = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise SponsorError(f"{field} must be a date and time") from exc
    if when.tzinfo is None:
        raise SponsorError(f"{field} must say its time zone")
    return when.astimezone(datetime.timezone.utc)


def clean(fields: dict, now: datetime.datetime) -> dict:
    """The booking's fields as they will be stored, or SponsorError."""
    url = str(fields.get("url") or "").strip()
    if not _URL.match(url) or len(url) > URL_MAX:
        raise SponsorError("the link must be a full https:// address")
    colour = str(fields.get("colour") or DEFAULT_COLOUR).strip().lower()
    if not _COLOUR.match(colour):
        raise SponsorError("the colour must look like #c9a227")
    starts = _when(fields.get("starts_at"), "the start")
    ends = _when(fields.get("ends_at"), "the end")
    if ends <= starts:
        raise SponsorError("a booking must end after it starts")
    if ends <= now:
        raise SponsorError("that booking has already ended")
    return {
        "name": _text(fields.get("name"), "the name", NAME_MAX, required=True),
        "url": url,
        "tagline": _text(fields.get("tagline"), "the line about them", TAGLINE_MAX),
        "cta": _text(fields.get("cta"), "the button", CTA_MAX),
        "colour": colour,
        "starts_at": starts,
        "ends_at": ends,
    }


def sniff_logo(data: bytes) -> str:
    """The logo's type, read from its bytes; SponsorError for anything else."""
    if len(data) > LOGO_MAX_BYTES:
        raise SponsorError(f"the logo is over {LOGO_MAX_BYTES // 1000} kB")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise SponsorError("the logo must be a PNG, WebP or JPEG")


def decode_logo(b64: str) -> tuple[bytes, str]:
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SponsorError("the logo could not be read") from exc
    return data, sniff_logo(data)


def redirect_url(url: str, page: str | None) -> str:
    """The sponsor's own link with our tracking tags added, keeping any they already set."""
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    have = {k for k, _ in query}
    tags = list(UTM) + ([("utm_content", page)] if page in PAGES else [])
    query += [(k, v) for k, v in tags if k not in have]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def public(b: Booking) -> dict:
    """What a page is told about the running booking: never its link, which only the
    redirect reads."""
    shades = colours.colours_for_team(colours.hex_rgb(b.colour))
    rgb = colours.hex_rgb(b.colour)
    # The button's own text: whichever of white or near-black reads better on the colour.
    on = "#ffffff" if colours.contrast(rgb, (255, 255, 255)) >= colours.contrast(rgb, BUTTON_DARK) else "#0b0f1c"
    return {
        "id": b.booking_id,
        "name": b.name,
        "tagline": b.tagline,
        "cta": b.cta or f"Visit {b.name}"[:CTA_MAX],
        "colour": b.colour,
        "deep": shades["deep"],
        "ink": shades["ink"],
        "on": on,
        "logo": (f"/api/sponsor/logo/{b.booking_id}?v={b.logo_version}"
                 if b.logo_version else None),
        "ends_at": b.ends_at.isoformat(),
    }


# --- bookings ----------------------------------------------------------------------------

def active(conn, now: datetime.datetime) -> Booking | None:
    r = conn.execute(
        f"select {_COLUMNS} from sponsor_bookings "
        "where not cancelled and starts_at <= %s and ends_at > %s "
        "order by starts_at desc limit 1", (now, now)).fetchone()
    return _row(r) if r else None


def get(conn, booking_id: int) -> Booking | None:
    r = conn.execute(f"select {_COLUMNS} from sponsor_bookings where booking_id = %s",
                     (booking_id,)).fetchone()
    return _row(r) if r else None


def logo(conn, booking_id: int) -> tuple[bytes, str] | None:
    r = conn.execute("select logo, logo_type from sponsor_bookings where booking_id = %s "
                     "and logo is not null", (booking_id,)).fetchone()
    return (bytes(r[0]), r[1]) if r else None


def _overlapping(conn, starts, ends, except_id: int | None):
    conn.execute("lock table sponsor_bookings in share row exclusive mode")
    return conn.execute(
        "select booking_id, name from sponsor_bookings "
        "where not cancelled and booking_id is distinct from %s "
        "and starts_at < %s and ends_at > %s order by starts_at limit 1",
        (except_id, ends, starts)).fetchone()


def _refuse_overlap(conn, f: dict, except_id: int | None) -> None:
    clash = _overlapping(conn, f["starts_at"], f["ends_at"], except_id)
    if clash:
        raise SponsorError(f"that overlaps the booking for {clash[1]}; one sponsor at a time")


def create(conn, actor: int, fields: dict, now: datetime.datetime,
           logo_b64: str | None = None) -> Booking:
    f = clean(fields, now)
    data, kind = decode_logo(logo_b64) if logo_b64 else (None, None)
    _refuse_overlap(conn, f, None)
    (booking_id,), = conn.execute(
        "insert into sponsor_bookings (name, url, tagline, cta, colour, logo, logo_type, "
        "starts_at, ends_at, created_by) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "returning booking_id",
        (f["name"], f["url"], f["tagline"], f["cta"], f["colour"], data, kind,
         f["starts_at"], f["ends_at"], actor)).fetchall()
    _log(actor, "booked", booking_id, f)
    return get(conn, booking_id)


def update(conn, actor: int, booking_id: int, fields: dict, now: datetime.datetime,
           logo_b64: str | None = None, drop_logo: bool = False) -> Booking:
    old = get(conn, booking_id)
    if old is None:
        raise SponsorError("no such booking")
    if old.cancelled:
        raise SponsorError("that booking was cancelled")
    f = clean(fields, now)
    _refuse_overlap(conn, f, booking_id)
    conn.execute(
        "update sponsor_bookings set name = %s, url = %s, tagline = %s, cta = %s, "
        "colour = %s, starts_at = %s, ends_at = %s where booking_id = %s",
        (f["name"], f["url"], f["tagline"], f["cta"], f["colour"],
         f["starts_at"], f["ends_at"], booking_id))
    if logo_b64:
        data, kind = decode_logo(logo_b64)
        conn.execute("update sponsor_bookings set logo = %s, logo_type = %s "
                     "where booking_id = %s", (data, kind, booking_id))
    elif drop_logo:
        conn.execute("update sponsor_bookings set logo = null, logo_type = null "
                     "where booking_id = %s", (booking_id,))
    _log(actor, "changed", booking_id, f)
    return get(conn, booking_id)


def cancel(conn, actor: int, booking_id: int) -> Booking:
    if get(conn, booking_id) is None:
        raise SponsorError("no such booking")
    conn.execute("update sponsor_bookings set cancelled = true where booking_id = %s",
                 (booking_id,))
    _log(actor, "cancelled", booking_id, {})
    return get(conn, booking_id)


def _log(actor: int, action: str, booking_id: int, f: dict) -> None:
    span = f" {f['starts_at']:%Y-%m-%d %H:%M} to {f['ends_at']:%Y-%m-%d %H:%M}" if f else ""
    print(f"[sponsor] account {actor} {action} booking {booking_id}{span}", flush=True)


# --- counting ----------------------------------------------------------------------------

def _bump(conn, booking_id: int, page: str, now: datetime.datetime, column: str) -> None:
    assert column in ("views", "clicks")
    conn.execute(
        f"insert into sponsor_counts (booking_id, day, page, {column}) values (%s, %s, %s, 1) "
        f"on conflict (booking_id, day, page) do update "
        f"set {column} = sponsor_counts.{column} + 1",
        (booking_id, utc_day(now), page))


def count_view(conn, booking_id: int, page: str, now: datetime.datetime) -> bool:
    """A browser saw the running booking on `page` today. Only the booking that is running
    now is counted, so a page left open past the end adds nothing."""
    run = active(conn, now)
    if page not in PAGES or run is None or run.booking_id != booking_id:
        return False
    _bump(conn, booking_id, page, now, "views")
    return True


def click(conn, booking_id: int, page: str | None, now: datetime.datetime) -> str | None:
    """Where the button goes, or None for a booking that does not exist. A click is counted
    only while its booking runs and only from a page the slot is on; a link opened later
    still reaches the sponsor."""
    b = get(conn, booking_id)
    if b is None:
        return None
    run = active(conn, now)
    if page in PAGES and run is not None and run.booking_id == booking_id:
        _bump(conn, booking_id, page, now, "clicks")
    return redirect_url(b.url, page)


# --- the admin's view --------------------------------------------------------------------

def bookings(conn, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        f"select {_COLUMNS}, coalesce(c.views, 0), coalesce(c.clicks, 0) "
        "from sponsor_bookings b left join ("
        "  select booking_id, sum(views) views, sum(clicks) clicks from sponsor_counts "
        "  group by booking_id) c using (booking_id) "
        "order by starts_at desc limit %s", (limit,)).fetchall()
    out = []
    for r in rows:
        b = _row(r[:11])
        out.append({**dataclasses.asdict(b), "views": r[11], "clicks": r[12]})
    return out


def report(conn, booking_id: int) -> dict:
    """Views and clicks by day and page, beside how many people finished a daily puzzle
    each day (signed-in results and signed-out rarity picks; a signed-out Guess the Player
    finish is recorded nowhere, so the figure is a floor)."""
    b = get(conn, booking_id)
    if b is None:
        raise SponsorError("no such booking")
    rows = conn.execute(
        "select day, page, views, clicks from sponsor_counts where booking_id = %s "
        "order by day, page", (booking_id,)).fetchall()
    first, last = utc_day(b.starts_at), utc_day(b.ends_at - datetime.timedelta(microseconds=1))
    finishers = dict(conn.execute(
        "select d, count(distinct v) from ("
        "  select day d, voter v from puzzle_picks where day between %s and %s "
        "  union all select day, 'a:' || account_id from puzzle_results "
        "  where day between %s and %s) x group by d", (first, last, first, last)).fetchall())
    days: dict[datetime.date, dict] = {}
    for day, page, views, clicks in rows:
        d = days.setdefault(day, {"day": day.isoformat(), "views": 0, "clicks": 0, "pages": {}})
        d["views"] += views
        d["clicks"] += clicks
        d["pages"][page] = {"views": views, "clicks": clicks}
    for day, n in finishers.items():
        days.setdefault(day, {"day": day.isoformat(), "views": 0, "clicks": 0, "pages": {}})
    out = sorted(days.values(), key=lambda d: d["day"])
    for d in out:
        d["finishers"] = finishers.get(datetime.date.fromisoformat(d["day"]), 0)
    return {"booking": public(b) | {"url": b.url, "starts_at": b.starts_at.isoformat(),
                                    "cancelled": b.cancelled},
            "days": out,
            "views": sum(d["views"] for d in out), "clicks": sum(d["clicks"] for d in out)}


# --- enquiries ---------------------------------------------------------------------------

def enquire(conn, fields: dict) -> bool:
    """Store an enquiry from /sponsor. False when the hour's cap is reached (dropped, not
    refused, so a script learns nothing)."""
    name = _text(fields.get("name"), "your name", 80, required=True)
    brand = _text(fields.get("brand"), "the brand", 80, required=True)
    email = str(fields.get("email") or "").strip()
    if len(email) > 200 or not _EMAIL.match(email):
        raise SponsorError("that email address does not look right")
    website = str(fields.get("website") or "").strip()[:200]
    message = str(fields.get("message") or "").strip()
    if len(message) > 2000:
        raise SponsorError("the message is at most 2,000 characters")
    stored = conn.execute(
        "insert into sponsor_enquiries (name, brand, email, website, message) "
        "select %s, %s, %s, %s, %s where (select count(*) from sponsor_enquiries "
        "where created_at > now() - interval '1 hour') < %s returning enquiry_id",
        (name, brand, email, website, message, ENQUIRY_HOURLY_CAP)).fetchone()
    return stored is not None


def enquiries(conn, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        "select enquiry_id, name, brand, email, website, message, handled, created_at "
        "from sponsor_enquiries order by handled, created_at desc limit %s", (limit,)).fetchall()
    keys = ("enquiry_id", "name", "brand", "email", "website", "message", "handled", "created_at")
    return [{**dict(zip(keys, r)), "created_at": r[7].isoformat()} for r in rows]


def mark_handled(conn, enquiry_id: int, handled: bool = True) -> None:
    n = conn.execute("update sponsor_enquiries set handled = %s where enquiry_id = %s",
                     (handled, enquiry_id)).rowcount
    if not n:
        raise SponsorError("no such enquiry")
