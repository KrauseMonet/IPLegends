"""SPEC 11/1.2. The HTTP surface: a thin, stateless layer over the draft and the engine.

Thin is the requirement, not an aspiration. Every rule this API appears to enforce -- the
overseas cap, the deal-time guarantee, the forward check, five bowling options, a keeper,
eleven eligible batting positions -- is enforced in `etl.feasibility` or `game`, and is
reached from here by calling that code rather than by restating it. Nothing in this module
decides anything about cricket.

It holds no session state. The deck and the state model are read once at boot and never
re-queried, so a request touches the database exactly never (SPEC 11.3).
"""

from __future__ import annotations

import datetime
import os
import pathlib
import re
import sys
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import Literal

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from etl.feasibility import (BOWLERS_IN_TWELVE, OVERSEAS_CAP, REROLL_KINDS, TWELVE_SIZE,
                             XI_SIZE, Card, reads_as_keeper, team_rating)
from game import analysis, auction, auction_report, phase_skill, quiz, records
from game import skills as skill_book
from game.site import SITE_ORIGIN  # [A343] where an emailed link points
from game.__main__ import overseas_status
from game.season import (
    MATCHES_EACH, TEAMS, ImpactPick, JourneyAccumulator, Side, TossElect, tournament_leaders,
)
from game.simulator import load_model
from game.site import SITE_NAME
from web import house_rules  # [A331]
from web import accounts
from web import email_auth, mail  # [A343]
from web import social, social_routes  # [A344]
from web import predict_routes  # [A379]
from web import notifications as notifications_lib, notification_routes  # [A382]
from web import hall_routes  # [A388]
from web import admin as admin_lib
from web.crests import all_crests, crest_url, unambiguous_crest
from web import auction_session
from web import room_auction
from web import room_chat  # [A360]
from web import voice  # [A362]
from web import auth
from web import career_results
from web import bingo_routes
from web import career_routes, ground_routes, puzzle_routes, trio_routes
from web import premium as premium_lib, premium_routes, replay_routes, sponsor_routes
from web import guess_routes
from web import xi_routes
from web import client_failures
from web import daily as daily_lib
from web import db
from web import kit as kit_lib
from web import room_match as room_match_lib
from web import rooms
from tools import snapshot_deck
from web import season_session
from web import session as sess

# Populated at boot. The deck is 3,337 cards and takes a few seconds to build; the state
# model is two stored grids. Both are immutable for the life of the process.
STATE: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Boot from the committed snapshot if there is one, from the database if not. [A107]

    The database path cost a measured 7.3s (connect 1.7 + deck 4.4 + model 1.4) and every
    cold serverless start paid it before answering anything. The snapshot takes ~21ms, and
    with it the whole solo path -- draft, season, analysis, twelve, meta, health -- touches
    no database at all; only rooms and accounts still connect, per request, as they must.

    **The fallback is what makes this safe to ship.** A missing, corrupt, stale-format or
    schema-mismatched snapshot degrades to exactly the old behaviour rather than to a
    broken site, so the worst case here is slow, never wrong. What the fallback CANNOT
    catch is a snapshot that loads perfectly and disagrees with the archive -- that is
    validation check 26's job, and it is the reason the check exists.
    """
    load_dotenv()
    doc = snapshot_deck.read_document()
    if doc is not None:
        try:
            STATE["deck"] = snapshot_deck.deck_from(doc)
            STATE["model"] = snapshot_deck.model_from(doc)
            STATE["unrated"] = snapshot_deck.unrated_from(doc)
            STATE["source"] = "snapshot"
            yield
            STATE.clear()
            return
        except (TypeError, KeyError, ValueError) as exc:
            # A `Card` field added since the snapshot was written lands here, by design:
            # `Card(**fields)` raises rather than building an object quietly missing it.
            print(f"deck snapshot unusable ({exc.__class__.__name__}: {exc}); "
                  "falling back to the database")
            STATE.clear()

    # DIRECT_URL, not DATABASE_URL: this runs once at startup, not per request, so the
    # pooler buys nothing and the unpooled endpoint is the one guaranteed to serve DDL-free
    # reads without PgBouncer in the way.
    with psycopg.connect(os.environ["DIRECT_URL"]) as conn:
        from etl.feasibility import load_deck
        STATE["deck"] = load_deck(conn)
        STATE["model"] = load_model(conn)
        STATE["unrated"] = _load_unrated(conn)
        STATE["source"] = "database"
    yield
    STATE.clear()


def _load_unrated(conn) -> dict[int, list]:
    """Squad members with no rating, per franchise-season, for DISPLAY ONLY.

    A65/A71 rate every squad member today (from full evidence, from a prior, or from
    reputation alone), so this query returns zero rows against the current archive. It
    stays as a defensive net rather than being deleted -- a revised archive could
    reintroduce a squad member with no discipline assignable at all (A27's shape: nothing
    about the appearance suggested a role, so `derive_squads` never gave him a band or a
    usage to rate), and a deal that silently dropped such a man would misrepresent the
    squad. Anyone this returns is carried as a plain dict and never as a `Card`,
    deliberately: a Card is the draft's currency, and one of these entering the deck would
    make an unrated player draftable.
    """
    rows = conn.execute(
        """
        select s.franchise_season_id, coalesce(p.display_name, p.primary_name), s.role, s.batting_band,
               p.is_overseas, s.matches_played,
               max(i.balls) filter (where i.discipline = 'batting'),
               max(i.balls) filter (where i.discipline = 'bowling')
        from squad_members s
        join people p on p.person_id = s.person_id
        left join player_season_impact i
               on i.franchise_season_id = s.franchise_season_id
              and i.person_id = s.person_id
        where not exists (
            select 1 from player_season_rating r
            where r.franchise_season_id = s.franchise_season_id
              and r.person_id = s.person_id)
        group by 1, 2, 3, 4, 5, 6
        order by 2
        """
    ).fetchall()
    out: dict[int, list] = {}
    for fs_id, name, role, band, overseas, matches, faced, bowled in rows:
        bits = [f"{matches} match{'' if matches == 1 else 'es'}"]
        if faced:
            bits.append(f"{faced} faced")
        if bowled:
            bits.append(f"{bowled} bowled")
        out.setdefault(fs_id, []).append({
            "person_id": "", "name": name, "franchise": None, "season_year": None,
            "band": band, "role": role, "kind": "unrated", "rating": None,
            "overseas": overseas, "positions": [],
            "blocked": ", ".join(bits) + " · no batting or bowling role recorded",
        })
    return out


app = FastAPI(title=SITE_NAME, version="0.1.0", lifespan=lifespan)

# [A231] A room page that has waited HEDGE_AFTER_MS for an answer sends the same request
# again through the project's `vercel.app` address, because only a different hostname gets
# the browser a fresh connection past one that Vercel's edge has frozen (common.js has the
# measurements). That makes the request cross-origin, so the API says the site may make it.
# No credentials: a room is identified by the player_id in the request, never by a cookie,
# so nothing here lets one site act as a signed-in player. Local addresses are allowed so
# the same path can be tried on a developer's machine (localhost against 127.0.0.1).
CORS_ORIGIN_REGEX = r"https://fineleg\.app|http://(localhost|127\.0\.0\.1)(:\d+)?"
# How long a browser may reuse its answer to the pre-check before a cross-origin POST, so
# a hedged move pays that extra round trip once a session rather than every time. Browsers
# cap it lower (Chrome at two hours), which is fine.
CORS_MAX_AGE_S = 7200
app.add_middleware(CORSMiddleware, allow_origin_regex=CORS_ORIGIN_REGEX,
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
                   allow_credentials=False, max_age=CORS_MAX_AGE_S)
app.include_router(bingo_routes.router)
app.include_router(ground_routes.router)
app.include_router(puzzle_routes.router)
app.include_router(guess_routes.router)
app.include_router(xi_routes.router)
app.include_router(trio_routes.router)
app.include_router(career_routes.router)
app.include_router(premium_routes.router)
app.include_router(replay_routes.router)
app.include_router(sponsor_routes.router)
app.include_router(social_routes.router)  # [A344]
app.include_router(predict_routes.router)  # [A379]
app.include_router(notification_routes.router)  # [A382]
app.include_router(hall_routes.router)  # [A388]

STATIC = pathlib.Path(__file__).parent / "static"
class _CachedStatic(StaticFiles):
    """StaticFiles with a Cache-Control, which it does not set on its own.

    Without one every asset revalidates on EVERY page load. The 304s are cheap in bytes and
    not at all cheap in time: this is a multi-page app, so each navigation re-requests the
    whole set -- stylesheet, four or five scripts, the fonts, the ground -- and each one
    costs a round trip before the page can paint. Diagnosed from exactly that, not guessed.

    Two tiers, split on how the file changes. Fonts and images are content that only ever
    changes by being replaced under a new name, so they get a year and `immutable` (which
    also tells the browser not to revalidate even on a manual reload). CSS and JS change on
    every deploy and are NOT content-hashed here, so a year would strand people on old code;
    five minutes removes the per-navigation round trip while keeping a deploy visible about
    as fast as anyone notices.
    """

    IMMUTABLE = (".woff2", ".woff", ".ttf", ".jpg", ".jpeg", ".png", ".webp", ".svg", ".ico")

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        lowered = path.lower()
        if lowered.endswith(self.IMMUTABLE):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif lowered.endswith((".css", ".js")):
            response.headers["Cache-Control"] = "public, max-age=300"
        return response


app.mount("/static", _CachedStatic(directory=STATIC), name="static")


# A request that can't get the database (a dead/very slow connect) or can't get a row
# lock it needs (genuinely stuck behind another request against the same room, past
# `_db`'s own `lock_timeout`) used to just hang until whatever the hosting platform's
# own request timeout eventually killed it -- diagnosed as the cause of drafts
# intermittently freezing on a pick, with no error shown and the button stuck. Both
# bounds are real now (`_db`, originally room-only, now also used by the accounts/auth
# routes); these two handlers are what turns hitting one into a fast, clean 503 the
# client can show and retry from, instead of a raw 500 or a silent hang. `retry_after`
# is a plain hint, not enforced -- the client-side timeout and retry are what actually
# act on it (web/static/common.js's `api()`).
@app.exception_handler(psycopg.errors.LockNotAvailable)
def _lock_not_available(_request, _exc) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "This room is busy right now -- try again in a moment."},
        headers={"Retry-After": "2"},
    )


@app.exception_handler(psycopg.OperationalError)
def _db_unavailable(_request, _exc) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Couldn't reach the database right now -- try again in a moment."},
        headers={"Retry-After": "3"},
    )


# [A180] A slow request or a server error, logged with its path and duration. Vercel
# keeps function logs for about an hour, so this is for watching a live session (`vercel
# logs`); the durable record of what PLAYERS saw is client_failure_reports. Two seconds
# is several times a normal request from India, so only the requests that matter print.
SLOW_REQUEST_MS = 2000


@app.middleware("http")
async def _log_slow_requests(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    ms = (time.monotonic() - started) * 1000
    if request.url.path.startswith("/api/") and (ms > SLOW_REQUEST_MS
                                                 or response.status_code >= 500):
        print(f"[slow] {request.method} {request.url.path} {response.status_code} "
              f"{ms:.0f} ms", flush=True)
    return response


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    """Home only -- the draft, season and room screens are their own pages/routes
    below, each a static file with no build step, reading `/api/meta` for the shape
    rather than embedding a copy of it (A19)."""
    return FileResponse(STATIC / "index.html")


@app.get("/draft", include_in_schema=False)
def draft_page() -> FileResponse:
    """State lives in the URL hash alone (a draft state, optionally `?mode=memory`
    folded into the hash) -- this route always serves the same file; the client reads
    the hash itself to resume or bounce back home if there's nothing to resume."""
    return FileResponse(STATIC / "draft.html")


@app.get("/auction", include_in_schema=False)
def auction_page() -> FileResponse:
    """[A136] The auction's state lives in the hash, exactly like /draft."""
    return FileResponse(STATIC / "auction.html")


@app.get("/season", include_in_schema=False)
def season_page() -> FileResponse:
    """`?enter=` (whole/groupstage/reveal) is a one-time navigation instruction read
    once at boot and then stripped from the URL; the season's own state lives in the
    hash alone from then on, exactly like /draft."""
    return FileResponse(STATIC / "season.html")


@app.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    """Served from the ROOT, never from /static, and that is a requirement rather than a
    preference: a service worker's scope is its own directory, so one served from /static
    could only ever control /static and would never see a page request at all.

    `no-cache` because a worker that cannot be replaced is the worst kind of bug to ship --
    it would keep serving its own old rules to returning visitors indefinitely."""
    return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest() -> FileResponse:
    return FileResponse(STATIC / "manifest.webmanifest",
                        media_type="application/manifest+json")


@app.get("/ads.txt", include_in_schema=False)
def ads_txt() -> FileResponse:
    """[A237] AdSense looks for this at the ROOT of the domain; plain text, no redirect."""
    return FileResponse(STATIC / "ads.txt", media_type="text/plain")


@app.get("/offline.html", include_in_schema=False)
def offline_page() -> FileResponse:
    """Only ever reached through the worker's own fallback -- but it has to be fetchable at
    this path for the worker to precache it in the first place."""
    return FileResponse(STATIC / "offline.html")


@app.get("/daily", include_in_schema=False)
def daily_page() -> FileResponse:
    """The page only. Whether this visitor may PLAY is decided by `/api/daily`, which 401s
    a signed-out caller -- the page renders its own sign-in gate off that rather than the
    route guessing at identity it would have to read a cookie to know."""
    return FileResponse(STATIC / "daily.html")


@app.get("/rooms", include_in_schema=False)
def rooms_page() -> FileResponse:
    """Create/join only -- a successful create or join saves {code, player_id} to
    localStorage and navigates to /rooms/{code}, which is the live room itself. An
    optional `?code=` (room.html's own redirect target when a session can't be
    resumed) pre-fills the join tab client-side."""
    return FileResponse(STATIC / "rooms.html")


@app.get("/rooms/{code}", include_in_schema=False)
def room_page(code: str) -> FileResponse:
    """`code` is accepted only so the route matches at all -- the same bare-FileResponse
    convention as every other page route. All real state is read client-side:
    the URL's own code, a localStorage session, and the room's live poll. No overlap
    with /rooms above -- the two never share a segment count, unlike the existing
    /api/rooms/open vs /api/rooms/{code} pair, which needs declaration order for
    exactly that reason."""
    return FileResponse(STATIC / "room.html")


@app.get("/profile", include_in_schema=False)
def profile_page() -> FileResponse:
    """Bare `FileResponse`, same pattern as every other page route -- the account check
    is entirely client-side (profile.js's own boot reads GET /api/auth/me and redirects
    home if logged out), not enforced here. This route itself needs no `code`-style path
    parameter, unlike /rooms/{code}, since a profile is always "mine", read from the
    cookie, never named in the URL."""
    return FileResponse(STATIC / "profile.html")


@app.get("/hall", include_in_schema=False)
def hall_page() -> FileResponse:
    """Every saved career ("Your careers"; the site-wide Hall of Fame is /hall-of-fame,
    A388). Client-side sign-in check, as /profile."""
    return FileResponse(STATIC / "hall.html")


@app.get("/hall-of-fame", include_in_schema=False)
def hall_of_fame_page() -> FileResponse:
    """[A388] The site-wide Hall of Fame: hall_of_fame.js reads /api/hall-of-fame."""
    return FileResponse(STATIC / "hall-of-fame.html")


@app.get("/u/{username}", include_in_schema=False)
def player_page(username: str) -> FileResponse:
    """[A344] A player's page; user.js reads the name from the path and asks /api/players."""
    return FileResponse(STATIC / "user.html")


@app.get("/verify", include_in_schema=False)
@app.get("/reset", include_in_schema=False)
def account_email_page() -> FileResponse:
    """[A343] Where an emailed link lands; account.js reads the secret from the #fragment."""
    return FileResponse(STATIC / "account.html")


@app.get("/premium", include_in_schema=False)
def premium_page() -> FileResponse:
    """[A305] The passes and how to pay. Static; the offer and your orders come from
    /api/premium."""
    return FileResponse(STATIC / "premium.html")


@app.get("/past-puzzles", include_in_schema=False)
def past_puzzles_page() -> FileResponse:
    """[A339] Every daily puzzle so far, by number. Static; the days come from
    /api/puzzles/archive."""
    return FileResponse(STATIC / "past-puzzles.html")


@app.get("/sponsor", include_in_schema=False)
def sponsor_page() -> FileResponse:
    """[A337] What a sponsor gets, who we refuse, and the enquiry form. Static."""
    return FileResponse(STATIC / "sponsor.html")


@app.get("/admin", include_in_schema=False)
def admin_page() -> FileResponse:
    """Served to anybody, like every page: the page itself holds nothing. Every figure on
    it comes from /api/admin/*, which answers 404 to anyone who is not an admin [A154]."""
    return FileResponse(STATIC / "admin.html")


@app.get("/records", include_in_schema=False)
def records_page() -> FileResponse:
    return FileResponse(STATIC / "records.html")


@app.get("/flashback", include_in_schema=False)
def flashback_page() -> FileResponse:
    return FileResponse(STATIC / "flashback.html")


@app.get("/puzzles", include_in_schema=False)
def puzzles_page() -> FileResponse:
    return FileResponse(STATIC / "puzzles.html")


@app.get("/bingo", include_in_schema=False)
def bingo_page() -> FileResponse:
    return FileResponse(STATIC / "bingo.html")


@app.get("/common", include_in_schema=False)
def common_page() -> FileResponse:
    return FileResponse(STATIC / "commonground.html")


@app.get("/trio", include_in_schema=False)
def trio_page() -> FileResponse:
    return FileResponse(STATIC / "trio.html")


@app.get("/career", include_in_schema=False)
def career_page() -> FileResponse:
    return FileResponse(STATIC / "career.html")


@app.get("/chain", include_in_schema=False)
def chain_page() -> RedirectResponse:
    """Teammate Chain became Common Ground (A188); an old shared link still lands somewhere."""
    return RedirectResponse("/common", status_code=308)


@app.get("/xi", include_in_schema=False)
def xi_page() -> FileResponse:
    return FileResponse(STATIC / "xi.html")


@app.get("/guess", include_in_schema=False)
def guess_page() -> FileResponse:
    return FileResponse(STATIC / "guess.html")


@app.get("/about", include_in_schema=False)
def about_page() -> FileResponse:
    return FileResponse(STATIC / "about.html")


@app.get("/contact", include_in_schema=False)
def contact_page() -> FileResponse:
    return FileResponse(STATIC / "contact.html")


# The written record and the guides: plain pages a reader (and a crawler) can read without
# running the game. `tools.build_history` writes the seasons and teams; the guides are by hand.
@app.get("/seasons", include_in_schema=False)
def seasons_page() -> FileResponse:
    return FileResponse(STATIC / "seasons.html")


@app.get("/seasons/{year}", include_in_schema=False)
def season_history_page(year: int) -> FileResponse:
    return _subpage("seasons", str(year))


@app.get("/teams", include_in_schema=False)
def teams_page() -> FileResponse:
    return FileResponse(STATIC / "teams.html")


@app.get("/teams/{slug}", include_in_schema=False)
def team_history_page(slug: str) -> FileResponse:
    return _subpage("teams", slug)


# [A315] The Almanack: `tools.build_almanack` writes the front page, the index and a page
# per player.
@app.get("/almanack", include_in_schema=False)
def almanack_page() -> FileResponse:
    return FileResponse(STATIC / "almanack.html")


@app.get("/almanack/players", include_in_schema=False)
def almanack_players_page() -> FileResponse:
    return FileResponse(STATIC / "almanack" / "players.html")


@app.get("/almanack/players/{slug}", include_in_schema=False)
def almanack_player_page(slug: str) -> FileResponse:
    return _subpage("almanack/players", slug)


# [A316] the record book, head to head and the grounds.
@app.get("/almanack/{name}", include_in_schema=False)
def almanack_section_page(name: str) -> FileResponse:
    if name not in ("records", "grounds", "head-to-head", "auctions", "replay", "compare", "explorer", "charts"):
        raise HTTPException(404, "no such page")
    return _subpage("almanack", name)


@app.get("/almanack/auctions/{year}", include_in_schema=False)
def almanack_auction_page(year: int) -> FileResponse:
    return _subpage("almanack/auctions", str(year))


@app.get("/almanack/grounds/{slug}", include_in_schema=False)
def almanack_ground_page(slug: str) -> FileResponse:
    return _subpage("almanack/grounds", slug)


@app.get("/guides", include_in_schema=False)
def guides_page() -> FileResponse:
    return FileResponse(STATIC / "guides.html")


@app.get("/guides/{slug}", include_in_schema=False)
def guide_page(slug: str) -> FileResponse:
    return _subpage("guides", slug)


# [A324] The IPL 2027 auction hub, written by `tools.build_auction_hub` from the mini preset.
@app.get("/ipl-auction-2027/predict", include_in_schema=False)
def predict_page() -> FileResponse:
    """[A379] Predict the Auction."""
    return FileResponse(STATIC / "predict.html")


@app.get("/ipl-auction-2027", include_in_schema=False)
def auction_hub_page() -> FileResponse:
    return FileResponse(STATIC / "ipl-auction-2027.html")


@app.get("/ipl-auction-2027/{slug}", include_in_schema=False)
def auction_verdict_page(slug: str) -> FileResponse:
    """[A389] A franchise's auction verdict, or Paul's calls: `tools.build_verdicts`."""
    return _subpage("ipl-auction-2027", slug)


# Articles: analysis written by hand from the site's own data; every figure in them is
# `tools.article_figures`' and `tests/test_articles.py` holds the text to it.
@app.get("/articles", include_in_schema=False)
def articles_page() -> FileResponse:
    return FileResponse(STATIC / "articles.html")


@app.get("/articles/{slug}", include_in_schema=False)
def article_page(slug: str) -> FileResponse:
    return _subpage("articles", slug)


def _subpage(folder: str, name: str) -> FileResponse:
    # A name is a year or a lowercase slug, never a path: nothing outside the folder is served.
    if not re.fullmatch(r"[a-z0-9-]+", name) or not (STATIC / folder / f"{name}.html").is_file():
        raise HTTPException(404, "no such page")
    return FileResponse(STATIC / folder / f"{name}.html")


# [A380] The announcements: written by `tools.build_announcements` from web/announcements/.
@app.get("/announcements", include_in_schema=False)
def announcements_page() -> FileResponse:
    return FileResponse(STATIC / "announcements.html")


@app.get("/announcements/latest.json", include_in_schema=False)
def announcements_latest() -> FileResponse:
    return FileResponse(STATIC / "announcements" / "latest.json", media_type="application/json",
                        headers={"Cache-Control": "public, max-age=300"})


@app.get("/announcements/{slug}", include_in_schema=False)
def announcement_page(slug: str) -> FileResponse:
    return _subpage("announcements", slug)


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml() -> FileResponse:
    return FileResponse(STATIC / "sitemap.xml", media_type="application/xml")


@app.get("/robots.txt", include_in_schema=False)
def robots_txt() -> FileResponse:
    return FileResponse(STATIC / "robots.txt", media_type="text/plain")


@app.get("/faq", include_in_schema=False)
def faq_page() -> FileResponse:
    return FileResponse(STATIC / "faq.html")


@app.get("/terms", include_in_schema=False)
def terms_page() -> FileResponse:
    return FileResponse(STATIC / "terms.html")


@app.get("/privacy", include_in_schema=False)
def privacy_page() -> FileResponse:
    return FileResponse(STATIC / "privacy.html")


# --- wire format ----------------------------------------------------------------------

class SkillOut(BaseModel):
    """[A265] One skill a card shows (A258), lowest tier first: 1 style, 2 special,
    3 elite. Each was checked to show in the engine before it was shown here."""
    key: str
    label: str
    tier: int
    disc: str = Field(description="bat | bowl")
    blurb: str


class CardOut(BaseModel):
    person_id: str
    name: str
    franchise: str | None
    season_year: int | None
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    band: str | None
    role: str | None
    kind: str = Field(description="batter | bowler | allrounder | keeper | unrated")
    keeper_eligible: bool = Field(
        description="A77: counts toward the squad's keeper requirement -- true if "
                    "`role` is 'keeper' this season, OR he kept in some OTHER season "
                    "of his own career. Independent of `kind`/`role`, which always "
                    "reflect THIS season alone.")
    rating: int | None = Field(description="A58/A60/A267's integer 72-99 card rating")
    has_bowl: bool = Field(default=False, description="counts as one of a twelve's five "
                           "bowling options -- the predicate order_errors itself uses")
    overseas: bool | None = Field(description="null means unknown, never domestic (A23)")
    positions: list[int] = Field(
        default_factory=list,
        description="batting numbers this player is eligible for (A72); "
                    "empty only for the defensive-net 'unrated' case")
    blocked: str | None = Field(default=None, description="why he cannot be taken")
    bat_runs: int | None = Field(default=None, description="null means he never batted this season")
    bat_balls: int | None = None
    bat_strike_rate: float | None = None
    bowl_wickets: int | None = Field(default=None, description="null means he never bowled this season")
    bowl_runs: int | None = None
    bowl_balls: int | None = None
    bowl_economy: float | None = None
    skills: list[SkillOut] = Field(
        default_factory=list,
        description="[A265] what this season earned, as many as its rating or the "
                    "player's career standing opens (A258); empty for most cards")
    status: str | None = Field(default=None, description="[A298] the 2027 mini auction "
                               "only, which shows no ratings: played (2026 figures shown) | "
                               "unsold | new | idle")


class DealOut(BaseModel):
    fs_id: int
    franchise: str | None
    season_year: int | None
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    options: list[CardOut]
    blocked: list[CardOut] = []


class SessionOut(BaseModel):
    state: str
    picks_made: int
    picks_total: int = TWELVE_SIZE
    overseas_taken: int
    overseas_cap: int
    rerolls_used: int
    rerolls_allowed: int
    picks: list[CardOut] = Field(description="drafted so far, in draft order")
    order: list[CardOut | None] = Field(description=f"length {XI_SIZE}, position i+1")
    impact: CardOut | None
    errors: list[str]
    deal: DealOut | None
    squad_complete: bool
    playable: bool = Field(description="squad_complete and every legality rule satisfied")
    # Populated only once squad_complete -- the squad-review screen's own three
    # numbers (etl.feasibility.team_rating), null beforehand rather than a number
    # computed over a still-partial twelve.
    overall_rating: int | None = None
    batting_rating: int | None = None
    bowling_rating: int | None = None


class PickIn(BaseModel):
    index: int = Field(ge=0, description="an index into the deal's options")
    slot: int = Field(ge=1, description="1-11 a batting position, or 12 for Impact")


class RerollIn(BaseModel):
    kind: str = Field(description=f"one of {REROLL_KINDS}: \"team\" for any other "
                                   f"franchise-season, \"season\" for a different year "
                                   f"of the same franchise just dealt")


class RepositionIn(BaseModel):
    from_slot: int = Field(ge=1, description="1-11 a batting position, or 12 for Impact")
    to_slot: int = Field(ge=1, description="1-11 a batting position, or 12 for Impact")


class BatterOut(BaseModel):
    name: str
    runs: int
    balls: int
    out: bool
    faced_any: bool = Field(description="false means he never came in to bat at all")
    strike_rate: float | None = Field(
        default=None, description="null only when faced_any is false")
    is_impact: bool = Field(
        default=False, description="he is playing as this side's Impact Player")
    fours: int = 0
    sixes: int = 0


class BowlerOut(BaseModel):
    name: str
    overs: str
    runs: int
    wickets: int
    economy: float
    is_impact: bool = Field(
        default=False, description="he is playing as this side's Impact Player")
    fours: int = Field(default=0, description="boundaries CONCEDED")
    sixes: int = Field(default=0, description="sixes CONCEDED")


class CreaseOut(BaseModel):
    name: str
    runs: int
    balls: int
    fours: int = 0
    sixes: int = 0


class MilestoneOut(BaseModel):
    kind: str = Field(description="fifty, hundred, hattrick, five_for or three_in_over")
    name: str
    balls: int = Field(description="the innings' legal-ball count on the delivery that "
                                   "reached it, so a reveal can fire it in the right over")
    runs: int
    wickets: int
    faced: int


class OverBatterOut(BaseModel):
    """[A309] One batter's part in ONE over. `pos` indexes the innings' own `batting`
    list, so the name is not sent twenty times; runs are off the bat."""
    pos: int
    runs: int
    balls: int
    fours: int = 0
    sixes: int = 0
    out: bool = False


class OverOut(BaseModel):
    over: int
    bowler: str
    runs: int = Field(description="cumulative innings runs after this over")
    wickets: int = Field(description="cumulative wickets after this over")
    balls: int = Field(description="cumulative balls after this over")
    over_runs: int = Field(description="runs scored THIS over alone")
    over_wickets: int = Field(description="wickets that fell THIS over alone")
    over_fours: int = 0
    over_sixes: int = 0
    striker: CreaseOut | None = Field(
        default=None, description="on strike for the NEXT ball, after the change of ends")
    non_striker: CreaseOut | None = None
    bowler_balls: int = Field(default=0, description="this over's bowler, cumulative")
    bowler_runs: int = 0
    bowler_wickets: int = 0
    batters: list[OverBatterOut] = Field(
        default_factory=list,
        description="[A309] who faced a ball in THIS over and what he made of it, in the "
                    "order they came in; the over's extras are over_runs less their runs")


class InningsOut(BaseModel):
    runs: int
    wickets: int
    overs: str
    extras: int
    fours: int = 0
    sixes: int = 0
    batting: list[BatterOut] = Field(description="in batting order, all eleven")
    bowling: list[BowlerOut] = Field(description="the five who bowled at least one ball")
    commentary: list[str] = Field(
        default_factory=list, description="fall-of-wicket lines, in order")
    over_log: list[OverOut] = Field(
        default_factory=list,
        description="one entry per FULLY completed over, for an over-by-over reveal -- "
                    "a partial final over (all out, or target chased mid-over) has no "
                    "entry; the final scorecard already covers that moment")
    milestones: list[MilestoneOut] = Field(default_factory=list)


class KitOut(BaseModel):
    """A drafted side's team kit [A151]. `colour` is a key into `/api/meta`'s `kits`."""
    name: str
    monogram: str
    colour: str


class KitIn(BaseModel):
    name: str = Field(max_length=200)
    monogram: str = Field(max_length=20)
    colour: str = Field(max_length=40)


def _kit_out(k) -> KitOut | None:
    return None if k is None else KitOut(name=k.name, monogram=k.monogram, colour=k.colour)


class StandingOut(BaseModel):
    pos: int
    name: str
    short: str
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    kit: KitOut | None = Field(default=None, description="a room's drafted side's kit [A151]")
    you: bool
    played: int
    won: int
    lost: int
    tied: int
    points: int
    nrr: float
    # [A153] The IPL table's own For/Against: runs, and the overs they came in, with a
    # side bowled out charged its full twenty -- the same figures NRR is computed from,
    # so the two can never disagree.
    runs_for: int = 0
    overs_for: str = "0.0"
    runs_against: int = 0
    overs_against: str = "0.0"
    form: list[str] = Field(default_factory=list, description="the side's last five "
                            "league results, oldest first: 'W', 'L' or 'T'")


FORM_LENGTH = 5


def _overs(balls: int) -> str:
    return f"{balls // 6}.{balls % 6}"


def _standing_extras(s) -> dict:
    """For/Against off a `game.season.Standing`, in the IPL's runs/overs form."""
    return dict(runs_for=s.runs_for, overs_for=_overs(s.balls_for),
                runs_against=s.runs_against, overs_against=_overs(s.balls_against))


def _form_letter(won: bool | None) -> str:
    return "T" if won is None else ("W" if won else "L")


def _side_form(results, side) -> list[str]:
    """A side's last FORM_LENGTH league results, oldest first, matched by IDENTITY --
    `Side` has no `eq=False`, so two drawn sides that happen to compare equal must never
    share a form line. Each side's own fixtures in the order they were played; the engine
    schedules no global calendar, so this is the only order that means anything."""
    mine = [r for r in results if r.home is side or r.away is side]
    return [_form_letter(None if r.winner is None else r.winner is side)
            for r in mine[-FORM_LENGTH:]]


class CapSideOut(BaseModel):
    """The side an Orange or Purple Cap winner did it for [A153]."""
    team: str
    crest: str | None = None
    kit: KitOut | None = None
    you: bool = False


class SuperOverOut(BaseModel):
    """One super over of a tied match. `first` batted SECOND in the match, which is the
    IPL's own order -- the side that chased opens the super over.

    Kept off `home_innings`/`away_innings` for the same reason `game.season` does: super
    over runs decide the result and count towards nothing else, so anything reading a
    match's innings for a statistic must not be able to reach these by accident."""

    number: int = Field(description="1 for the first, 2 for a repeat, and so on")
    first: str = Field(description="short name of the side batting first")
    second: str
    first_score: str
    second_score: str
    winner: str | None = Field(
        default=None, description="null only if this super over was itself tied, in "
                                   "which case another one follows it")
    first_innings: InningsOut | None = None
    second_innings: InningsOut | None = None


class ResultOut(BaseModel):
    stage: str
    home: str
    away: str
    home_crest: str | None = None
    away_crest: str | None = None
    home_kit: KitOut | None = Field(default=None, description="a room's drafted side's "
                                    "kit [A151]; null for a franchise, and in solo, where "
                                    "the page supplies the player's own")
    away_kit: KitOut | None = None
    home_name: str | None = Field(default=None, description="the side's full name, "
                                  "where `home` is its short form")
    away_name: str | None = None
    home_score: str
    away_score: str
    winner: str | None
    margin: str
    yours: bool
    you_home: bool | None = Field(
        default=None, description="null unless `yours` -- true if the CALLER's own side "
                    "batted/bowled as the home side, so a per-viewer win/loss badge can "
                    "be computed without hardcoding which of home/away is 'you'")
    home_innings: InningsOut | None = Field(
        default=None, description="the scorecard -- null only for a hand-built Result")
    away_innings: InningsOut | None = None
    toss_won_by_you: bool | None = Field(
        default=None, description="null for every match that isn't your own -- there "
                                   "is no toss concept at all for one between two "
                                   "other historical sides")
    toss_elected: str | None = Field(default=None, description="'bat' | 'bowl' | null")
    super_overs: list[SuperOverOut] = Field(
        default_factory=list,
        description="empty unless the match finished level -- then one entry per super "
                    "over played, the decisive one last; `winner`/`margin` above already "
                    "reflect it, so a caller only wanting the result never reads this")


class JourneySquadEntryOut(BaseModel):
    """One drafted player as the journey card shows him: who he actually was that season
    (franchise, season, so the card reads as a real squad rather than a roster of loose
    names) plus what he did in THIS simulated tournament -- distinct from `CardOut`'s
    `bat_runs`/`bowl_wickets`, which are his real archive figures from the one season he
    was drafted out of, not this playthrough. Null means he never batted/bowled in this
    tournament, same convention as `CardOut` (never a manufactured zero)."""

    person_id: str
    name: str
    franchise: str | None
    season_year: int | None
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    kind: str = Field(description="batter | bowler | allrounder | keeper | unrated")
    sim_bat_runs: int | None = None
    sim_bat_balls: int | None = None
    # [A115] Boundaries this tournament. Same null convention as everything else here:
    # None means he never faced a ball, NOT that he faced some and hit no boundary --
    # those are different facts and a zero would collapse them (A23/A71).
    sim_bat_fours: int | None = None
    sim_bat_sixes: int | None = None
    sim_bowl_wickets: int | None = None
    sim_bowl_runs: int | None = None
    sim_bowl_balls: int | None = None
    skills: list[SkillOut] = Field(default_factory=list, description="[A265] as on his card")


class PendingTossOut(BaseModel):
    kind: Literal["toss"] = "toss"
    stage: str
    opponent: str
    opponent_crest: str | None = None


class PendingImpactOut(BaseModel):
    kind: Literal["impact"] = "impact"
    stage: str
    opponent: str
    opponent_crest: str | None = None
    discipline: str = Field(description="'bat' | 'bowl' -- which of YOUR innings this "
                                         "affects (always your SECOND this match)")
    human_bats_first: bool
    first_innings: InningsOut = Field(description="your already-played first innings")
    your_xi: list[CardOut] = Field(
        description="your own drafted eleven, in batting order -- pick a slot (1-11) "
                     "to swap that player out for your Impact Player, or decline")
    your_impact: CardOut | None = Field(default=None, description="your Impact Player")
    suggested_slot: int | None = Field(
        default=None, description="the slot (1-11) declining would bring off -- declining "
                    "hands the call to decide_impact -- or null if it would keep him out")


class SeasonProgressOut(BaseModel):
    state: str
    your_side: str
    your_crest: str | None = Field(
        default=None, description="your franchise's crest in an auction season; null "
                    "for a drafted twelve, which wears the player's own kit instead [A151]")
    table: list[StandingOut] = Field(
        description="empty until the league stage is fully resolved")
    your_results: list[ResultOut] = Field(description="your completed matches so far")
    playoffs: list[ResultOut] = Field(default_factory=list)
    matches_each: int = MATCHES_EACH
    teams: int = TEAMS
    pending: PendingTossOut | PendingImpactOut | None = Field(
        description="the decision awaiting you right now; null once complete")
    complete: bool
    # Populated only once complete -- the journey card's own numbers, folded into the
    # same replay rather than a second simulation. `played`/`won`/`lost`/`tied` are NOT
    # `table`'s row for "you": `journey_stats` adds however far the playoffs took the
    # side, which the fourteen-match league table alone does not count.
    champion: str | None = None
    champion_crest: str | None = None
    you_champion: bool | None = None
    runs: int | None = None
    wickets: int | None = None
    played: int | None = None
    won: int | None = None
    lost: int | None = None
    tied: int | None = None
    top_scorer: str | None = None
    top_scorer_runs: int | None = None
    top_wicket_taker: str | None = None
    top_wicket_taker_wickets: int | None = None
    # Orange/Purple Cap -- the WHOLE field's own leaders, every side that played a
    # ball, not just `top_scorer`/`top_wicket_taker` above which are your own twelve's.
    orange_cap: str | None = None
    orange_cap_runs: int | None = None
    purple_cap: str | None = None
    purple_cap_wickets: int | None = None
    orange_cap_side: CapSideOut | None = None
    purple_cap_side: CapSideOut | None = None
    # [A153] EVERY playoff fixture, not only the ones you played -- `playoffs` above stays
    # yours (the reveal and its scorecards index into it). A side that missed the top four
    # used to get an empty "Playoffs" heading, when the playoffs happened all the same.
    bracket: list[ResultOut] = Field(default_factory=list)
    # The squad-review screen's own overall number, carried through to the journey
    # card (etl.feasibility.team_rating) -- batting/bowling aren't needed again here,
    # only what the user asked the journey card to show.
    overall_rating: int | None = None
    squad: list[JourneySquadEntryOut] | None = Field(
        default=None, description="the final twelve, in batting order then Impact, "
                     "each with this tournament's own simulated figures")


# --- rooms: create/join/lobby/start ------------------------------------------------------

class CreateRoomIn(BaseModel):
    format: str = Field(description="'final' (2 seats), 'cup' (4), or 'league' (10)")
    timer_seconds: int = Field(description="seconds per round: 15, 30, or 45")
    host_name: str = Field(min_length=1, max_length=40)
    draft_mode: str = Field(
        default="stat",
        description="'stat' (rating badges, clickable stats) or 'memory' (neither) -- "
                    "chosen once here by the host, binding on every seat in the room; "
                    "the join flow has no draft_mode of its own")
    is_open: bool = Field(
        default=False,
        description="true lists this room publicly (GET /api/rooms/open) so anyone can "
                    "join without the code; false (default) is code-only, same as every "
                    "room before this field existed")
    game: Literal["draft", "auction", "mega", "mini"] = Field(
        default="draft", description="'auction' plays a live auction [A139]; 'mega' adds "
                                     "retentions and Right to Match [A140]; 'mini' is the "
                                     "2027 mini auction [A301]; league only")
    kit: KitIn | None = Field(default=None, description="the host's kit [A151]; draft "
                              "rooms only, dropped if invalid")
    trades: bool = Field(default=False, description="[A174] auction rooms: open a trade "
                         "window between the people after the fill round. The host may "
                         "change it in the lobby (POST /api/rooms/{code}/trades)")
    legends: bool = Field(default=False, description="[A215] auction rooms: each signed-in "
                          "player may bring a saved career's best season, free in their squad")
    pro: bool = Field(default=False, description="[A311] a Pro room; the creator must be a "
                      "signed-in pass holder")


class JoinRoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    kit: KitIn | None = Field(default=None, description="the kit the player brings from "
                              "their account or browser [A151]; dropped if invalid")


class HostActionIn(BaseModel):
    player_id: str


class KickPlayerIn(BaseModel):
    player_id: str = Field(description="the HOST's own id, for authorisation")
    target_id: str = Field(description="the seat to remove")


class RoomPickIn(BaseModel):
    player_id: str
    index: int = Field(ge=0, description="an index into THIS seat's own current deal")
    slot: int = Field(ge=1, description="1-11 a batting position, or 12 for Impact")
    picks_made: int | None = Field(
        default=None, description="this seat's pick count when the choice was made [A146]")


class RoomNeedsOut(BaseModel):
    """What a drafting seat's twelve has so far against what it must have [A233] --
    solo's legality panel, for a room. Read off the dealer's own running counts
    (`rooms.SeatProgress`), so the panel and the forward check cannot disagree."""
    keeper: bool = Field(description="a wicketkeeper (A77: a career keeper counts) is in")
    bowling: int = Field(description="bowling options picked so far")
    bowling_needed: int = BOWLERS_IN_TWELVE
    overseas: int = Field(description="overseas players picked so far")
    overseas_cap: int = OVERSEAS_CAP


class RoomPlayerOut(BaseModel):
    player_id: str
    name: str
    is_cpu: bool
    franchise: str | None = Field(default=None, description="auction rooms only [A139]")
    kit: KitOut | None = Field(default=None, description="a draft room seat's team kit "
                               "[A151] -- chosen, or the default it wears until then; "
                               "null for filler and auction seats, which have crests")
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    picks_made: int
    done: bool
    deal: DealOut | None = Field(
        default=None,
        description="only ever set for the seat whose turn it currently is; "
                     "`options` is populated only for that seat's own caller -- "
                     "everyone else sees franchise/season_year with options=[]")
    order: list[CardOut | None]
    impact: CardOut | None
    needs: RoomNeedsOut | None = Field(
        default=None, description="[A233] a draft room's drafting seat only; null for "
                                  "historical fillers and auction seats")
    online: bool = Field(default=False, description="[A361] polled within the last 45s")
    ready: bool = Field(default=False, description="[A361] marked ready in the lobby")
    # Populated only once `done` -- the squad-review screen's own three numbers
    # (etl.feasibility.team_rating), same as solo's SessionOut fields of the same name.
    overall_rating: int | None = None
    batting_rating: int | None = None
    bowling_rating: int | None = None


class RoomArrivalOut(BaseModel):
    """[A374] Someone without a seat, as the host sees them: masked to a handle (A364)."""
    player_id: str
    name: str


class RoomStateOut(BaseModel):
    code: str
    format: str
    seats: int
    timer_seconds: int
    host_id: str
    status: str = Field(description="lobby | drafting | auctioning | complete | failed")
    game: str = Field(default="draft", description="'draft' or 'auction' [A139]")
    trades: bool = Field(default=False, description="[A174] an auction room's trade window "
                         "is on; locked once the auction starts")
    legends_on: bool = Field(default=False, description="[A215] career legends are on")
    legends: dict[str, "RoomLegendOut"] = Field(
        default_factory=dict, description="[A215] player_id -> the legend that seat brings")
    more_legends: dict[str, list["RoomLegendOut"]] = Field(
        default_factory=dict, description="[A311] player_id -> that seat's second and third "
                                          "legends, in order")
    pro: bool = Field(default=False, description="[A311] a Pro room")
    perks: bool = Field(default=True, description="[A312] pass perks are on")
    accel_after: str | None = Field(default=None, description="[A370] a mini room: the set "
                                    "after which the accelerated auction is by nomination; "
                                    "null for the re-run of every unsold player")
    accel_sets: list["AccelSetOut"] = Field(default_factory=list, description="[A370] a mini "
                                            "room: the sets in calling order, for the setting")
    house_rules: dict[str, int] = Field(
        default_factory=dict, description="[A331] the rules this room plays that differ from "
                                          "the standard ones; empty for the standard rules")
    house_rule_options: list[dict] = Field(
        default_factory=list, description="[A331] in the lobby of an auction room: the rules "
                                          "a Pro room's host may change, with their choices")
    house_economies: list[list[int]] = Field(
        default_factory=list, description="[A334] in the lobby: every (purse, squad, overseas) "
                                          "the host may choose; the rest are not offered")
    run: int = Field(default=0, description="[A311] which run of the tournament this is")
    host_name: str = Field(default="", description="[A345] the host's name, seated or not")
    host_watching: bool = Field(default=False, description="[A345] the host runs the room "
                                "without a seat")
    watch_open: bool = Field(default=False, description="[A345] a Pro auction room: anyone "
                             "with the code may join to watch")
    watchers: list[str] = Field(default_factory=list, description="[A345] the names of the "
                                "people watching, not the host; never their ids")
    watchers_max: int = 0
    chat_seq: int = Field(default=0, description="[A360] the newest chat message's id; a "
                          "page fetches the chat only when this moves")
    voice_seq: int = Field(default=0, description="[A362] the voice call's change counter; a "
                           "page fetches the call only when this moves")
    voice_on: bool = Field(default=False, description="[A362] the caller may join this room's "
                           "voice call: a Pro room joined by code, and a seat")
    scheduled_at: float | None = Field(default=None, description="[A361] when the host plans "
                                       "to start, epoch seconds; shown, never enforced")
    host_online: bool = Field(default=False, description="[A361] the host polled lately")
    host_away: bool = Field(default=False, description="[A361] a scheduled room well past "
                            "its time whose host has not turned up")
    you_can_claim: bool = Field(default=False, description="[A361] the caller may take over "
                                "as host")
    you_watch: bool = Field(default=False, description="[A345] the caller is watching, "
                            "not seated")
    you_wait: bool = Field(default=False, description="[A374] the caller arrived after the "
                           "bidding began in a room that cannot be watched: waiting for the "
                           "host to give them a seat")
    arrivals: list["RoomArrivalOut"] = Field(
        default_factory=list, description="[A374] the host only: people in the room without "
                                          "a seat, who can be handed one")
    seat_ops: list[str] = Field(default_factory=list, description="[A374] the host only: the "
                                "seat changes they may make now (hand, cpu, seat)")
    auction: "AuctionOut | None" = Field(
        default=None, description="auction rooms only: the floor as the CALLER sees it")
    round: int = Field(description="len(moves) // seats -- which snake wave we're in")
    rounds_total: int = TWELVE_SIZE
    seconds_remaining: int
    active_player_id: str | None = Field(
        description="whose turn it currently is; null outside 'drafting'")
    players: list[RoomPlayerOut]
    failure_reason: str | None = None
    draft_mode: str = Field(
        description="'stat' | 'memory' -- the host's own choice at creation, binding "
                    "on every seat; every client renders this room under it, not its "
                    "own local preference")
    is_open: bool = Field(
        description="the host's own choice at creation -- true if this room is listed "
                    "publicly for anyone to join without the code")
    version: int = Field(
        description="monotonic room state counter (migration 030). Several seats poll "
                    "this room on their own timers, so two responses can be in flight "
                    "at once and land out of order; a client must discard any response "
                    "whose version is below the highest it has already applied, rather "
                    "than trusting arrival order.")
    server_now: float = Field(
        description="the server's own clock (epoch seconds) at the moment it built this "
                    "response, alongside `turn_started_at` in the same units. A client "
                    "derives the countdown from these two rather than from "
                    "`seconds_remaining` and its own arrival time -- the request spent an "
                    "unknown and variable amount of time in flight, so treating a reading "
                    "as current on arrival makes the clock jump by however much that "
                    "varied between polls.")
    turn_started_at: float = Field(
        description="when the current turn's clock started, epoch seconds on the same "
                    "clock as `server_now`. 0.0 outside 'drafting'. In an AUCTION room "
                    "this is the current stage's DEADLINE instead (web/room_auction.py).")


class OpenRoomOut(BaseModel):
    """One row of the public browse list (GET /api/rooms/open) -- just enough to show
    and join it, never a seated player's own progress."""

    code: str
    format: str
    seats_filled: int
    seats_total: int
    timer_seconds: int
    draft_mode: str
    host_name: str
    game: str = "draft"
    trades: bool = False
    watchable: bool = False     # [A345] anyone may join this room to watch
    scheduled_at: float | None = None   # [A361] when the host plans to start


class RoomLegendOut(BaseModel):
    """[A215] A seat's career legend, as the lobby shows it."""
    name: str
    rating: int
    year: int
    role_label: str
    # [A269] which saved career he came from, sent to his own seat only, so the lobby picker
    # can mark the one you brought among several of the same name, year and rating
    career: str | None = None
    boosted: bool = False          # [A312] from a career played with pass boosts
    perk: bool = False             # [A312] in the room only because pass perks are on


class CreatedRoomOut(BaseModel):
    player_id: str
    room: RoomStateOut


class RoomMatchResultOut(BaseModel):
    stage: str
    result: ResultOut


class RoomCurrentMatchOut(BaseModel):
    """One fixture in the room's CURRENTLY OPEN round. Several of these can appear at
    once -- a cup's two semis, a league's Qualifier 1 + Eliminator -- since independent
    fixtures now resolve in parallel rather than one at a time. `result` is null until
    this fixture's own toss is answered; everything else about it (a name, b name) is
    known from the moment the round opens."""
    stage: str
    a_name: str
    b_name: str
    a_crest: str | None = None
    b_crest: str | None = None
    a_kit: KitOut | None = None
    b_kit: KitOut | None = None
    a_pid: str
    b_pid: str
    pending_toss_winner_pid: str | None = Field(
        default=None, description="null once this fixture's toss is answered")
    you_decide_toss: bool = Field(
        description="true only for the seat that actually won THIS fixture's toss, "
                    "while it's still pending")
    result: ResultOut | None = None


class RoomMatchOut(BaseModel):
    format: str
    you_watch: bool = Field(default=False, description="[A345] the caller has no side: "
                            "watching, or the host running the room without a seat")
    results: list[RoomMatchResultOut]
    table: list[StandingOut] | None = None      # "league" only, progressive
    complete: bool
    champion: str | None = None                 # the room's own overall winner, any format
    you_champion: bool | None = None
    round_label: str | None = Field(
        default=None, description="e.g. 'Semi-finals', 'Qualifiers' -- null once complete")
    current_matches: list[RoomCurrentMatchOut] = Field(
        default_factory=list,
        description="every fixture open in the current round, pending and resolved "
                    "alike -- empty only for the league's own round-robin, which has "
                    "nothing interactive in it, or once the room is complete")
    advance_ready: bool = Field(
        description="true once every fixture in current_matches has resolved and the "
                    "round is not the terminal one")
    you_decide_advance: bool = Field(
        default=False, description="true only for the room's host, while advance_ready")
    league_revealed: int | None = Field(
        default=None, description="how many of the league's own round-robin fixtures "
                    "have been revealed so far -- null unless this room is a 'league' "
                    "whose group stage is still being paced through")
    league_total: int | None = Field(
        default=None, description="the group stage's own fixture count, alongside "
                    "league_revealed -- null under the same conditions")
    you_decide_league_reveal: bool = Field(
        default=False, description="true only for the room's host, while league_revealed "
                    "< league_total")
    league_next_result: RoomMatchResultOut | None = Field(
        default=None, description="the next group-stage fixture waiting to be revealed, "
                    "shaped exactly like an entry in `results` so the client's existing "
                    "reveal engine needs no changes to play it")
    you_are_out: bool = Field(
        description="true once the CALLING player's own tournament has ended -- win, "
                    "lose, or eliminated earlier -- even if the room as a whole is not "
                    "complete yet. This is what gates the journey fields below, not "
                    "`complete`: an eliminated player's own stats are already final.")
    # The journey card's own numbers -- null until you_are_out (or you_champion), not
    # until the whole room finishes. Yours alone: a room has no single "the human", so
    # this is always the CALLING player_id's own tournament, never a second seat's.
    runs: int | None = None
    wickets: int | None = None
    played: int | None = None
    won: int | None = None
    lost: int | None = None
    tied: int | None = None
    top_scorer: str | None = None
    top_scorer_runs: int | None = None
    top_wicket_taker: str | None = None
    top_wicket_taker_wickets: int | None = None
    # Orange/Purple Cap -- the WHOLE room's own leaders across every seat and every
    # filler, not the calling player's own twelve above. Progressive like `table`: any
    # match already in `results` counts, whether the room is complete or still mid-reveal.
    orange_cap: str | None = None
    orange_cap_runs: int | None = None
    purple_cap: str | None = None
    purple_cap_wickets: int | None = None
    orange_cap_side: CapSideOut | None = None
    purple_cap_side: CapSideOut | None = None
    # The squad-review screen's own overall number, carried through to the journey
    # card -- same field name and same meaning as solo's SeasonProgressOut.
    overall_rating: int | None = None
    squad: list[JourneySquadEntryOut] | None = None
    # Set only in the window between the draft finishing and the host starting the
    # actual matches -- every seat reviews their own squad+ratings here first, and
    # nothing in `replay_room_matches` resolves so much as a toss until the host does.
    awaiting_start: bool = False
    you_decide_start: bool = Field(
        default=False, description="true only for the room's host, while awaiting_start")


class RoomTossIn(BaseModel):
    player_id: str
    stage: str = Field(description="which currently-open fixture this toss call is for "
                                   "-- more than one can be open at once")
    elects: str = Field(description="'bat' | 'bowl' -- only honoured from the seat "
                                    "that actually won the toss")


# --- accounts / auth ---------------------------------------------------------------------
#
# Email+password only (confirmed with the user directly -- no OAuth, no magic link).
# Never a login wall: every route below is reached only when a player actively chose to
# sign in or register. Being logged in is purely additive elsewhere in this file -- a
# room seat's name pre-fills with the account's own username, and a completed game is
# saved to the account's history, both only if the player was signed in.

class RegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=24)
    email: str
    password: str = Field(min_length=8)


class LoginIn(BaseModel):
    identifier: str = Field(description="a username or an email -- the form doesn't ask which")
    password: str


class PendingOut(BaseModel):
    """[A343] An email was sent and the player must follow its link."""
    email: str = Field(description="the address it went to, masked: k•••@gmail.com")


class FixEmailIn(BaseModel):
    identifier: str
    password: str
    email: str


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class ForgotIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)


class ResetIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=8)


class AccountOut(BaseModel):
    account_id: int
    username: str
    kit: KitOut | None = Field(default=None, description="the account's team kit, if set")


class MeOut(BaseModel):
    account_id: int | None = Field(
        description="null for a missing/invalid/expired cookie -- this route never "
                    "401s, since every page calls it unconditionally on boot and a "
                    "no-login-wall app can't need special-case handling for that")
    username: str | None = None
    kit: KitOut | None = Field(default=None, description="the account's team kit [A151]; "
                                                         "null if none was ever chosen")
    is_admin: bool = Field(default=False, description="[A154] whether to show the Admin "
                           "link. A convenience only: every admin route checks again.")
    legend_limit: int | None = Field(
        default=None, description="[A240] how many legends this account's auction picker "
                                  "lists; null lists them all. Display only: any of your own "
                                  "legends can still be brought.")
    premium: premium_routes.ActiveOut | None = Field(
        default=None, description="[A305] the pass this account holds today, or null. Display "
                                  "only: every premium feature checks on the server.")
    notif_unread: int = Field(default=0, description="[A382] unread notifications, at most "
                              "notifications.LIMIT; muted kinds are not counted")
    notif_off: list[str] = Field(default_factory=list, description="[A382] muted kinds")


class LeaderOut(BaseModel):
    person_id: str
    name: str
    total: int = Field(description="total runs (batters) or wickets (bowlers), summed "
                                   "across every game this account has saved")


class ProfileOut(BaseModel):
    username: str
    games_played: int
    titles_won: int
    total_runs: int = 0
    total_wickets: int = 0
    matches_won: int = 0
    friend_matches_won: int = 0
    solo_titles: int = 0
    friend_titles: int = 0
    top_batters: list[LeaderOut] = Field(description="up to 5, by total runs desc")
    top_bowlers: list[LeaderOut] = Field(description="up to 5, by total wickets desc")
    solo_games: int = 0
    room_games: int = 0
    recent_games: list[dict] = Field(default=[], description="newest first; kind, champion "
                                     "and match record only -- nothing else was stored")
    daily_streak: int = 0
    daily_best: int = 0
    daily_played: int = 0
    recent_dailies: list[dict] = Field(default=[], description="newest first: date, met")


class SaveResultIn(BaseModel):
    player_id: str = Field(description="which seat's own result to save -- room saves only")


class SaveResultOut(BaseModel):
    saved: bool = Field(description="true if this call newly saved the game")
    already_saved: bool = Field(description="true if this exact game was already saved "
                                            "(idempotent no-op, not an error)")


# --- Season Analysis ---------------------------------------------------------------------
#
# Its own route rather than more fields on `SeasonProgressOut`/`RoomMatchOut`. Both of those
# are POLLED -- a room's every two seconds -- and this payload is ~8 kB, so folding it in
# would multiply the cost of every poll by a screen almost nobody has opened yet. It is also
# only ever meaningful once, at the end, where the season response has to be correct at
# every intermediate step.

class PhaseSplitOut(BaseModel):
    phase: str
    label: str
    overs_range: str = Field(description="1-6 / 7-15 / 16-20, for the axis label")
    runs: int
    wickets: int
    overs: int = Field(description="COMPLETED overs; the rate denominator is `balls`")
    balls: int = Field(
        default=0,
        description="legal balls, including a part-over an innings ended in -- not overs*6")
    run_rate: float
    balls_per_wicket: float = Field(description="0.0 when no wicket fell -- not a rate of 0")
    fours: int = 0
    sixes: int = 0
    boundary_share: float = Field(
        default=0.0,
        description="[A115] percent of THIS phase's runs that came in boundaries. Both "
                    "sides of the ratio are on the over_log basis, so it does not mix "
                    "with the innings-basis totals on AnalysisOut")


class StyleSplitOut(BaseModel):
    """[A113] One (phase, bowling style) cell. Every phase carries all three styles,
    `unknown` included and at zero when nothing is unknown, so a reader can never confuse
    "no unknown overs" with "the bucket was left out"."""

    phase: str
    phase_label: str
    overs_range: str
    style: str = Field(description="pace | spin | unknown -- never folded together (A23)")
    style_label: str
    overs: int
    runs: int
    wickets: int
    economy: float = Field(description="0.0 when no overs -- not an economy of 0")
    balls_per_wicket: float = Field(description="0.0 when no wicket fell")


class OverBarOut(BaseModel):
    over: int = Field(description="1-based, as a scorecard writes it")
    runs: int
    wickets: int
    innings: int = Field(description="how many innings reached this over; the divisor")
    average_runs: float
    fours: int = 0
    sixes: int = 0


class AnalysisLeaderOut(BaseModel):
    """The analysis screen's leader row -- NOT `LeaderOut`, the profile page's, which is a
    different shape (`person_id`/`name`/`total`) declared 60 lines above.

    Named apart because it was originally called `LeaderOut` too, and Python simply
    rebound the name: every later reference, including the PROFILE route's own, resolved
    to whichever class was defined last. `/api/profile` then built this model with the
    profile's arguments and 500'd on `value`/`detail` missing -- silently shipped, because
    the failure needs an account that has actually saved a game. An empty account has no
    leader rows, so the list comprehension never runs and the page renders perfectly."""

    name: str
    value: float
    detail: str
    # [A111] The side this figure was earned FOR. A person can turn out for more than one
    # drawn side in the same tournament (16 of 100 on a measured season), so a row is a
    # (person, side) pair and the team is what tells two of his rows apart.
    team: str = ""
    crest: str | None = None


class RecordsOut(BaseModel):
    """The archive-wide record book (`game.records`) -- five top-N boards over every
    rated player-season in the deck, computed from the already-loaded `Deck` alone (no
    database call). Reuses `AnalysisLeaderOut`'s shape rather than a new one: the
    frontend's `leaderPanel()` already renders exactly this (name/team/value/detail)."""

    top_rated: list[AnalysisLeaderOut]
    top_batting: list[AnalysisLeaderOut]
    top_bowling: list[AnalysisLeaderOut]
    top_allrounder: list[AnalysisLeaderOut]
    most_runs: list[AnalysisLeaderOut]
    most_wickets: list[AnalysisLeaderOut]
    best_strike_rate: list[AnalysisLeaderOut]
    best_economy: list[AnalysisLeaderOut]


class QuizOptionOut(BaseModel):
    label: str
    detail: str = Field(default="", description="shown once the question is answered")
    crest: str | None = None


class QuizQuestionOut(BaseModel):
    kind: str
    prompt: str
    clues: list[str]
    crest: str | None = None
    options: list[QuizOptionOut]
    answer: int
    reveal: str


class QuizOut(BaseModel):
    """[A147] A whole Flashback quiz. The answers ride along: there is no leaderboard or
    saved result to protect (unlike the daily), so nothing is gained by a round trip per
    question, and ten questions answered with no server call cannot stall on one."""

    seed: int
    seconds_per_question: int
    questions: list[QuizQuestionOut]


class PhaseBowlerOut(BaseModel):
    name: str
    person_id: str
    team: str = ""
    crest: str | None = None
    overs: int
    runs: int
    wickets: int
    economy: float


class InningsSplitOut(BaseModel):
    innings: int
    runs: int
    wins: int
    average: float = Field(description="mean innings total")
    win_rate: float


class PositionRowOut(BaseModel):
    position: int
    runs: int
    balls: int
    outs: int
    innings: int
    average: float = Field(description="runs per DISMISSAL; 0.0 means no dismissal yet, "
                                        "which the UI shows as a dash rather than a zero")
    strike_rate: float
    fours: int = 0
    sixes: int = 0


class AnalysisOut(BaseModel):
    fixtures: int
    innings: int
    overs_logged: int
    phases: list[PhaseSplitOut]
    your_phases: list[PhaseSplitOut]
    manhattan: list[OverBarOut]
    your_manhattan: list[OverBarOut]
    top_scorers: list[AnalysisLeaderOut]
    top_wickets: list[AnalysisLeaderOut]
    best_economy: list[AnalysisLeaderOut]
    best_strike: list[AnalysisLeaderOut]
    best_over: dict | None
    highest_innings: dict | None
    death_bowlers: list[PhaseBowlerOut]
    powerplay_bowlers: list[PhaseBowlerOut]
    bat_first: InningsSplitOut
    chasing: InningsSplitOut
    positions: list[PositionRowOut]
    best_averages: list[AnalysisLeaderOut]
    # [A115] Boundaries. `total_*` are on the INNINGS basis (a partial final over is
    # never logged, so an over_log sum would miss the six that won a chase); the counts
    # inside `phases` are on the over_log basis, because there a boundary has to land in
    # a named phase. The two differ slightly and are meant to.
    total_runs: int = Field(
        default=0,
        description="[A116] every run in the tournament, on the INNINGS basis. The phase "
                    "totals sum to exactly this; the Manhattan bars deliberately do not, "
                    "being an average per completed over")
    total_fours: int = 0
    total_sixes: int = 0
    boundary_runs: int = 0
    boundary_share: float = Field(
        default=0.0, description="percent of every run in the tournament hit for four or six")
    most_sixes: list[AnalysisLeaderOut] = Field(default_factory=list)
    most_fours: list[AnalysisLeaderOut] = Field(default_factory=list)
    # [A117] The tracked side's own boundary figures, so the screen's "Your side" toggle
    # drives this panel too. Empty / zero when there is no tracked side (a spectator).
    your_total_runs: int = 0
    your_total_fours: int = 0
    your_total_sixes: int = 0
    your_boundary_runs: int = 0
    your_boundary_share: float = 0.0
    your_most_sixes: list[AnalysisLeaderOut] = Field(default_factory=list)
    your_most_fours: list[AnalysisLeaderOut] = Field(default_factory=list)
    # [A113] Flat (phase x style) rows rather than a nested dict: the frontend groups them
    # by phase for display, and a flat list keeps the shape the other tables here already
    # use. Always exactly len(PHASES) * len(STYLES) rows.
    style_phases: list[StyleSplitOut]
    unknown_style_overs: int = Field(
        description="Overs bowled by someone whose bowling_style is unknown, across all "
                    "phases. 0 today (A112 filled all 479 bowlers) and reported anyway, "
                    "so a future gap is visible rather than silently absorbed.")


# --- mapping ---------------------------------------------------------------------------

def _kind(card: Card) -> str:
    """What the icon shows. `card.role` (A26) already applies a per-match-average balls
    threshold calibrated against players whose role is not in dispute, so it IS the
    "does this man's workload make him an all-rounder" test -- there is no second,
    stricter test to invent here.

    This used to be derived from `has_bat and has_bowl` instead, on the reasoning that a
    man rated in both disciplines is an all-rounder even if A26's averages called him one-
    dimensional. That held only while a discipline was rated at all exclusively when it
    cleared A33's volume floor (100 balls faced / 150 bowled) -- "has a rating" meant
    "substantial workload." A65 removed that floor everywhere, so every discipline with
    so much as one ball faced or bowled now gets a (heavily shrunk) rating, and the old
    test degenerated into "faced or bowled a ball at least once" -- which tagged Bumrah,
    Hazlewood and Cummins all-rounders off single-digit balls faced. Measured against the
    live deck: of 1,816 cards the old test called all-rounder, only 284 actually clear
    A26's thresholds; the other 1,532 are pure bowlers or batters who happened to face or
    bowl a token ball. A genuine dual-threat season (Narine 2024: 488 runs AND a rated
    bowling season) still clears A26's averages on its own, so nothing real is lost.

    [A244] One exception: a batter who can keep wicket (by trade, or from another season)
    shows the gloves, as the auction sells him with the keepers."""
    if reads_as_keeper(card):
        return "keeper"
    return card.role or "unrated"


def _standing() -> dict[str, int]:
    """[A258] each player's career standing (his second-best season card), once per deck."""
    deck = STATE.get("deck")
    if "standing" not in STATE or STATE.get("standing_of") is not deck:
        cards = [c for cs in deck.cards_by_fs.values() for c in cs] if deck else []
        STATE["standing"], STATE["standing_of"] = skill_book.standing(cards), deck
    return STATE["standing"]


def _skills(card: Card) -> list[SkillOut]:
    shown = skill_book.card_skills(card.person_id, card.season_year, card.role,
                                   card.display, _standing().get(card.person_id, 0))
    return [SkillOut(key=s.key, label=s.label, tier=s.tier, disc=s.disc, blurb=s.blurb)
            for s in shown]


# [A298] The 2027 mini auction shows no ratings and no skills (a skill only opens at a
# rating, A265) -- a player is known by what he did in 2026, or by why he has nothing to
# show. Set for the length of one response by `_mini_view`; holds the preset's statuses.
_MINI_VIEW: ContextVar[dict[str, str] | None] = ContextVar("mini_view", default=None)


@contextmanager
def _mini_view(on: bool):
    token = _MINI_VIEW.set(auction_session.mini_preset().status if on else None)
    try:
        yield
    finally:
        _MINI_VIEW.reset(token)


def _ratings_hidden() -> bool:
    return _MINI_VIEW.get() is not None


def _card(card: Card, blocked: str | None = None) -> CardOut:
    statuses = _MINI_VIEW.get()
    if statuses is not None:
        out = _card_shown(card, blocked)
        status = statuses.get(card.person_id)
        out.rating, out.skills, out.status = None, [], status
        if status != "played":      # older figures, or none: only a 2026 season is shown
            out.bat_runs = out.bat_balls = out.bat_strike_rate = None
            out.bowl_wickets = out.bowl_runs = out.bowl_balls = out.bowl_economy = None
        return out
    return _card_shown(card, blocked)


def _card_shown(card: Card, blocked: str | None = None) -> CardOut:
    return CardOut(
        person_id=card.person_id, name=card.name, franchise=card.franchise,
        season_year=card.season_year, crest=crest_url(card.franchise, card.season_year),
        band=card.band, role=card.role,
        kind=_kind(card), rating=card.display, has_bowl=card.has_bowl, overseas=card.overseas,
        keeper_eligible=card.keeper_eligible,
        positions=sorted(card.positions), blocked=blocked,
        bat_runs=card.bat_runs, bat_balls=card.bat_balls, bat_strike_rate=card.strike_rate,
        bowl_wickets=card.bowl_wickets, bowl_runs=card.bowl_runs, bowl_balls=card.bowl_balls,
        bowl_economy=card.economy, skills=_skills(card),
    )


def _journey_entry(card: Card, acc: JourneyAccumulator) -> JourneySquadEntryOut:
    """`.get(person_id)` with no default -- None means he never faced/bowled a ball in
    THIS simulated tournament, same "unobserved stays null" convention `_card` already
    uses for the real archive figures (never a manufactured zero, A23/A71's rule)."""
    pid = card.person_id
    return JourneySquadEntryOut(
        person_id=pid, name=card.name, franchise=card.franchise,
        season_year=card.season_year, crest=crest_url(card.franchise, card.season_year),
        kind=_kind(card),
        sim_bat_runs=acc.runs.get(pid), sim_bat_balls=acc.balls_faced.get(pid),
        sim_bat_fours=acc.fours.get(pid), sim_bat_sixes=acc.sixes.get(pid),
        sim_bowl_wickets=acc.wickets.get(pid), sim_bowl_runs=acc.runs_conceded.get(pid),
        sim_bowl_balls=acc.balls_bowled.get(pid),
        skills=[] if _ratings_hidden() else _skills(card),
    )


def _session_out(s: sess.Session) -> SessionOut:
    from etl.feasibility import OVERSEAS_CAP
    rating = None
    if s.squad_complete:
        all_twelve = [c for c in s.order if c is not None] + (
            [s.impact] if s.impact is not None else [])
        rating = team_rating(all_twelve)
    return SessionOut(
        state=s.state,
        picks_made=len(s.picks),
        overseas_taken=sum(1 for c in s.picks if c.overseas is True),
        overseas_cap=OVERSEAS_CAP,
        rerolls_used=s.rerolls_used,
        rerolls_allowed=s.rerolls_allowed,
        picks=[_card(c) for c in s.picks],
        order=[None if c is None else _card(c) for c in s.order],
        impact=None if s.impact is None else _card(s.impact),
        errors=list(s.errors),
        deal=None if s.deal is None else DealOut(
            fs_id=s.deal.fs_id, franchise=s.deal.franchise,
            season_year=s.deal.season_year,
            crest=crest_url(s.deal.franchise, s.deal.season_year),
            options=[_card(c) for c in s.deal.options],
            blocked=[_card(c, why) for c, why in (s.deal.blocked or [])]
                    + STATE["unrated"].get(s.deal.fs_id, []),
        ),
        squad_complete=s.squad_complete,
        playable=s.playable,
        overall_rating=rating.overall if rating else None,
        batting_rating=rating.batting if rating else None,
        bowling_rating=rating.bowling if rating else None,
    )


def _load(state: str) -> sess.Session:
    try:
        seed, moves = sess.decode(state)
        return sess.replay(STATE["deck"], seed, moves)
    except sess.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- routes ------------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict:
    deck = STATE.get("deck")
    return {
        "ok": deck is not None,
        "cards": sum(len(v) for v in deck.cards_by_fs.values()) if deck else 0,
        "franchise_seasons": len(deck.fs_ids) if deck else 0,
        # [A107] Which path booted. Reported because the fallback is SILENT by design --
        # a snapshot the deployment forgot degrades to a working, slower site, and without
        # this there would be nothing to tell the two apart from outside.
        "source": STATE.get("source"),
        # [A182] Whether the puzzle games have their data. False means the committed
        # data/puzzle_facts.json.gz did not reach the deployment (A107's silent-packaging
        # trap), and every Bingo route would answer 503.
        "puzzles": bingo_routes._facts() is not None,
        # [A265] a deployment that forgot the skills snapshot shows no skills anywhere and
        # raises nothing (A107's shape), so say so
        "skills": bool(skill_book.document().get("skills")),
        # [A248] whether Build a Career's phase leans reached the deployment (A107's lesson:
        # a missing file falls back silently to no lean, so it has to show from outside)
        "phase": bool(phase_skill.table()),
        # Connection reuse, for the same reason: it is invisible when it works, so a
        # process that had silently stopped reusing (and gone back to paying a connect on
        # every request) would look like nothing more than a slower site. `reused` far
        # exceeding `opened` on a warm process is the healthy shape; `opened` climbing
        # with every request means reuse is not happening at all.
        "db": db.stats(),
    }


class ClientFailureIn(BaseModel):
    t: float = Field(description="when, epoch ms, by the browser's clock")
    # [A231] "hedge" is not a failure: a request was sent again on a fresh connection
    # after HEDGE_AFTER_MS without an answer, and `won` says which copy answered.
    kind: Literal["timeout", "network", "server", "hedge"]
    won: Literal["first", "second", "third", "none"] | None = None
    method: str = Field(max_length=8)
    path: str = Field(max_length=200)
    status: int | None = None
    ms: int = Field(ge=0, le=600_000, description="how long the request waited")
    online: bool | None = Field(default=None, description="navigator.onLine at the time")
    net: str | None = Field(default=None, max_length=20,
                            description="navigator.connection.effectiveType, where offered")
    visible: bool | None = Field(default=None, description="was the tab visible")


class ClientFailureReportIn(BaseModel):
    page: str = Field(max_length=100)
    ok: int = Field(ge=0, le=1_000_000, description="requests that succeeded since the "
                                                    "last report")
    failures: list[ClientFailureIn] = Field(max_length=client_failures.MAX_PER_REPORT)


@app.post("/api/client-failures", status_code=204)
def client_failure_report(body: ClientFailureReportIn) -> Response:
    """[A180] A batch of failed requests from one page. Always 204: there is nothing a
    page could do with an error here, and a report must never itself become a failure a
    player sees."""
    if body.failures:
        try:
            with _db() as conn:
                client_failures.record(conn, body.page, body.ok,
                                       [f.model_dump() for f in body.failures])
        except psycopg.Error as exc:
            print(f"[client-failures] not stored: {exc}", flush=True)
    return Response(status_code=204)


@app.get("/api/meta")
def meta() -> dict:
    """Everything a front end needs to render the board before a game starts.

    Served rather than hardcoded in the client for the reason A19 gives about columns: a
    shape baked into JavaScript is a second copy of the rules in `etl.feasibility`, and the
    day one of these constants moves the board would show the old shape with nothing to
    catch it. [A72] `template` is gone -- there is no more slot template to serve.
    [A76] `lower_order_default` is gone too -- there is no single default band any more
    (a thin-evidence bowler falls to `tail`, but a thin-evidence batter never does), so a
    single constant could no longer describe the rule.
    """
    from etl.feasibility import BOWLERS_IN_TWELVE, IMPACT_SLOT, OVERSEAS_CAP, TWELVE_SIZE
    deck = STATE["deck"]
    seasons = {c.season_year for cards in deck.cards_by_fs.values() for c in cards}
    return {
        "xi_size": XI_SIZE,
        "twelve_size": TWELVE_SIZE,
        "positions": list(range(1, XI_SIZE + 1)),
        "impact_slot": IMPACT_SLOT,
        "bowlers_needed": BOWLERS_IN_TWELVE,
        "overseas_cap": OVERSEAS_CAP,
        "cards": sum(len(v) for v in deck.cards_by_fs.values()),
        "franchise_seasons": len(deck.fs_ids),
        "seasons": sorted(s for s in seasons if s),
        "showcase": _showcase(deck),
        "crests": all_crests(),
        # [A151] the team-kit palette, each colour with its derived shades, and the kit
        # a solo side wears before its player chooses one.
        "kits": kit_lib.palette(),
        "kit_default": kit_lib.SOLO_DEFAULT,
    }


# The home page's three cards, and the three its headline names -- "Chennai 2010 gives up
# Dhoni" and so on. Named here once, so the copy and the cards cannot disagree; everything
# ON the cards (ratings, roles, the other two names) is read from the deck.
SHOWCASE = (("Chennai Super Kings", 2010, "MS Dhoni"),
            ("Kolkata Knight Riders", 2012, "SP Narine"),
            ("Mumbai Indians", 2019, "JJ Bumrah"))


def _showcase(deck) -> list[dict]:
    out = []
    for franchise, year, featured in SHOWCASE:
        squad = next((cards for cards in deck.cards_by_fs.values()
                      if cards and cards[0].franchise == franchise
                      and cards[0].season_year == year), None)
        if not squad:
            continue
        star = next((c for c in squad if c.name == featured), None)
        others = sorted((c for c in squad if c is not star),
                        key=lambda c: -(c.display or 0))[:3 - (star is not None)]
        out.append({"franchise": franchise, "season_year": year,
                    "crest": crest_url(franchise, year),
                    "players": [{"name": c.name, "rating": c.display, "kind": _kind(c),
                                 "featured": c is star}
                                for c in ([star] if star else []) + others]})
    return out


@app.get("/api/records", response_model=RecordsOut)
def records_route() -> RecordsOut:
    """The record book, over the whole deck -- no session, no state, no database call.
    Every board is a sort over `Card`s already sitting in memory (A107), the same figures
    a draft screen already shows one card at a time."""
    deck = STATE["deck"]
    row = lambda r: AnalysisLeaderOut(name=r.name, value=r.value, detail=r.detail, team=r.team or "",
                                      crest=crest_url(r.franchise, r.year))
    rows = lambda rs: [row(r) for r in rs]
    return RecordsOut(
        top_rated=rows(records.top_rated(deck, limit=20)),
        top_batting=rows(records.top_rated(deck, limit=20, role="batter")),
        top_bowling=rows(records.top_rated(deck, limit=20, role="bowler")),
        top_allrounder=rows(records.top_rated(deck, limit=20, role="allrounder")),
        most_runs=rows(records.most_runs(deck, limit=20)),
        most_wickets=rows(records.most_wickets(deck, limit=20)),
        best_strike_rate=rows(records.best_strike_rate(deck, limit=20)),
        best_economy=rows(records.best_economy(deck, limit=20)),
    )


# Long enough to answer and read the reveal line, short enough to keep it moving.
QUIZ_SECONDS = 20


@app.get("/api/flashback", response_model=QuizOut)
def flashback_route(response: Response, seed: int | None = None) -> QuizOut:
    """A ten-question Flashback quiz [A147]. Pass the seed from a shared link to play the
    same ten questions as a friend. A pure function of the deck (A107) and the seed -- no
    database -- so a seeded quiz is cached at the edge."""
    chosen = quiz.new_seed() if seed is None else seed
    q = quiz.make_quiz(STATE["deck"], chosen)
    if seed is not None:
        response.headers["Cache-Control"] = "public, max-age=3600, s-maxage=86400"
    else:
        response.headers["Cache-Control"] = "no-store"

    def crest(franchise, year, hidden=False):
        if not franchise:
            return None
        return unambiguous_crest(franchise) if hidden or year is None else crest_url(franchise, year)

    return QuizOut(seed=q.seed, seconds_per_question=QUIZ_SECONDS, questions=[
        QuizQuestionOut(
            kind=x.kind, prompt=x.prompt, clues=x.clues, answer=x.answer, reveal=x.reveal,
            crest=crest(x.franchise, x.year, x.year_hidden),
            options=[QuizOptionOut(label=o.label, detail=o.detail,
                                   crest=crest(o.franchise, o.year)) for o in x.options])
        for x in q.questions])


@app.post("/api/draft", response_model=SessionOut)
def new_draft(seed: int | None = None) -> SessionOut:
    """Start a game. Pass a seed to replay somebody else's exactly."""
    chosen = sess.new_seed() if seed is None else seed
    return _session_out(_load(sess.encode(chosen, ())))


@app.get("/api/draft/{state}", response_model=SessionOut)
def get_draft(state: str) -> SessionOut:
    return _session_out(_load(state))


@app.post("/api/draft/{state}/pick", response_model=SessionOut)
def pick(state: str, body: PickIn) -> SessionOut:
    """Take option `index` from the current deal, straight into `slot` (1-11 a batting
    position, or 12 for Impact). [A73] Pick and placement are one move -- there is no
    bench, so a single request settles both. `/reposition` (below) lets an already-placed
    pick trade slots with another one later in the same draft; it does not reopen a bench."""
    current = _load(state)
    if current.squad_complete:
        raise HTTPException(status_code=409, detail="this squad is already full")
    if not 0 <= body.index < len(current.deal.options):
        raise HTTPException(
            status_code=400,
            detail=f"index {body.index} is not among the "
                   f"{len(current.deal.options)} options dealt")
    seed, moves = sess.decode(state)
    new_moves = moves + (sess.Pick(body.index, body.slot),)
    try:
        return _session_out(sess.replay(STATE["deck"], seed, new_moves))
    except sess.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/draft/{state}/reroll", response_model=SessionOut)
def reroll(state: str, body: RerollIn) -> SessionOut:
    """Reject the current deal and see a different one for the same pick, without
    spending it. `kind="team"` deals any other franchise-season; `kind="season"` deals a
    different year of the SAME franchise just shown. Budget is `REROLLS_ALLOWED` for the
    whole draft; refused with a 400 once spent, the same way an out-of-range pick index
    is."""
    if body.kind not in REROLL_KINDS:
        raise HTTPException(
            status_code=400, detail=f"kind must be one of {REROLL_KINDS}, got {body.kind!r}")
    current = _load(state)
    if current.squad_complete:
        raise HTTPException(status_code=409, detail="this squad is already full")
    seed, moves = sess.decode(state)
    new_moves = moves + (sess.Reroll(body.kind),)
    try:
        return _session_out(sess.replay(STATE["deck"], seed, new_moves))
    except sess.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/draft/{state}/reposition", response_model=SessionOut)
def reposition(state: str, body: RepositionIn) -> SessionOut:
    """Move whoever is at `from_slot` to `to_slot`. `from_slot` must already hold a
    player; `to_slot` may be another occupied slot (a swap, both must be eligible for
    the other's position) or an open one (a plain move, freeing `from_slot` for a later
    pick -- e.g. dropping a flexible player out of an opener's slot to make room for one
    who can bat nowhere else). This moves nobody in or out of the twelve, only where
    already-drafted picks bat (or which one holds Impact). Only while the draft is still
    in progress: once the squad is complete an arrangement is final, the same way a pick
    is."""
    current = _load(state)
    if current.squad_complete:
        raise HTTPException(status_code=409, detail="this squad is already full")
    seed, moves = sess.decode(state)
    new_moves = moves + (sess.Reposition(body.from_slot, body.to_slot),)
    try:
        return _session_out(sess.replay(STATE["deck"], seed, new_moves))
    except sess.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _score(runs: int, wickets: int) -> str:
    return f"{runs}/{wickets}"


def _batter_out(b) -> BatterOut:
    return BatterOut(
        name=b.player.name, runs=b.runs, balls=b.balls, out=b.out, faced_any=b.faced_any,
        strike_rate=round(b.runs * 100 / b.balls, 1) if b.faced_any else None,
        is_impact=b.player.is_impact, fours=b.fours, sixes=b.sixes,
    )


def _bowler_out(bo) -> BowlerOut:
    return BowlerOut(
        name=bo.player.name, overs=bo.overs, runs=bo.runs, wickets=bo.wickets,
        economy=round(bo.runs * 6 / bo.balls, 2), is_impact=bo.player.is_impact,
        fours=bo.fours, sixes=bo.sixes,
    )


def _crease_out(c) -> CreaseOut | None:
    if c is None:
        return None
    return CreaseOut(name=c.name, runs=c.runs, balls=c.balls, fours=c.fours, sixes=c.sixes)


def _over_out(o) -> OverOut:
    return OverOut(over=o.over, bowler=o.bowler, runs=o.runs, wickets=o.wickets,
                   balls=o.balls, over_runs=o.over_runs, over_wickets=o.over_wickets,
                   over_fours=o.over_fours, over_sixes=o.over_sixes,
                   striker=_crease_out(o.striker), non_striker=_crease_out(o.non_striker),
                   bowler_balls=o.bowler_balls, bowler_runs=o.bowler_runs,
                   bowler_wickets=o.bowler_wickets,
                   batters=[OverBatterOut(pos=b.position, runs=b.runs, balls=b.balls,
                                          fours=b.fours, sixes=b.sixes, out=b.out)
                            for b in o.batters])


def _innings_out(innings) -> InningsOut:
    return InningsOut(
        runs=innings.runs, wickets=innings.wickets, overs=innings.overs,
        extras=innings.extras, fours=innings.fours, sixes=innings.sixes,
        batting=[_batter_out(b) for b in innings.batting],
        # A bowler in the attack who never got an over (the innings ended first) has
        # nothing to show -- BOWLERS_IN_TWELVE (A50) means the pool is exactly five, not
        # every one of them is guaranteed a turn.
        bowling=[_bowler_out(bo) for bo in innings.bowling if bo.balls > 0],
        commentary=list(innings.commentary),
        over_log=[_over_out(o) for o in innings.over_log],
        milestones=[MilestoneOut(kind=m.kind, name=m.name, balls=m.balls, runs=m.runs,
                                 wickets=m.wickets, faced=m.faced)
                    for m in innings.milestones],
    )


def _super_overs_out(r) -> list[SuperOverOut]:
    """A tied match's super overs, in order. Empty for every match that was decided in
    its twenty overs, which is all but about one in a hundred and fifty."""
    return [
        SuperOverOut(
            number=so.number, first=so.first.short, second=so.second.short,
            first_score=_score(so.first_innings.runs, so.first_innings.wickets),
            second_score=_score(so.second_innings.runs, so.second_innings.wickets),
            winner=None if so.winner is None else so.winner.short,
            first_innings=_innings_out(so.first_innings),
            second_innings=_innings_out(so.second_innings),
        )
        for so in getattr(r, "super_overs", ())
    ]


def _side_crest(side: Side) -> str | None:
    return crest_url(side.franchise, side.year)


def _result_out(r, you: Side) -> ResultOut:
    return ResultOut(
        stage=r.stage, home=r.home.short, away=r.away.short,
        home_name=r.home.name, away_name=r.away.name,
        home_crest=_side_crest(r.home), away_crest=_side_crest(r.away),
        home_score=_score(r.home_runs, r.home_wickets),
        away_score=_score(r.away_runs, r.away_wickets),
        winner=None if r.winner is None else r.winner.short,
        margin=r.margin, yours=(r.home is you or r.away is you),
        home_innings=_innings_out(r.home_innings) if r.home_innings else None,
        away_innings=_innings_out(r.away_innings) if r.away_innings else None,
        toss_won_by_you=r.toss_won_by_you, toss_elected=r.toss_elected,
        super_overs=_super_overs_out(r),
    )


def _season_progress_out(state: str, replay: season_session.SeasonReplay
                          ) -> SeasonProgressOut:
    """Shared by all four season routes -- a `SeasonReplay` either carries a pending
    decision or is complete; this shapes whichever one into the wire format."""
    draft_state, _ = season_session.decode_full(state)
    with _mini_view(auction_session.is_mini(draft_state)):
        return _season_progress_shown(state, replay)


def _season_progress_shown(state: str, replay: season_session.SeasonReplay
                           ) -> SeasonProgressOut:
    yours, season = replay.yours, replay.season
    your_results = [_result_out(r, yours) for r in season.results
                    if r.home is yours or r.away is yours]
    playoffs = [_result_out(r, yours) for r in season.playoffs
                if r.home is yours or r.away is yours]
    table = [StandingOut(pos=i, name=s.side.name, short=s.side.short, you=s.side.you,
                         crest=_side_crest(s.side),
                         played=s.played, won=s.won, lost=s.lost, tied=s.tied,
                         points=s.points, nrr=round(s.nrr, 3),
                         form=_side_form(season.results, s.side), **_standing_extras(s))
             for i, s in enumerate(season.table, 1)]

    pending: PendingTossOut | PendingImpactOut | None = None
    if replay.pending_kind == "toss":
        pending = PendingTossOut(stage=replay.pending_stage,
                                  opponent=replay.pending_opponent.name,
                                  opponent_crest=_side_crest(replay.pending_opponent))
    elif replay.pending_kind == "impact":
        pending = PendingImpactOut(
            stage=replay.pending_stage, opponent=replay.pending_opponent.name,
            opponent_crest=_side_crest(replay.pending_opponent),
            discipline=replay.pending_discipline,
            human_bats_first=replay.pending_human_bats_first,
            first_innings=_innings_out(replay.pending_first_innings),
            your_xi=[_card(c) for c in yours.xi],
            your_impact=_card(yours.impact) if yours.impact is not None else None,
            suggested_slot=season_session.suggested_impact_slot(replay),
        )

    if not replay.complete:
        return SeasonProgressOut(state=state, your_side=yours.name,
                                  your_crest=_side_crest(yours), table=table,
                                  your_results=your_results, playoffs=playoffs,
                                  pending=pending, complete=False)

    all_twelve = list(yours.xi) + ([yours.impact] if yours.impact is not None else [])
    stats = replay.journey
    leaders = tournament_leaders(season.results + season.playoffs)
    rating = team_rating(all_twelve)
    return SeasonProgressOut(
        state=state, your_side=yours.name, your_crest=_side_crest(yours), table=table,
        your_results=your_results, playoffs=playoffs, pending=None, complete=True,
        champion=season.champion.name, champion_crest=_side_crest(season.champion),
        you_champion=season.champion is yours,
        runs=stats.runs, wickets=stats.wickets,
        played=stats.played, won=stats.won, lost=stats.lost, tied=stats.tied,
        top_scorer=stats.top_scorer[0], top_scorer_runs=stats.top_scorer[1],
        top_wicket_taker=stats.top_wicket_taker[0],
        top_wicket_taker_wickets=stats.top_wicket_taker[1],
        orange_cap=leaders.top_scorer[0], orange_cap_runs=leaders.top_scorer[1],
        purple_cap=leaders.top_wicket_taker[0],
        purple_cap_wickets=leaders.top_wicket_taker[1],
        orange_cap_side=_cap_side(leaders.top_scorer_side, yours),
        purple_cap_side=_cap_side(leaders.top_wicket_taker_side, yours),
        bracket=[_result_out(r, yours) for r in season.playoffs],
        overall_rating=None if _ratings_hidden() else rating.overall,
        squad=[_journey_entry(c, replay.stats) for c in all_twelve],
    )


def _cap_side(side, yours=None, kits: dict | None = None) -> CapSideOut | None:
    """The team line under a cap winner's name. `yours` marks the viewer's own side, which
    the solo page draws with the player's own kit; `kits` is a room's, matched on the
    monogram short a drafted room side plays under."""
    if side is None:
        return None
    return CapSideOut(team=side.name, crest=_side_crest(side),
                      kit=_kit_out(_kit_by_short(kits, side)) if kits else None,
                      you=side is yours)


def _replay_season_or_400(state: str, cursor: season_session.MoveCursor
                           ) -> season_session.SeasonReplay:
    """Gated on `playable`, not just `squad_complete` -- a completed draft whose own
    arrangement still fails a rule (should not happen once every pick is forward-checked,
    but is checked rather than assumed) is not a squad that can take the field. A bad
    move recorded against `cursor` (wrong type, out of range) surfaces as `sess.
    InvalidState` from deep inside the replay -- caught here and reported as a 400, the
    same convention every other `InvalidState` in this file already gets (the draft's
    own `pick()` route, for one), rather than a new one invented just for this route."""
    draft_state, _ = season_session.decode_full(state)
    if auction_session.is_auction_state(draft_state):
        try:
            return season_session.replay_season(STATE["deck"], STATE["model"], draft_state,
                                                 cursor)
        except sess.InvalidState as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    player = _load(draft_state)
    if not player.squad_complete:
        raise HTTPException(status_code=409,
                            detail=f"{len(player.picks)} of {TWELVE_SIZE} picks made")
    if not player.playable:
        raise HTTPException(status_code=409, detail="; ".join(player.errors))
    deck, model = STATE["deck"], STATE["model"]
    try:
        return season_session.replay_season(deck, model, draft_state, cursor)
    except sess.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/season/{state}", response_model=SeasonProgressOut)
def season(state: str) -> SeasonProgressOut:
    """A full campaign: fourteen league matches, a table, then the playoffs -- for
    every match that is not the tracked human's own, pre-computed and instant, exactly
    as always. For the human's own matches, a real toss and a break-time Impact choice
    now pause the replay (`game.season.NeedToss`/`NeedImpact`) until `state` carries an
    answer -- read-only here, so a slow-polling or reloading client always sees
    wherever the season has actually gotten to, never a stale snapshot.

    `state` is `"{draft_state}~{season_moves}"` (`web/season_session.py`); a bare draft
    state (no `~`) is read as zero season moves, exactly the string the draft flow
    already hands back the moment a squad completes, so this route needs no separate
    "start the season" step.
    """
    draft_state, season_moves = season_session.decode_full(state)
    replay = _replay_season_or_400(state, season_session.recorded_moves(season_moves))
    return _season_progress_out(state, replay)


class TossIn(BaseModel):
    elects: Literal["bat", "bowl"]


class ImpactIn(BaseModel):
    slot: int | None = Field(
        default=None, ge=1, le=XI_SIZE,
        description="1-11: swap this member of your drafted XI out for the Impact "
                    "Player. null = decline")


class SkipIn(BaseModel):
    scope: Literal["this_match", "group_stage", "tournament"]


@app.post("/api/season/{state}/toss", response_model=SeasonProgressOut)
def season_toss(state: str, body: TossIn) -> SeasonProgressOut:
    """Only valid while a toss is actually pending -- `_replay_season_or_400` turns a
    submission at the wrong point (already answered, or not your side's toss to call)
    into a 400 via the cursor's own type-check, never a 500."""
    draft_state, season_moves = season_session.decode_full(state)
    cursor = season_session.recorded_moves(season_moves + (TossElect(body.elects),))
    replay = _replay_season_or_400(state, cursor)
    new_state = season_session.encode_full(draft_state, tuple(cursor.emitted))
    return _season_progress_out(new_state, replay)


@app.post("/api/season/{state}/impact", response_model=SeasonProgressOut)
def season_impact(state: str, body: ImpactIn) -> SeasonProgressOut:
    draft_state, season_moves = season_session.decode_full(state)
    cursor = season_session.recorded_moves(season_moves + (ImpactPick(body.slot),))
    replay = _replay_season_or_400(state, cursor)
    new_state = season_session.encode_full(draft_state, tuple(cursor.emitted))
    return _season_progress_out(new_state, replay)


@app.post("/api/season/{state}/skip", response_model=SeasonProgressOut)
def season_skip(state: str, body: SkipIn) -> SeasonProgressOut:
    """One mechanism behind all three bypasses (and `SIM_MODE='whole'`, which just
    calls `scope="tournament"` immediately instead of polling first): auto-resolve
    the declared default toss/Impact answer for whichever fixtures `scope` covers,
    recording a real move for each one rather than an ephemeral request flag -- so
    the resulting `state` alone replays the exact same completed matches again."""
    draft_state, season_moves = season_session.decode_full(state)
    if body.scope == "this_match":
        probe = _replay_season_or_400(state, season_session.recorded_moves(season_moves))
        if probe.complete:
            raise HTTPException(status_code=409, detail="the season is already complete")
        cursor = season_session.skip_this_match(season_moves, probe.pending_human_match_no)
    elif body.scope == "group_stage":
        cursor = season_session.skip_group_stage(season_moves)
    else:
        cursor = season_session.skip_tournament(season_moves)
    replay = _replay_season_or_400(state, cursor)
    new_state = season_session.encode_full(draft_state, tuple(cursor.emitted))
    return _season_progress_out(new_state, replay)


@app.post("/api/season/{state}/save", response_model=SaveResultOut)
def season_save(state: str, request: Request) -> SaveResultOut:
    """Explicit, client-triggered save -- never a side effect of a GET/replay, per A62.
    `state` is already the season's own natural key (unique per completed season, since
    it's the draft state plus every recorded move), so it doubles as the idempotency key
    with no signing needed: a forged state either fails `_replay_season_or_400` with the
    existing 400/409, or replays to a real, legal, completed season -- there is nothing
    to gain by forging one."""
    account_id = _current_account_id(request)
    if account_id is None:
        raise HTTPException(status_code=401, detail="sign in to save your season")
    draft_state, season_moves = season_session.decode_full(state)
    replay = _replay_season_or_400(state, season_session.recorded_moves(season_moves))
    if not replay.complete:
        raise HTTPException(status_code=409, detail="season not complete")
    yours = replay.yours
    all_twelve = list(yours.xi) + ([yours.impact] if yours.impact is not None else [])
    squad = [_journey_entry(c, replay.stats) for c in all_twelve]
    champion = replay.season.champion is yours
    # Already computed for the journey card -- 028 just stops us throwing it away.
    j = replay.journey
    with _db() as conn:
        saved = accounts.save_game_result(
            conn, account_id, "solo", state, champion, squad,
            matches_played=j.played, matches_won=j.won)
    return SaveResultOut(saved=saved, already_saved=not saved)


def _phase_out(phases: dict) -> list[PhaseSplitOut]:
    return [PhaseSplitOut(phase=p, label=analysis.PHASE_LABEL[p],
                          overs_range=analysis.PHASE_OVERS[p], runs=s.runs,
                          wickets=s.wickets, overs=s.overs, balls=s.balls, run_rate=s.run_rate,
                          balls_per_wicket=s.balls_per_wicket, fours=s.fours,
                          sixes=s.sixes, boundary_share=s.boundary_share)
            for p, s in ((p, phases[p]) for p in analysis.PHASES)]


def _style_out(style_phases: dict) -> list[StyleSplitOut]:
    return [StyleSplitOut(phase=p, phase_label=analysis.PHASE_LABEL[p],
                          overs_range=analysis.PHASE_OVERS[p],
                          style=s, style_label=analysis.STYLE_LABEL[s],
                          overs=cell.overs, runs=cell.runs, wickets=cell.wickets,
                          economy=cell.economy, balls_per_wicket=cell.balls_per_wicket)
            for p in analysis.PHASES for s in analysis.STYLES
            for cell in (style_phases[p][s],)]


def _split_out(s: analysis.InningsSplit) -> InningsSplitOut:
    return InningsSplitOut(innings=s.innings, runs=s.runs, wins=s.wins,
                           average=s.average, win_rate=s.win_rate)


def _crests_by_short(results) -> dict[str, str]:
    """side.short -> crest, for Season Analysis, whose rows name a side only by its short
    label ("DD 2017"). A label shared by two sides with DIFFERENT crests maps to nothing:
    showing either would put one side's crest on the other's figures."""
    seen: dict[str, str | None] = {}
    for r in results:
        for side in (r.home, r.away):
            crest = _side_crest(side)
            if side.short in seen and seen[side.short] != crest:
                seen[side.short] = None
                continue
            seen.setdefault(side.short, crest)
    return {short: crest for short, crest in seen.items() if crest}


def _analysis_out(a: analysis.SeasonAnalysis, results=()) -> AnalysisOut:
    crests = _crests_by_short(results)
    bars = lambda ms: [OverBarOut(over=b.over, runs=b.runs, wickets=b.wickets,
                                  innings=b.innings, average_runs=b.average_runs,
                                  fours=b.fours, sixes=b.sixes)
                       for b in ms]
    lead = lambda ls: [AnalysisLeaderOut(name=x.name, value=x.value, detail=x.detail,
                                         team=x.team, crest=crests.get(x.team)) for x in ls]
    return AnalysisOut(
        fixtures=a.fixtures, innings=a.innings, overs_logged=a.overs_logged,
        phases=_phase_out(a.phases), your_phases=_phase_out(a.your_phases),
        manhattan=bars(a.manhattan), your_manhattan=bars(a.your_manhattan),
        top_scorers=lead(a.top_scorers), top_wickets=lead(a.top_wickets),
        best_economy=lead(a.best_economy), best_strike=lead(a.best_strike),
        best_over=a.best_over, highest_innings=a.highest_innings,
        death_bowlers=[PhaseBowlerOut(name=b.name, person_id=b.person_id, team=b.team,
                                      crest=crests.get(b.team), overs=b.overs,
                                      runs=b.runs, wickets=b.wickets, economy=b.economy)
                       for b in a.death_bowlers],
        powerplay_bowlers=[PhaseBowlerOut(name=b.name, person_id=b.person_id, team=b.team,
                                      crest=crests.get(b.team), overs=b.overs,
                                          runs=b.runs, wickets=b.wickets, economy=b.economy)
                           for b in a.powerplay_bowlers],
        bat_first=_split_out(a.bat_first), chasing=_split_out(a.chasing),
        positions=[PositionRowOut(position=r.position, runs=r.runs, balls=r.balls,
                                  outs=r.outs, innings=r.innings, average=r.average,
                                  strike_rate=r.strike_rate, fours=r.fours,
                                  sixes=r.sixes) for r in a.positions],
        best_averages=lead(a.best_averages),
        total_runs=a.total_runs, total_fours=a.total_fours, total_sixes=a.total_sixes,
        boundary_runs=a.boundary_runs, boundary_share=a.boundary_share,
        most_sixes=lead(a.most_sixes), most_fours=lead(a.most_fours),
        your_total_runs=a.your_total_runs, your_total_fours=a.your_total_fours,
        your_total_sixes=a.your_total_sixes, your_boundary_runs=a.your_boundary_runs,
        your_boundary_share=a.your_boundary_share,
        your_most_sixes=lead(a.your_most_sixes), your_most_fours=lead(a.your_most_fours),
        style_phases=_style_out(a.style_phases),
        unknown_style_overs=sum(a.style_phases[p]["unknown"].overs
                                for p in analysis.PHASES))


@app.get("/api/season/{state}/analysis", response_model=AnalysisOut)
def season_analysis_route(state: str) -> AnalysisOut:
    """Read-only and stateless like every other season route -- the same replay, read a
    second way. Available only once the season is complete: a Manhattan built from four
    played fixtures would be a chart of who happened to bat first, not of a season."""
    _, season_moves = season_session.decode_full(state)
    replay = _replay_season_or_400(state, season_session.recorded_moves(season_moves))
    if not replay.complete:
        raise HTTPException(status_code=409, detail="season not complete")
    s = replay.season
    results = s.results + s.playoffs
    return _analysis_out(analysis.season_analysis(results, track=replay.yours), results)


@app.get("/api/twelve/{state}")
def twelve(state: str) -> dict:
    """The final twelve as the DRAFTER arranged it -- not an algorithmic pick. [A72]
    Replaces `/api/xi`; no alias is kept, since the shape changed too much for a silent
    redirect to be safe. [A73] No bench any more -- every drafted player already occupies
    a slot, by construction."""
    s = _load(state)
    if not s.squad_complete:
        raise HTTPException(status_code=409, detail="squad is not full")
    all_twelve = [c for c in s.order if c is not None]
    if s.impact is not None:
        all_twelve.append(s.impact)
    return {
        "order": [None if c is None else _card(c).model_dump() for c in s.order],
        "impact": None if s.impact is None else _card(s.impact).model_dump(),
        "errors": list(s.errors),
        "overseas": overseas_status(all_twelve),
    }


# --- short-lived, per-request database access ----------------------------------------
#
# Everything below (rooms, and now accounts/auth) shares one connection helper. The
# solo draft/season routes never touch this at all -- their whole deck/model is loaded
# once at boot (`lifespan`, DIRECT_URL) and held in `STATE` for the process's life.

# A per-request transaction on a connection this thread KEEPS between requests, against
# the POOLED endpoint -- `web.db` owns the lifetime and explains at length why it is a
# thread-local cache rather than a `psycopg_pool` (a pool's background maintenance thread
# does not run while a Lambda is frozen, so its idea of which connections are fresh is
# precisely the thing that cannot be trusted). Unlike the boot-time DIRECT_URL load (one
# connection, once, for the process's whole life), these are still many short
# transactions, which is what PgBouncer transaction-mode pooling exists for.
#
# Originally room-only -- hence every caller's own variable name, `conn`, rather than
# anything room-specific -- and the accounts/auth routes reuse it unchanged.
#
# `lock_timeout` is deliberately NOT set here. It was a `SET` statement on this
# connection, a full round trip to a remote database on every request, including the
# read-only polls that never take a lock at all and are the overwhelming majority of
# traffic. Folding it into the connection's startup options does not work: Neon's pooled
# endpoint is PgBouncer, which rejects `lock_timeout` as a startup parameter outright
# ("unsupported startup parameter in options") -- tried against the real database and
# refused, rather than reasoned about. It now lives in `rooms._load_room`, issued as
# `SET LOCAL` on the locking path only, which is both cheaper and better targeted since
# that call is the only place a lock is ever waited on. `SET LOCAL` rather than `SET`
# matters more than ever now that connections are reused: a session-level setting
# outlives the transaction that set it, and this connection now has a long life ahead.
_db = db.connection


def _current_account_id(request: Request) -> int | None:
    token = request.cookies.get(auth.COOKIE_NAME)
    if token is None:
        return None
    return auth.verify_session_cookie(token)


def _set_session_cookie(request: Request, response: Response, account_id: int,
                        fingerprint: str = "") -> None:
    # `secure` from the REQUEST's own scheme, not hardcoded -- local `uvicorn` over
    # plain HTTP still gets a cookie the browser will send back; Vercel (always HTTPS)
    # gets a secure one automatically, no separate env flag needed.
    response.set_cookie(
        auth.COOKIE_NAME, auth.make_session_cookie(account_id, fingerprint),
        max_age=auth.SESSION_MAX_AGE_S, httponly=True, samesite="lax",
        secure=(request.url.scheme == "https"), path="/",
    )


# --- the auction [A136] -------------------------------------------------------------------
#
# Single player, stateless like the draft: the state string is the whole auction, and every
# request replays it (~0.3s). The computer teams' ceilings never leave the server -- a
# human sees only the bidding, exactly as much as a real auction room would show them.

_SET_NAMES = {"M": "Marquee", "BA": "Batters", "AL": "All-rounders", "WK": "Wicketkeepers",
              "FA": "Fast bowlers", "SP": "Spinners", "BO": "Bowlers"}


def _set_label(code: str) -> str:
    prefix = code.rstrip("0123456789")
    name = _SET_NAMES.get(prefix)
    if name is None and prefix.startswith("U") and prefix[1:] in _SET_NAMES:
        # [A370] a mini auction's uncapped sets (UBA1, UAL2...; game.auction.mini_catalogue)
        name = "Uncapped " + _SET_NAMES[prefix[1:]].lower()
    return f"{name or prefix} · set {code[len(prefix):]}"


class AuctionTeamOut(BaseModel):
    short: str
    franchise: str
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    purse: int = Field(description="lakh")
    players: int
    overseas: int
    human: bool
    retained: int = 0
    rtm: int = Field(default=0, description="Right to Match cards left")
    owner: str | None = Field(default=None, description="auction rooms: the person bidding")
    size: int | None = Field(default=None, description="[A297] this team's squad limit, "
                             "where teams' limits differ")


class AuctionBidOut(BaseModel):
    team: str
    price: int


class AuctionSaleOut(BaseModel):
    lot: int = Field(description="0-based catalogue index; -1 for a player from the register")
    round: str
    set_code: str
    name: str
    season_year: int | None
    franchise: str | None
    crest: str | None = Field(default=None, description="the franchise's crest image for that season; null for a side that is no single franchise")
    rating: int | None
    base: int
    team: str | None = Field(description="buyer's short name; null means unsold")
    price: int
    bids: list[AuctionBidOut]
    rtm_holder: str | None = Field(default=None, description="who played a Right to Match")
    rtm_hammer: int | None = None
    rtm_raised: int | None = None
    rtm_matched: bool | None = None
    whispers: list[str] = Field(default=[], description="[A232] what the floor muttered "
                                "after this lot: lines that first became true with it")


class AuctionLotOut(BaseModel):
    lot: int
    lots_total: int
    round: str
    set_code: str
    set_label: str
    base: int
    card: CardOut
    upcoming: list[str] = Field(description="the rest of this set, in order")
    note: str | None = Field(default=None, description="[A297] the 2027 auction: what this "
                             "player's card rests on -- a projection, or no IPL record")
    profile: "MiniProfileOut | None" = Field(default=None, description="[A359] the 2027 "
                                             "auction's lot card: the official list's facts, "
                                             "his figures as counts, and his card's colours")


class MiniFigureOut(BaseModel):
    """[A359] One competition's figures, counts only (the page works out the rates)."""
    comp: str
    label: str
    season: str
    team: str = ""
    m: int
    inn: int
    runs: int
    balls: int
    outs: int
    hs: int
    hs_no: bool
    fifties: int
    hundreds: int
    wkts: int
    bowled: int
    conceded: int
    best: str = ""


class MiniColoursOut(BaseModel):
    team: str
    deep: str
    ink: str


class MiniProfileOut(BaseModel):
    country: str
    code: str
    state: str = ""
    batting: str = ""
    bowling: str = ""
    specialism: str = ""
    team_2026: str = ""
    crest: str | None = None
    test: int = 0
    odi: int = 0
    t20i: int = 0
    ipl: int = 0
    capped: str = Field(default="", description="the list's own word: Capped, Uncapped or Associate")
    age: float | None = None
    status: str | None = None
    set: str | None = None
    colours: MiniColoursOut
    figures: list[MiniFigureOut] = []


class AuctionSquadOut(BaseModel):
    card: CardOut
    price: int
    retained: bool = False
    legend: bool = False           # [A215] a career legend the player brought, free
    how: Literal["retained", "legend", "bought", "rtm", "fill", "traded"] = Field(
        default="bought", description="[A353] how he came to the squad, for the squad sheet")


class AuctionPoolOut(BaseModel):
    index: int
    card: CardOut


class AuctionRtmOut(BaseModel):
    kind: Literal["rtm_use", "rtm_match", "rtm_raise"]
    # (rtm_watch is the room phase for everyone NOT deciding; `kind` stays the real one)
    price: int = Field(description="the hammer (use, raise) or the winner's raise (match)")
    other: str = Field(description="the winner (use, match) or the card's holder (raise)")
    max_raise: int | None = Field(default=None, description="rtm_raise: your reserve limit")
    deciding: str | None = Field(default=None, description="rooms: whose decision it is")


class TradePlayerOut(BaseModel):
    """[A174] One player on a trade-window squad."""
    person_id: str
    card: CardOut
    price: int = Field(description="what his current team paid, in lakh -- before a mini "
                       "auction, his salary [A350]")
    tradeable: bool = Field(description="false for a player who arrived in a trade")


class TradeSideOut(BaseModel):
    """A team in the trade window: yours, or a partner you may trade with."""
    short: str
    franchise: str
    crest: str | None = None
    owner: str | None = None
    player_id: str | None = Field(default=None, description="the partner's seat, to offer to")
    trades_left: int
    ready: bool
    overseas: int
    squad: list[TradePlayerOut]
    purse: int | None = Field(default=None, description="[A350] before a mini auction: the "
                              "purse left, in lakh, which a cash trade or a swap moves")


class TradeOfferOut(BaseModel):
    n: int
    from_short: str
    to_short: str
    give: CardOut = Field(description="what the offering side gives")
    get: CardOut | None = Field(description="what the offering side asks for; null for a "
                                "cash offer before a mini auction [A350]")
    cash: int | None = Field(default=None, description="[A350] a cash offer: the salary the "
                             "other side would pay, in lakh")
    status: Literal["open", "accepted", "declined", "withdrawn", "void"]
    yours: bool = Field(description="you made it (else it was made to you)")
    delta_you: float | None = Field(default=None, description="your best twelve's change, "
                                    "rating points per player, if it goes through")
    delta_them: float | None = None


class TradeWindowOut(BaseModel):
    you: TradeSideOut
    partners: list[TradeSideOut]
    offers: list[TradeOfferOut] = Field(description="offers you made or received")
    per_team: int = room_auction.TRADES_PER_TEAM     # [A311] three in a Pro room
    max_open: int = room_auction.MAX_OPEN_OFFERS
    seconds: int = room_auction.TRADE_SECONDS
    before: bool = Field(default=False, description="[A350] the window before a mini "
                         "auction: cash offers allowed, money instead of rating changes")


class TradeOut(BaseModel):
    """[A174] A completed trade, announced to the whole room."""
    n: int
    a_short: str
    a_franchise: str
    a_crest: str | None = None
    a_owner: str | None = None
    a_gave: CardOut
    b_short: str
    b_franchise: str
    b_crest: str | None = None
    b_owner: str | None = None
    b_gave: CardOut | None = Field(description="null when b paid cash [A350]")
    cash: int | None = Field(default=None, description="[A350] the salary b paid, in lakh")


class PreRetainPlayerOut(BaseModel):
    person_id: str
    card: CardOut
    salary: int = Field(description="in lakh: what releasing him refunds, or re-signing him costs")


class PreRetainOut(BaseModel):
    """[A350] Your retention before a mini auction: keep or release your squad, re-sign your
    franchise's released players. The server checks the same limits again on submit."""
    squad: list[PreRetainPlayerOut]
    released: list[PreRetainPlayerOut] = Field(description="players your franchise released "
                                               "after 2026, each at his 2026 salary")
    purse: int
    squad_size: int
    overseas_cap: int
    squad_min: int
    min_price: int = auction.MIN_PRICE
    seconds: int = room_auction.RETAIN_SECONDS
    submitted: bool = False
    release: list[str] = Field(default=[], description="[A363] your retention as made, so it "
                               "can be changed before the bidding")
    resign: list[str] = []


class BriefOut(BaseModel):
    """[A232] One of the board's three targets, and where it stands."""
    key: str
    kind: Literal["squad", "money", "season"]
    text: str
    state: Literal["open", "met", "missed"]
    progress: str = ""


class BandSupplyOut(BaseModel):
    """[A291] Catalogue players nobody has bought yet, in one batting band (A76)."""
    band: Literal["top", "middle", "finisher", "tail"]
    available: int
    good: int = Field(description=f"of them, rated {auction.QUALITY_MARK} or more")


def _supply_out(a) -> list[BandSupplyOut]:
    names = ("top", "middle", "finisher", "tail")
    hidden = _ratings_hidden()       # [A298] a count of 85+ players is a rating too
    return [BandSupplyOut(band=names[b], available=n, good=0 if hidden else g)
            for b, (n, g) in enumerate(auction.band_supply(a))]


class AccelSetOut(BaseModel):
    """[A370] One set, for the host's choice of where the accelerated auction starts."""
    code: str
    label: str
    players: int


class AccelOut(BaseModel):
    """[A370] The accelerated auction by nomination, as one seat sees it. Nobody else's
    names are ever sent: only how many people are done."""
    after: str = Field(description="the set after which it starts")
    after_label: str
    stage: str = Field(description="main | gate | nominate | bidding | done")
    window: int = Field(description="windows of names opened so far")
    seconds: list[int] = Field(description="the host's choices of time limit")
    default_seconds: int
    max_names: int
    nominable: int = Field(default=0, description="players who may be named now")
    your_names: list[str] = Field(default=[], description="person ids you have named")
    you_done: bool = False
    you_name: bool = Field(default=False, description="you have a list to make now")
    done: int = Field(default=0, description="people finished naming")
    people: int = Field(default=0, description="people naming")
    rounds: list[int] = Field(default=[], description="players named in each round so far")
    called: int = Field(default=0, description="this round's list: players called so far")


class AuctionOut(BaseModel):
    state: str
    phase: Literal["retain", "bid", "rtm_use", "rtm_match", "rtm_raise", "rtm_watch", "fill",
                   "trade", "twelve", "ready", "wait", "complete", "pretrade", "preretain",
                   "gate", "accel_gate", "nominate"]      # [A370] the accelerated auction
    mega: bool = False
    pre_auction: bool = Field(default=False, description="[A363] a room before its bidding: "
                              "no clock, retentions can be changed, the host starts the bidding")
    your_retention: list[int] | None = Field(default=None, description="[A363] indexes into "
                                             "retention_pool of the retention you have made, "
                                             "while it can still be changed")
    pre_stage: str | None = Field(default=None, description="[A363] before the bidding: "
                                  "pretrade, retain, preretain or gate")
    mini: bool = Field(default=False, description="[A297] the 2027 mini auction: real "
                       "retained squads and purses, and the official list [A356]")
    you: str
    franchise: str
    lot: AuctionLotOut | None = None
    bids: list[AuctionBidOut] = []
    leader: str | None = None
    price: int | None = None
    next_price: int | None = None
    your_bid: int | None = Field(default=None, description="your open ceiling on this lot")
    max_bid: int = 0
    can_bid: bool = False
    teams: list[AuctionTeamOut] = []
    squad: list[AuctionSquadOut] = []
    recent: list[AuctionSaleOut] = Field(default=[], description="the latest sales, newest last")
    sold: int = 0
    top_price: int | None = Field(default=None, description="the highest price paid for "
                                  "anyone so far; null until somebody is sold")
    rtm: AuctionRtmOut | None = None
    retention_pool: list[AuctionPoolOut] = []
    retention_lost: list[str] = Field(default=[], description="rooms: legends you claimed "
                                      "that went to a franchise with a better season of his")
    retention_slabs: list[int] = list(auction.RETENTION_SLABS)
    rtm_places: int = auction.RTM_PLACES
    rtm_cards: int = Field(default=auction.RTM_PLACES, description="[A331] most Right to "
                           "Match cards a team may hold (a house rule); never more than "
                           "rtm_places less the retentions")
    fill_options: list[CardOut] = []
    you_done: bool = Field(default=False, description="auction rooms: you have passed or "
                           "set a limit on this lot, so the room is not waiting on you")
    your_limit: int | None = Field(default=None, description="auction rooms: your limit")
    you_skipping: str | None = Field(default=None, description="auction rooms [A170]: 'set' "
                                     "or 'all' when an earlier Skip is passing this lot for "
                                     "you; a bid or limit cancels it")
    waiting_on: list[str] = Field(default=[], description="auction rooms: who is deciding")
    paused: bool = Field(default=False, description="auction rooms [A249]: the host has "
                         "paused the room; every move but the host's resume is refused")
    paused_left: float | None = Field(default=None, description="auction rooms [A249]: "
                                      "seconds that were left on the clock when it paused")
    speed: str | None = Field(default=None, description="auction rooms [A369]: the host's "
                              "speed -- quick, standard or relaxed")
    lot_seconds: int | None = Field(default=None, description="auction rooms [A369]: how long "
                                    "a lot waits for its first bid, from the next lot")
    bid_window: int | None = Field(default=None, description="auction rooms [A369]: how long "
                                   "a bid leaves everyone to answer it")
    suggestion: list[int] | None = Field(
        default=None, description="squad indexes: eleven in batting order, then Impact")
    twelve: list[int] | None = None
    squad_size: int = auction.SQUAD_SIZE
    squad_overseas_cap: int = auction.SQUAD_OVERSEAS_CAP
    squad_min: int | None = Field(default=None, description="[A297] the squad a mini auction "
                                  "must reach; null where every place must be filled")
    purse_total: int = auction.PURSE
    squad_final: bool = Field(default=False, description="[A353] the bidding and fill round "
                              "are over, so your squad is final: what the squad sheet waits for")
    you_finished: bool = Field(default=False, description="[A377] auction rooms: you have "
                               "finished your own auction")
    finished: list[str] = Field(default=[], description="[A377] auction rooms: the teams "
                                "whose people have finished their auction")
    can_unfinish: bool = Field(default=False, description="[A377] lots are still being sold, "
                               "so a finished person may come back")
    can_finish: bool = Field(default=False, description="[A377] you may finish your own "
                             "auction now")
    trade: TradeWindowOut | None = Field(default=None, description="[A174] auction rooms: "
                                         "the trade window, while it is open")
    pre_retain: PreRetainOut | None = Field(default=None, description="[A350] a mini room's "
                                            "retention before the auction, while it is yours")
    trades: list[TradeOut] = Field(default=[], description="[A174] every trade completed "
                                   "in this room, in order -- for the announcements")
    brief: list[BriefOut] = Field(default=[], description="[A232] the board's three targets "
                                  "for your franchise; story only, they change nothing")
    band_supply: list[BandSupplyOut] = Field(default=[], description="[A291] who is still to "
                                             "be had in each batting band")
    quality_mark: int = auction.QUALITY_MARK
    ratings_hidden: bool = Field(default=False, description="[A298] the mini auction shows "
                                 "no ratings, skills or quality counts")
    accel: AccelOut | None = Field(default=None, description="[A370] a mini room with the "
                                   "accelerated auction by nomination")


# `RoomStateOut` refers to `AuctionOut` before it is defined; resolve that now it exists.
RoomStateOut.model_rebuild()


def _sale_out(r, sale: auction.Sale, whispers: list[str] | None = None) -> AuctionSaleOut:
    teams = r.auction.teams
    c = sale.lot.card
    return AuctionSaleOut(
        lot=sale.lot.index, round=sale.round, set_code=sale.lot.set_code, name=c.name,
        season_year=c.season_year, franchise=c.franchise,
        crest=crest_url(c.franchise, c.season_year),
        rating=None if _ratings_hidden() else c.display, base=sale.lot.base, team=teams[sale.winner].short if sale.winner is not None else None,
        price=sale.price, bids=[AuctionBidOut(team=teams[b.team].short, price=b.price)
                                for b in sale.bids],
        rtm_holder=teams[sale.rtm.holder].short if sale.rtm else None,
        rtm_hammer=sale.rtm.hammer if sale.rtm else None,
        rtm_raised=sale.rtm.raised_to if sale.rtm else None,
        rtm_matched=sale.rtm.matched if sale.rtm else None,
        whispers=whispers or [])


def _recent(r, whispers: dict[int, list[str]]) -> list[AuctionSaleOut]:
    """The latest 25 sales, each carrying the floor's whispers that followed it [A232]."""
    sales = r.auction.sales
    start = max(0, len(sales) - 25)
    return [_sale_out(r, s, whispers.get(start + i)) for i, s in enumerate(sales[start:])]


def _brief_out(statuses) -> list[BriefOut]:
    return [BriefOut(key=t.key, kind=t.kind, text=t.text, state=t.state, progress=t.progress)
            for t in statuses]


# The fill round sends this many options, best first. It was 40, which was fine for a list
# read top-down and wrong once the screen could filter by role: forty best-rated options
# can hold no keeper at all, so "show me keepers" came back empty while the register held
# dozens. Each option is one small card.
FILL_OPTIONS_SHOWN = 250

# The retention screen shows at most this many of a franchise's seasons -- the strongest,
# which is where every sensible retention is, rather than all ~400 of Mumbai's.
RETENTION_POOL_SHOWN = 150


def _lot_out(r: auction_session.Replay) -> AuctionLotOut:
    a, lot = r.auction, r.lot
    same_set = [x for x in a.lots if x.set_code == lot.set_code and x.index > lot.index]
    if r.round_no == 1:     # the accelerated round revisits the unsold, not a set
        same_set = []
    return AuctionLotOut(
        lot=lot.index, lots_total=len(a.lots), round=auction.ROUNDS[r.round_no],
        set_code=lot.set_code, set_label=_set_label(lot.set_code), base=lot.base,
        card=_card(lot.card), upcoming=[x.card.name for x in same_set],
        note=auction_session.mini_preset().notes.get(lot.card.person_id) if r.mini else None,
        profile=_mini_profile(auction_session.mini_preset(), lot.card) if r.mini else None)


def _mini_profile(preset, card) -> "MiniProfileOut | None":
    """[A359] The 2027 lot card's facts, or None for a player not on the official list."""
    from web.mini_card import lot_profile
    p = lot_profile(preset, card.person_id)
    return MiniProfileOut(**p) if p else None


def _top_price(a) -> int | None:
    """Over EVERY sale, not the 25 in `recent`, so "most expensive so far" is the auction's
    record and not merely the last page's."""
    return max((s.price for s in a.sales if s.winner is not None), default=None)


def _auction_out(r: auction_session.Replay) -> AuctionOut:
    with _mini_view(r.mini):
        out = _auction_shown(r)
    out.ratings_hidden = r.mini
    out.squad_final = r.phase in ("twelve", "complete")
    return out


def _auction_shown(r: auction_session.Replay) -> AuctionOut:
    if r.phase == "retain":
        return AuctionOut(
            state=r.state, phase="retain", mega=True, you=r.short, franchise=r.franchise,
            max_bid=auction.PURSE,
            retention_pool=[AuctionPoolOut(index=i, card=_card(c))
                            for i, c in enumerate(r.retention_pool[:RETENTION_POOL_SHOWN])],
            brief=[BriefOut(key=t.key, kind=t.kind, text=t.text, state="open")
                   for t in auction_report.board_brief(STATE["deck"], r.seed, r.short, True)])
    a, you = r.auction, r.you
    out = AuctionOut(
        state=r.state, phase=r.phase, mega=r.mega, mini=r.mini, you=you.short,
        franchise=you.franchise, max_bid=you.max_bid(),
        squad_size=you.squad_size, squad_overseas_cap=you.overseas_cap, squad_min=you.squad_min,
        # [A297] a mini auction's purses differ: bars are drawn against the largest
        purse_total=(max(auction_session.mini_preset().purse.values()) if r.mini else auction.PURSE),
        teams=[AuctionTeamOut(short=t.short, franchise=t.franchise, crest=crest_url(t.franchise),
                              purse=t.purse,
                              players=len(t.squad), overseas=t.overseas, human=t.human,
                              retained=t.retained, rtm=t.rtm,
                              size=t.squad_size if r.mini else None)
               for t in a.teams],
        squad=[AuctionSquadOut(card=_card(c), price=p, retained=i < you.retained, how=h)
               for i, (c, p, h) in enumerate(zip(you.squad, you.paid,
                                                 auction.acquisitions(a, you)))],
        recent=_recent(r, auction_report.whispers(a)),
        sold=sum(1 for s in a.sales if s.winner is not None),
        top_price=_top_price(a),
        band_supply=_supply_out(a),
        # [A297] the board's brief is written for an auction from scratch; a mini auction's
        # squads are already built, so it has none
        brief=[] if r.mini else _brief_out(auction_report.judge(
            auction_report.board_brief(STATE["deck"], r.seed, r.short, r.mega), a, you)),
    )
    if r.phase in ("rtm_use", "rtm_match", "rtm_raise"):
        out.lot = _lot_out(r)
        # The bidding that ended in the hammer this question is about.
        out.bids = [AuctionBidOut(team=a.teams[b.team].short, price=b.price)
                    for b in r.preview()]
        out.rtm = AuctionRtmOut(kind=r.phase, price=r.rtm_price, other=r.rtm_other.short,
                                max_raise=you.max_bid() if r.phase == "rtm_raise" else None)
    elif r.phase == "bid":
        lot = r.lot
        out.lot = _lot_out(r)
        log = r.preview()
        out.bids = [AuctionBidOut(team=a.teams[b.team].short, price=b.price) for b in log]
        out.leader = a.teams[log[-1].team].short if log else None
        out.price = log[-1].price if log else None
        out.next_price = auction.next_price(out.price) if log else lot.base
        out.your_bid = r.open_ceiling
        out.can_bid = you.max_bid() >= out.next_price
    elif r.phase == "fill":
        out.fill_options = [_card(c) for c in r.fill_options[:FILL_OPTIONS_SHOWN]]
    if r.suggestion is not None:
        order, impact = auction_session.twelve_indexes(r, r.suggestion)
        out.suggestion = order + [impact]
    if r.twelve is not None:
        order, impact = auction_session.twelve_indexes(r, r.twelve)
        out.twelve = order + [impact]
    return out


class AuctionCatalogueLotOut(BaseModel):
    lot: int
    name: str
    rating: int | None
    kind: str
    overseas: bool | None
    franchise: str | None
    season_year: int | None
    positions: list[int] = Field(default_factory=list,
                                 description="[A275] batting numbers this season (A76)")
    base: int = Field(description="lakh")
    status: str = Field(description="sold | unsold | current | upcoming")
    history: str | None = Field(default=None, description="[A298] mini auction: played | "
                                "unsold | new | idle, shown in place of the rating")
    team: str | None = Field(default=None, description="buyer's short code, when sold")
    price: int | None = Field(default=None, description="lakh, when sold")


class AuctionCatalogueSetOut(BaseModel):
    code: str
    label: str
    current: bool
    lots: list[AuctionCatalogueLotOut]


class AuctionCatalogueOut(BaseModel):
    """[A172] Every set in the order it is called, with its players. Its own route rather
    than more fields on AuctionOut: a room polls that every second, and this is ~260 rows
    nobody needs until they press the button."""
    sets: list[AuctionCatalogueSetOut]
    current_set: str | None
    band_supply: list[BandSupplyOut] = []
    quality_mark: int = auction.QUALITY_MARK
    ratings_hidden: bool = False


def _catalogue_out(a: auction.Auction | None, lot: auction.Lot | None,
                   phase: str) -> AuctionCatalogueOut:
    if a is None:          # a single-player auction still choosing retentions has none yet
        return AuctionCatalogueOut(sets=[], current_set=None)
    last = {x.lot.index: x for x in a.sales}      # a lot unsold in round one may sell later
    live = lot.index if (lot is not None and (phase == "bid" or phase.startswith("rtm"))) \
        else None
    sets: list[AuctionCatalogueSetOut] = []
    for x in a.lots:
        if not sets or sets[-1].code != x.set_code:
            sets.append(AuctionCatalogueSetOut(code=x.set_code, label=_set_label(x.set_code),
                                               current=False, lots=[]))
        c, sale = x.card, last.get(x.index)
        if x.index == live:
            status = "current"
        elif sale is None:
            status = "upcoming"
        else:
            status = "sold" if sale.winner is not None else "unsold"
        sold = status == "sold"
        statuses = _MINI_VIEW.get()
        sets[-1].lots.append(AuctionCatalogueLotOut(
            lot=x.index, name=c.name, rating=None if statuses is not None else c.display,
            history=statuses.get(c.person_id) if statuses is not None else None,
            kind=_kind(c), overseas=c.overseas,
            franchise=c.franchise, season_year=c.season_year,
            positions=sorted(c.positions), base=x.base, status=status,
            team=a.teams[sale.winner].short if sold else None,
            price=sale.price if sold else None))
    current = lot.set_code if live is not None else None
    for st in sets:
        st.current = st.code == current
    return AuctionCatalogueOut(sets=sets, current_set=current, band_supply=_supply_out(a),
                               ratings_hidden=_ratings_hidden())


def _auction(fn, *args) -> AuctionOut:
    try:
        return _auction_out(fn(STATE["deck"], *args))
    except auction_session.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class AuctionStartIn(BaseModel):
    team: str
    seed: int | None = None
    mega: bool = Field(default=True, description="retentions and Right to Match (A138)")
    mini: bool = Field(default=False, description="[A297] the 2027 mini auction")


class AuctionRetainIn(BaseModel):
    picks: list[int] = Field(default=[], max_length=auction.MAX_RETENTIONS,
                             description="indexes into retention_pool")


class AuctionRtmIn(BaseModel):
    yes: bool
    price: int | None = Field(default=None, description="rtm_raise: your final raise")


class AuctionBidIn(BaseModel):
    ceiling: int = Field(ge=0, description="lakh; 0 = not interested")
    done: bool = False


class AuctionPassIn(BaseModel):
    scope: Literal["lot", "set", "all"]


class AuctionFillIn(BaseModel):
    index: int = Field(ge=0)


class AuctionTwelveIn(BaseModel):
    order: list[int] = Field(min_length=XI_SIZE, max_length=XI_SIZE)
    impact: int


@app.post("/api/auction", response_model=AuctionOut)
def auction_start(body: AuctionStartIn) -> AuctionOut:
    seed = body.seed if body.seed is not None else sess.new_seed()
    try:
        state = auction_session.new_state(seed, body.team, body.mega, body.mini)
    except auction_session.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _auction(auction_session.replay, state)


@app.get("/api/auction/{state}", response_model=AuctionOut)
def auction_get(state: str) -> AuctionOut:
    return _auction(auction_session.replay, state)


@app.get("/api/auction/{state}/sets", response_model=AuctionCatalogueOut)
def auction_sets(state: str) -> AuctionCatalogueOut:
    """[A172] The sets in calling order, with every player and how each lot went."""
    try:
        r = auction_session.replay(STATE["deck"], state)
    except auction_session.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with _mini_view(r.mini):
        return _catalogue_out(r.auction, r.lot, r.phase)


# --- the auction told as a story [A232] -------------------------------------------------------


class ReportClipOut(BaseModel):
    """A clipping from the morning-after paper. Plain text: the page escapes it."""
    key: str
    section: str
    headline: str
    dek: str
    body: list[str]
    crest: str | None = None
    tone: str = ""


class ReportTeamOut(BaseModel):
    rank: int
    short: str
    franchise: str
    crest: str | None = None
    human: bool
    you: bool = False
    owner: str | None = Field(default=None, description="auction rooms: the person")
    rating: float | None = Field(description="the best twelve's face value per player")
    batting: int | None = None
    bowling: int | None = None
    top_buy: CardOut | None = None
    top_price: int | None = None
    spent: int
    purse: int
    strength: str
    gap: str
    notes: list[str] = []


class AuctionReportOut(BaseModel):
    paper_name: str = auction_report.PAPER
    paper: list[ReportClipOut]
    teams: list[ReportTeamOut]
    brief: list[BriefOut]


class VerdictLineOut(BaseModel):
    card: CardOut
    price: int
    retained: bool
    legend: bool
    played: bool
    runs: int
    wickets: int
    pom: int = Field(description="Player of the Match awards, by the career's own rule")


class VerdictOut(BaseModel):
    bargain: VerdictLineOut | None = Field(default=None, description="of the league's "
                                           "biggest contributors, the cheapest buy")
    bargain_team: str | None = None
    bargain_crest: str | None = None
    best_buy: VerdictLineOut | None = None
    flop: VerdictLineOut | None = None
    yours: list[VerdictLineOut]
    finish: int | None = None
    brief: list[BriefOut]


def _report_clip(c) -> ReportClipOut:
    return ReportClipOut(key=c.key, section=c.section, headline=c.headline, dek=c.dek,
                         body=c.body, tone=c.tone,
                         crest=crest_url(c.franchise, c.year or None) if c.franchise else None)


def _report_out(a, you: int | None, twelves: dict, brief, owners: dict | None = None
                ) -> AuctionReportOut:
    hidden = _ratings_hidden()
    teams = []
    # [A298] every squad ranked is a ranking by rating, so the mini auction has none
    for row in ([] if hidden else auction_report.squad_report(a, twelves)):
        top = row.top_buy
        teams.append(ReportTeamOut(
            rank=row.rank, short=row.short, franchise=row.franchise,
            crest=crest_url(row.franchise), human=row.human, you=row.index == you,
            owner=(owners or {}).get(row.short), rating=row.rating, batting=row.batting,
            bowling=row.bowling, top_buy=_card(top[0]) if top else None,
            top_price=top[1] if top else None, spent=row.spent, purse=row.purse,
            strength=row.strength, gap=row.gap, notes=row.notes))
    statuses = auction_report.judge(brief, a, a.teams[you]) if you is not None else []
    return AuctionReportOut(paper=[_report_clip(c) for c in auction_report.morning_after(
                                a, you, ratings=not hidden)],
                            teams=teams, brief=_brief_out(statuses))


def _line_out(ln) -> VerdictLineOut:
    return VerdictLineOut(card=_card(ln.card), price=ln.price, retained=ln.retained,
                          legend=ln.legend, played=ln.played, runs=ln.runs,
                          wickets=ln.wickets, pom=ln.pom)


def _verdict_out(a, results, team_of_side: dict, you: int, finish: int | None, brief
                 ) -> VerdictOut:
    v = auction_report.season_verdict(a, results, team_of_side, you, finish)
    bargain = v.bargain
    team = (next(t for t in a.teams if t.short == bargain[1]) if bargain else None)
    return VerdictOut(
        bargain=_line_out(bargain[0]) if bargain else None,
        bargain_team=bargain[1] if bargain else None,
        bargain_crest=crest_url(team.franchise) if team else None,
        best_buy=_line_out(v.best_buy) if v.best_buy else None,
        flop=_line_out(v.flop) if v.flop else None,
        yours=[_line_out(ln) for ln in v.yours], finish=finish,
        brief=_brief_out(auction_report.judge(brief, a, a.teams[you], finish)))


@app.get("/api/auction/{state}/report", response_model=AuctionReportOut)
def auction_report_route(state: str) -> AuctionReportOut:
    """[A232] The morning after: the paper, every squad ranked, the board's brief. Its own
    route (like the sets list, A172): it is read once, when the hammer falls for the last
    time, and costs ten best twelves."""
    try:
        r = auction_session.replay(STATE["deck"], state)
    except auction_session.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if r.phase not in ("twelve", "ready"):
        raise HTTPException(status_code=409, detail="the auction is not over yet")
    a, you = r.auction, r.you.index
    if r.mini:          # [A298] no squad ranking, no board's brief (A297), no ratings
        with _mini_view(True):
            return _report_out(a, you, {}, [])
    twelves = {t.index: auction.best_twelve(t.squad) for t in a.teams}
    return _report_out(a, you, twelves,
                       auction_report.board_brief(STATE["deck"], r.seed, r.short, r.mega))


@app.get("/api/season/{state}/verdict", response_model=VerdictOut)
def season_verdict_route(state: str) -> VerdictOut:
    """[A232] An auction season's verdict on the buys. 409 until the season is complete;
    400 for a drafted season, which bought nobody."""
    draft_state, season_moves = season_session.decode_full(state)
    if not auction_session.is_auction_state(draft_state):
        raise HTTPException(status_code=400, detail="only an auction season has buys to judge")
    replay = _replay_season_or_400(state, season_session.recorded_moves(season_moves))
    if not replay.complete:
        raise HTTPException(status_code=409, detail="season not complete")
    r = auction_session.replay(STATE["deck"], draft_state)
    a, you = r.auction, r.you.index
    s = replay.season
    by_short = {t.short: t.index for t in a.teams}
    team_of_side = {id(side): (you if side is replay.yours else by_short[side.short])
                    for side in s.sides}
    finish = next(n for n, row in enumerate(s.table, 1) if row.side is replay.yours)
    with _mini_view(r.mini):
        return _verdict_out(a, s.results + s.playoffs, team_of_side, you, finish,
                            [] if r.mini else      # A297: a mini auction has no brief
                            auction_report.board_brief(STATE["deck"], r.seed, r.short, r.mega))


@app.post("/api/auction/{state}/bid", response_model=AuctionOut)
def auction_bid(state: str, body: AuctionBidIn) -> AuctionOut:
    return _auction(auction_session.bid, state, body.ceiling, body.done)


@app.post("/api/auction/{state}/pass", response_model=AuctionOut)
def auction_pass(state: str, body: AuctionPassIn) -> AuctionOut:
    return _auction(auction_session.pass_lots, state, body.scope)


@app.post("/api/auction/{state}/fill", response_model=AuctionOut)
def auction_fill(state: str, body: AuctionFillIn) -> AuctionOut:
    return _auction(auction_session.fill, state, body.index)


@app.post("/api/auction/{state}/twelve", response_model=AuctionOut)
def auction_twelve(state: str, body: AuctionTwelveIn) -> AuctionOut:
    return _auction(auction_session.choose_twelve, state, body.order, body.impact)


@app.post("/api/auction/{state}/retain", response_model=AuctionOut)
def auction_retain(state: str, body: AuctionRetainIn) -> AuctionOut:
    return _auction(auction_session.retain, state, body.picks)


@app.post("/api/auction/{state}/rtm", response_model=AuctionOut)
def auction_rtm(state: str, body: AuctionRtmIn) -> AuctionOut:
    return _auction(auction_session.rtm, state, body.yes, body.price)



@app.post("/api/auth/register", response_model=PendingOut)
def register(body: RegisterIn, request: Request) -> PendingOut:
    """[A343] Creates the account and emails a link; it signs nobody in, because a verified
    email is required to sign in. If the email cannot be sent the account is not created
    (the transaction rolls back), so a failed send never leaves a half-made account."""
    with _db() as conn:
        try:
            account = accounts.create_account(conn, body.username, body.email, body.password)
        except accounts.AccountError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _send_verify(conn, request, account.account_id, account.username, account.email)
    return PendingOut(email=email_auth.mask_email(account.email))


@app.post("/api/auth/login", response_model=AccountOut)
def login(body: LoginIn, request: Request, response: Response) -> AccountOut:
    with _db() as conn:
        account = accounts.authenticate(conn, body.identifier, body.password)
        if account is None:
            raise HTTPException(status_code=401, detail="wrong username/email or password")
        if account.email_verified:
            _set_session_cookie(request, response, account.account_id, account.fingerprint)
            full = accounts.get_account(conn, account.account_id)
            return AccountOut(account_id=account.account_id, username=account.username,
                              kit=_kit_out(full.kit if full else None))
        # [A343] Right password, unconfirmed email. Only someone who knows the password
        # learns that, and a fresh link goes out unless one did a moment ago.
        if not email_auth.sent_recently(conn, account.account_id, "verify",
                                        email_auth.SIGNIN_RESEND_GAP):
            try:
                _send_verify(conn, request, account.account_id, account.username,
                             account.email)
            except HTTPException:
                pass   # the 403 still says what to do, and "Send again" can retry
    # Raised only after the block commits, so the link just sent stays valid.
    raise HTTPException(status_code=403, detail=(
        "Confirm your email before signing in. Look for our link at "
        f"{email_auth.mask_email(account.email)}, or send it again."))


def _link_base(request: Request) -> str:
    """Where an emailed link points: the real site, except when the request came to this
    machine (local testing), so a developer's link opens their own server."""
    host = request.url.hostname or ""
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost"):
        return str(request.base_url).rstrip("/")
    return SITE_ORIGIN


def _send(conn, request: Request, account_id: int, purpose: str, message) -> None:
    try:
        secret = email_auth.issue(conn, account_id, purpose, message.to)
    except email_auth.RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    path = "verify" if purpose == "verify" else "reset"
    link = f"{_link_base(request)}/{path}#t={secret}"
    try:
        mail.send(message(link))
    except mail.MailError as exc:
        raise HTTPException(status_code=503, detail=(
            "We couldn't send the email just now. Try again in a minute.")) from exc


def _send_verify(conn, request: Request, account_id: int, username: str, email: str) -> None:
    _send(conn, request, account_id, "verify",
          _Compose(email, lambda link: email_auth.verify_message(username, email, link)))


class _Compose:
    """A message waiting for its link: the token (and so the link) is made only once the
    rate limit has passed, and the address is needed before that to record it."""
    def __init__(self, to: str, build):
        self.to, self._build = to, build

    def __call__(self, link: str):
        return self._build(link)


@app.post("/api/auth/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/auth/resend", response_model=PendingOut)
def resend_verify(body: LoginIn, request: Request) -> PendingOut:
    """[A343] Another verify link. Needs the password, so nobody can fill a stranger's inbox."""
    with _db() as conn:
        account = accounts.authenticate(conn, body.identifier, body.password)
        if account is None:
            raise HTTPException(status_code=401, detail="wrong username/email or password")
        if account.email_verified:
            raise HTTPException(status_code=400, detail="this email is already confirmed -- sign in")
        _send_verify(conn, request, account.account_id, account.username, account.email)
    return PendingOut(email=email_auth.mask_email(account.email))


@app.post("/api/auth/email", response_model=PendingOut)
def fix_email(body: FixEmailIn, request: Request) -> PendingOut:
    """[A343] Corrects a mistyped address on an account that has not verified, and sends the
    link to the new one. Needs the password."""
    with _db() as conn:
        account = accounts.authenticate(conn, body.identifier, body.password)
        if account is None:
            raise HTTPException(status_code=401, detail="wrong username/email or password")
        try:
            email = email_auth.change_unverified_email(conn, account.account_id, body.email)
        except accounts.AccountError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _send_verify(conn, request, account.account_id, account.username, email)
    return PendingOut(email=email_auth.mask_email(email))


@app.post("/api/auth/verify", response_model=AccountOut)
def verify_email(body: TokenIn, request: Request, response: Response) -> AccountOut:
    """[A343] Following a verify link confirms the email and signs this browser in."""
    with _db() as conn:
        try:
            account_id = email_auth.verify(conn, body.token)
        except accounts.AccountError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        account = accounts.get_account(conn, account_id)
    _set_session_cookie(request, response, account.account_id, account.fingerprint)
    return AccountOut(account_id=account.account_id, username=account.username,
                      kit=_kit_out(account.kit))


@app.post("/api/auth/forgot")
def forgot_password(body: ForgotIn, request: Request) -> dict:
    """[A343] Emails a reset link. Always answers the same way, whether or not the account
    exists, was rate-limited, or the send failed -- so this cannot be used to learn which
    addresses have accounts. A failure goes to the function log instead."""
    with _db() as conn:
        found = email_auth.find_for_reset(conn, body.identifier)
        if found is not None:
            account_id, username, email = found
            try:
                _send(conn, request, account_id, "reset",
                      _Compose(email, lambda link: email_auth.reset_message(username, email, link)))
            except HTTPException as exc:
                print(f"[auth] reset email for account {account_id} not sent: {exc.detail}",
                      file=sys.stderr)
    return {"ok": True}


@app.post("/api/auth/reset", response_model=AccountOut)
def reset_password(body: ResetIn, request: Request, response: Response) -> AccountOut:
    """[A343] A new password from a reset link. Verifies the email, signs this browser in,
    and -- because the password fingerprint changes -- other browsers are signed out on
    their next page load."""
    with _db() as conn:
        try:
            account_id = email_auth.reset(conn, body.token, body.password)
        except accounts.AccountError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        account = accounts.get_account(conn, account_id)
    _set_session_cookie(request, response, account.account_id, account.fingerprint)
    return AccountOut(account_id=account.account_id, username=account.username,
                      kit=_kit_out(account.kit))


@app.get("/api/auth/me", response_model=MeOut)
def me(request: Request, response: Response) -> MeOut:
    account_id = _current_account_id(request)
    if account_id is None:
        return MeOut(account_id=None, username=None)
    with _db() as conn:
        account = accounts.get_account(conn, account_id)
        active = premium_lib.active_pass(conn, account_id, _today()) if account else None
        # [A382] the bell's badge, here so the bell costs no request of its own until opened
        unread, muted = (notifications_lib.status(conn, account_id) if account
                         else (0, []))
    # [A343] A browser signed in with a password that has since changed (a reset) is signed
    # out here -- every page calls this on load, so other devices drop off on their next one.
    carried = auth.session_fingerprint(request.cookies.get(auth.COOKIE_NAME, ""))
    if account is not None and carried and carried != account.fingerprint:
        response.delete_cookie(auth.COOKIE_NAME, path="/")
        return MeOut(account_id=None, username=None)
    if account is None:
        # A cookie that verifies (signature/expiry both fine) for an account that no
        # longer exists -- not possible today (nothing ever deletes an account), but
        # treated the same as no cookie at all rather than assumed unreachable.
        return MeOut(account_id=None, username=None)
    return MeOut(account_id=account.account_id, username=account.username,
                 kit=_kit_out(account.kit), is_admin=admin_lib.is_admin(account.account_id),
                 legend_limit=admin_lib.legend_limit(account.account_id),
                 premium=premium_routes.active_out(active),
                 notif_unread=unread, notif_off=muted)


@app.put("/api/account/kit", response_model=KitOut)
def save_account_kit(body: KitIn, request: Request) -> KitOut:
    """[A151] Save the signed-in player's team kit, so it follows them between devices.
    Signed out, the page keeps it in the browser instead and never calls this."""
    account_id = _current_account_id(request)
    if account_id is None:
        raise HTTPException(status_code=401, detail="sign in to save your kit")
    with _db() as conn:
        try:
            k = kit_lib.parse_kit(body.model_dump(),
                                  _kit_premium_ok(conn, request, body.colour))
        except kit_lib.KitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        accounts.set_kit(conn, account_id, k)
    return _kit_out(k)


def _holds_pass(conn, request: Request) -> bool:
    """[A311] Is this request a signed-in pass holder's? A room seat has no account, so a
    room perk asks the caller's own sign-in."""
    account_id = _current_account_id(request)
    return account_id is not None and premium_lib.has_premium(conn, account_id, _today())


def _require_pass(conn, request: Request, message: str) -> bool:
    if not _holds_pass(conn, request):
        raise HTTPException(status_code=403, detail=message)
    return True


def _kit_premium_ok(conn, request: Request, colour: str | None) -> bool:
    """[A314] May this request choose a pass colour? A signed-in pass holder may; so may
    an account already wearing that very colour, since a lapsed pass never strips a kit.
    Asks the database only when the colour is a pass colour."""
    if not kit_lib.is_premium(colour):
        return False
    account_id = _current_account_id(request)
    if account_id is None:
        return False
    if premium_lib.has_premium(conn, account_id, _today()):
        return True
    account = accounts.get_account(conn, account_id)
    return bool(account and account.kit and account.kit.colour == colour)


@app.get("/api/profile", response_model=ProfileOut)
def profile(request: Request) -> ProfileOut:
    account_id = _current_account_id(request)
    if account_id is None:
        raise HTTPException(status_code=401, detail="sign in to see your profile")
    with _db() as conn:
        stats = accounts.profile_stats(conn, account_id)
        history = accounts.profile_history(conn, account_id)
    streak, best = daily_lib.streaks(history.daily_dates, _today())
    return ProfileOut(
        solo_games=history.solo_games, room_games=history.room_games,
        recent_games=history.recent_games,
        daily_streak=streak, daily_best=best, daily_played=len(history.daily_dates),
        recent_dailies=history.recent_dailies,
        username=stats.username, games_played=stats.games_played,
        titles_won=stats.titles_won,
        total_runs=stats.total_runs, total_wickets=stats.total_wickets,
        matches_won=stats.matches_won, friend_matches_won=stats.friend_matches_won,
        solo_titles=stats.solo_titles, friend_titles=stats.friend_titles,
        top_batters=[LeaderOut(person_id=r.person_id, name=r.name, total=r.total)
                     for r in stats.top_batters],
        top_bowlers=[LeaderOut(person_id=r.person_id, name=r.name, total=r.total)
                     for r in stats.top_bowlers],
    )


# --- the admin console [A154] ------------------------------------------------------------
#
# Every route answers 404, not 403, to anybody who is not an admin -- the same rule as
# /api/daily/reset: a privileged route should not advertise that it exists to the people
# who may not use it. Who is an admin, and what an action may touch, both live in
# web/admin.py; this layer only maps them onto HTTP. Responses are `no-store` so no cache
# between the browser and the function can ever hold an email address.


class AdminUsernameIn(BaseModel):
    username: str


class AdminEmailIn(BaseModel):
    email: str
    verified: bool = False


class AdminPasswordIn(BaseModel):
    password: str


class AdminGrantIn(BaseModel):
    """[A338] A pass to give. Optional fields, so a stranger's empty request reaches the
    admin check and gets its 404 rather than a 422 that says the route exists."""
    kind: str = ""
    note: str = Field(default="", max_length=200)


def _admin(request: Request, response: Response) -> int:
    account_id = _current_account_id(request)
    if not admin_lib.is_admin(account_id):
        raise HTTPException(status_code=404, detail="not found")
    response.headers["Cache-Control"] = "no-store"
    return account_id


def _admin_date(value: str | None) -> datetime.date:
    if not value:
        return _today()
    try:
        return datetime.date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD") from exc


def _admin_action(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except admin_lib.AdminError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/admin/overview")
def admin_overview(request: Request, response: Response) -> dict:
    _admin(request, response)
    with _db() as conn:
        out = admin_lib.overview(conn, _today())
    out["today"] = _today().isoformat()
    out["health"] = health()
    return out


@app.get("/api/admin/accounts")
def admin_accounts(request: Request, response: Response, q: str = "",
                   offset: int = 0) -> dict:
    _admin(request, response)
    with _db() as conn:
        total, rows = admin_lib.list_accounts(conn, q, offset)
    return {"total": total, "offset": max(0, offset), "page": admin_lib.ACCOUNTS_PAGE,
            "accounts": rows}


@app.get("/api/admin/accounts/{account_id}")
def admin_account(account_id: int, request: Request, response: Response) -> dict:
    _admin(request, response)
    with _db() as conn:
        try:
            return admin_lib.account_detail(conn, account_id, _today())
        except admin_lib.AdminError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/admin/accounts/{account_id}/username")
def admin_rename(account_id: int, body: AdminUsernameIn, request: Request,
                 response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        name = _admin_action(admin_lib.rename_account, conn, actor, account_id,
                             body.username)
    return {"ok": True, "username": name}


@app.post("/api/admin/accounts/{account_id}/password")
def admin_password(account_id: int, body: AdminPasswordIn, request: Request,
                   response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.set_password, conn, actor, account_id, body.password)
    return {"ok": True}


@app.get("/api/admin/reports")
def admin_reports(request: Request, response: Response, handled: bool = False) -> list[dict]:
    """[A344] Player reports, newest first: open ones by default."""
    _admin(request, response)
    with _db() as conn:
        return admin_lib.reports(conn, handled)


@app.post("/api/admin/reports/{report_id}/handle")
def admin_handle_report(report_id: int, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.handle_report, conn, actor, report_id)
    return {"ok": True}


@app.post("/api/admin/accounts/{account_id}/verify")
def admin_mark_verified(account_id: int, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.mark_verified, conn, actor, account_id)
    return {"ok": True}


@app.post("/api/admin/accounts/{account_id}/email")
def admin_change_email(account_id: int, body: AdminEmailIn, request: Request,
                       response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        email = _admin_action(admin_lib.change_email, conn, actor, account_id, body.email,
                              verified=body.verified)
    return {"ok": True, "email": email}


@app.post("/api/admin/accounts/{account_id}/clear-kit")
def admin_clear_kit(account_id: int, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.clear_kit, conn, actor, account_id)
    return {"ok": True}


@app.post("/api/admin/accounts/{account_id}/pass")
def admin_grant_pass(account_id: int, request: Request, response: Response,
                     body: AdminGrantIn | None = None) -> dict:
    """[A338] Turn a pass on for an account, with no payment behind it."""
    actor = _admin(request, response)
    body = body or AdminGrantIn()
    with db.connection() as conn:
        return _admin_action(admin_lib.grant_pass, conn, actor, account_id, body.kind,
                             _today(), body.note)


@app.delete("/api/admin/accounts/{account_id}")
def admin_delete_account(account_id: int, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.delete_account, conn, actor, account_id)
    return {"ok": True}


@app.get("/api/admin/daily")
def admin_daily(request: Request, response: Response, date: str | None = None) -> dict:
    _admin(request, response)
    with _db() as conn:
        return admin_lib.daily_view(conn, _admin_date(date))


@app.delete("/api/admin/daily/{date}/{account_id}")
def admin_remove_daily(date: str, account_id: int, request: Request,
                       response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.remove_daily_result, conn, actor, _admin_date(date),
                      account_id)
    return {"ok": True}


@app.get("/api/admin/puzzles")
def admin_puzzles(request: Request, response: Response, game: str = "bingo",
                  date: str | None = None) -> dict:
    """[A195] One puzzle game's whole board for a day. A past day is fine (it is history);
    a future one simply has nobody on it."""
    _admin(request, response)
    try:
        g = ground_routes.ground()      # so a timed attempt whose clock ran out is finished first
        t = trio_routes.trio()
    except HTTPException:
        g = t = None                    # no puzzle facts on this deployment: show what is stored
    with _db() as conn:
        return _admin_action(admin_lib.puzzle_view, conn, game, _admin_date(date), g, t)


@app.delete("/api/admin/puzzles/{game}/{date}/{account_id}")
def admin_remove_puzzle(game: str, date: str, account_id: int, request: Request,
                        response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.remove_puzzle_result, conn, actor, game, _admin_date(date),
                      account_id)
    return {"ok": True}


@app.get("/api/admin/rooms")
def admin_rooms(request: Request, response: Response) -> dict:
    _admin(request, response)
    with _db() as conn:
        return {"rooms": admin_lib.list_rooms(conn)}


@app.delete("/api/admin/rooms/{code}")
def admin_delete_room(code: str, request: Request, response: Response) -> dict:
    actor = _admin(request, response)
    with _db() as conn:
        _admin_action(admin_lib.delete_room, conn, actor, code)
    return {"ok": True}


def _room_player_out(player: rooms.RoomPlayer, seat: rooms.SeatProgress, *,
                      is_active: bool, caller_id: str | None,
                      pending_deal, pending_blocked, kit=None) -> RoomPlayerOut:
    """`deal` is non-null only for the currently active seat, and even then carries
    `options`/`blocked` only for the caller whose own seat this is -- see
    `RoomPlayerOut.deal`'s own description. Everyone else sees just franchise/
    season_year, never the squad (this used to be sent to every caller for every seat;
    `GET /api/rooms/{code}` had no caller-identity parameter at all to redact by).

    `blocked` mirrors solo's own deal exactly (A64): the WHOLE squad, not just the
    part that can be taken, so a keeper already spoken for still reads as a keeper on
    the roster rather than the deal looking thin. Same `STATE["unrated"]` defensive
    net appended too, for parity with solo's own (currently empty, post-A65/A71) list.
    """
    deal = None
    if is_active and pending_deal is not None:
        fs_id, candidates = pending_deal
        franchise = candidates[0].franchise if candidates else None
        season_year = candidates[0].season_year if candidates else None
        show_options = player.player_id == caller_id
        deal = DealOut(
            fs_id=fs_id, franchise=franchise, season_year=season_year,
            crest=crest_url(franchise, season_year),
            options=[_card(c) for c in candidates] if show_options else [],
            blocked=([_card(c, why) for c, why in (pending_blocked or [])]
                     + STATE["unrated"].get(fs_id, [])) if show_options else [],
        )
    # A filler (`is_cpu`) seat's roster is complete the instant the room starts drafting
    # -- a real historical franchise-season's own eleven, never built turn by turn -- so
    # `picks_made`/`done` are reported as fully complete unconditionally rather than via
    # `seat.done`/`len(seat.picks)`, which would read "11/12, not done" for a filler
    # whose historical squad happens to have no Impact-eligible bench player at all
    # (`impact` can legitimately be `None`) even though nothing further will ever happen
    # for that seat. `name` prefers `seat.historical_name` for the same reason
    # `rooms.room_sides` does -- the stored `RoomPlayer.name` for a filler is just an
    # internal placeholder ("CPU 1"), never meant to be shown once a real squad exists.
    done = True if player.is_cpu else seat.done
    rating = None
    if done:
        all_twelve = [c for c in seat.order if c is not None] + (
            [seat.impact] if seat.impact is not None else [])
        rating = team_rating(all_twelve)
    return RoomPlayerOut(
        player_id=player.player_id, name=seat.historical_name or player.name,
        is_cpu=player.is_cpu, kit=_kit_out(kit),
        crest=crest_url(seat.order[0].franchise, seat.order[0].season_year)
              if player.is_cpu and seat.order and seat.order[0] else None,
        picks_made=TWELVE_SIZE if player.is_cpu else len(seat.picks),
        done=done,
        deal=deal,
        order=[None if c is None else _card(c) for c in seat.order],
        impact=None if seat.impact is None else _card(seat.impact),
        needs=None if player.is_cpu else RoomNeedsOut(
            keeper=seat.keeper_have, bowling=seat.bowl_have, overseas=seat.overseas_taken),
        overall_rating=rating.overall if rating else None,
        batting_rating=rating.batting if rating else None,
        bowling_rating=rating.bowling if rating else None,
    )


def _room_auction_out(room: rooms.Room, deck, caller_id: str | None) -> AuctionOut:
    """The auction floor as ONE seat sees it [A139]. Nobody else's limit is ever sent:
    a room shows the bidding, exactly as much as a real auction room would."""
    mini = room.game == "mini"
    with _mini_view(mini):
        out = _room_auction_shown(room, deck, caller_id)
    out.ratings_hidden = mini
    return out


def _room_auction_shown(room: rooms.Room, deck, caller_id: str | None) -> AuctionOut:
    r = room_auction.replay(room, deck)
    mini = room.game == "mini"
    notes = room_auction.mini_preset().notes if mini else {}
    a = r.auction
    owners = {p.franchise: p.name for p in room.players.values() if not p.is_cpu}
    you_idx = r.team_of.get(caller_id)
    you = a.teams[you_idx] if you_idx is not None else None
    phase = r.phase
    if phase == "fill" and r.fill_team != you_idx:
        phase = "wait"
    if phase == "twelve" and (caller_id not in r.team_of or caller_id in r.twelves):
        phase = "wait"
    pre = rooms.in_pre_auction(room)                                       # [A363]
    if phase == "retain" and (you_idx is None or you_idx in r.retained):
        phase = "wait"
    if phase.startswith("rtm") and r.rtm_team != you_idx:
        phase = "rtm_watch"
    if phase in ("trade", "pretrade") and you_idx is None:
        phase = "wait"
    if phase == "preretain" and (you_idx is None or you_idx in r.pre_retained):
        phase = "wait"
    names = {pid: room.players[pid].name for pid in room.players}
    out = AuctionOut(
        state=room.code, phase=phase, you=you.short if you else "",
        franchise=you.franchise if you else "",
        max_bid=you.max_bid() if you else 0,
        mega=room.game == "mega", mini=mini,
        # [A331] a mega room's house rules on retentions and cards
        retention_slabs=list(auction.retention_slabs(you.budget if you else auction.PURSE)
                             [:r.max_retentions if r.max_retentions is not None else None]),
        rtm_cards=house_rules.value(room, "rtm_cards"),
        teams=[AuctionTeamOut(short=t.short, franchise=t.franchise, crest=crest_url(t.franchise),
                              purse=t.purse,
                              players=len(t.squad), overseas=t.overseas, human=t.human,
                              owner=owners.get(t.short), retained=t.retained, rtm=t.rtm,
                              size=t.squad_size if mini else None)
               for t in a.teams],
        squad=[AuctionSquadOut(card=_card(c), price=pr, retained=i < you.retained,
                               legend=any(c is lg for lg in you.legends), how=h)
               for i, (c, pr, h) in enumerate(zip(you.squad, you.paid,
                                                  auction.acquisitions(a, you)))] if you else [],
        recent=_recent(r, _room_whispers(r)),
        sold=sum(1 for x in a.sales if x.winner is not None),
        top_price=_top_price(a),
        band_supply=_supply_out(a),
        waiting_on=[names[pid] for pid in r.waiting_on() if pid in names],
    )
    if mini:                  # [A301] the real places, purses and squad rules (A297)
        out.purse_total = max(room_auction.mini_preset().purse.values())
        if you is not None:
            out.squad_size, out.squad_overseas_cap = you.squad_size, you.overseas_cap
            out.squad_min = you.squad_min
    elif a.teams:             # [A334] a Pro room's purse and squad rules, the same for all
        t0 = a.teams[0]
        out.purse_total, out.squad_size, out.squad_overseas_cap = (
            t0.budget, t0.squad_size, t0.overseas_cap)
    pause = room_auction.pause_state(room)
    if pause is not None:
        out.paused, out.paused_left = True, pause["left"]
    out.speed = room_auction.speed(room)                          # [A369]
    out.lot_seconds, out.bid_window = room_auction.lot_seconds(room), room_auction.bid_window(room)
    out.squad_final = you is not None and r.phase in ("twelve", "complete")   # [A353]
    # [A377] a person who has finished their own auction, and everyone who has
    out.you_finished = r.finished(you_idx)
    out.finished = [a.teams[h].short for h in sorted(r.team_of.values()) if r.finished(h)]
    out.can_unfinish = out.you_finished and r.phase in room_auction.UNFINISH_PHASES
    out.can_finish = (you_idx is not None and not out.you_finished and not pre
                      and r.phase in room_auction.FINISH_PHASES
                      and not (r.phase.startswith("rtm") and r.rtm_team == you_idx))
    out.accel = _accel_out(room, r, you_idx)                                  # [A370]
    if you is not None and not mini:       # a mini auction has no board's brief (A297)
        out.brief = _brief_out(auction_report.judge(
            auction_report.board_brief(deck, room.seed, you.short, room.game == "mega"),
            a, you))
    out.pre_auction = pre
    out.pre_stage = r.phase if pre else None
    if pre and you_idx is not None and r.pools and r.phase in ("retain", "gate"):
        # [A363] a retention made can be changed until the bidding starts
        pool = r.pools[you_idx]
        out.retention_pool = [AuctionPoolOut(index=i, card=_card(c))
                              for i, c in enumerate(pool[:RETENTION_POOL_SHOWN])]
        out.max_bid = you.budget
        if you_idx in r.retained:
            ids = [id(c) for c in r.retained[you_idx]]
            out.your_retention = [next(i for i, c in enumerate(pool) if id(c) == x)
                                  for x in ids]
    elif r.phase == "retain" and phase == "retain":
        pool = r.pools[you_idx]
        out.retention_pool = [AuctionPoolOut(index=i, card=_card(c))
                              for i, c in enumerate(pool[:RETENTION_POOL_SHOWN])]
        out.max_bid = you.budget if you else auction.PURSE
    if you_idx is not None:
        out.retention_lost = [
            f"{c.name} went to {a.teams[w].short}, who had his better season"
            for c, w in r.retention_lost.get(you_idx, [])]
    if r.phase.startswith("rtm"):
        lot = r.lot
        out.lot = AuctionLotOut(
            lot=lot.index, lots_total=len(a.lots), round=room_auction.round_label(r.round_no),
            set_code=lot.set_code, set_label=_set_label(lot.set_code), base=lot.base,
            card=_card(lot.card), upcoming=[])
        out.bids = [AuctionBidOut(team=a.teams[b.team].short, price=b.price) for b in r.bids]
        out.rtm = AuctionRtmOut(
            kind=r.phase, price=r.rtm_price, other=a.teams[r.rtm_other].short,
            max_raise=you.max_bid() if (you is not None and r.phase == "rtm_raise") else None,
            deciding=a.teams[r.rtm_team].short)
    if r.phase == "bid":
        lot = r.lot
        same_set = [x for x in a.lots if x.set_code == lot.set_code and x.index > lot.index]
        out.lot = AuctionLotOut(
            lot=lot.index, lots_total=len(a.lots), round=room_auction.round_label(r.round_no),
            set_code=lot.set_code, set_label=_set_label(lot.set_code), base=lot.base,
            card=_card(lot.card),
            upcoming=(_accel_upcoming(a, r) if r.round_no >= 1
                      else [x.card.name for x in same_set]),
            note=notes.get(lot.card.person_id),
            profile=_mini_profile(room_auction.mini_preset(), lot.card) if mini else None)
        out.bids = [AuctionBidOut(team=a.teams[b.team].short, price=b.price) for b in r.bids]
        out.leader = a.teams[r.leader].short if r.bids else None
        out.price = r.bids[-1].price if r.bids else None
        out.next_price = r.next_price
        if you is not None:
            out.can_bid = r.can_bid(you) and r.leader != you_idx
            out.your_limit = r.proxies.get(you_idx)
            out.you_skipping = r.skipping(you_idx)
            out.you_done = (you_idx in r.passed or you_idx in r.proxies
                            or out.you_skipping is not None)
    elif phase == "fill":
        out.fill_options = [_card(c) for c in r.fill_options[:FILL_OPTIONS_SHOWN]]
    elif phase == "twelve":
        sug = room_auction.suggestion_for(r, you_idx)
        out.suggestion = (sug[0] + [sug[1]]) if sug else None
    elif phase in ("trade", "pretrade"):
        out.trade = _trade_window_out(room, r, you_idx)
    elif phase == "preretain":
        out.pre_retain = _pre_retain_out(r, you)
    if pre and you is not None and r.preset is not None and r.phase in ("preretain", "gate"):
        out.pre_retain = _pre_retain_out(r, you)          # [A363] changeable until the bidding
    # [A350] trades made before a mini auction stay on the wire after it opens
    out.trades = [_trade_out(r, t, owners)
                  for t in (r.trades or getattr(a, "pre_trades", None) or [])]
    if r.preset is not None and r.phase in ("pretrade", "preretain"):   # [A350] the preset's purses
        for t in out.teams:
            t.purse = r.preset.purse[t.short]
            t.players = len(r.preset.squads[t.short])
    return out


def _accel_sets(room: rooms.Room, deck) -> list[AccelSetOut]:
    """[A370] The sets in calling order, for the host's setting: mini rooms only."""
    if room.game not in room_auction.ACCEL_GAMES:
        return []
    out: list[AccelSetOut] = []
    for lot in room_auction._catalogue(room, deck):
        if not out or out[-1].code != lot.set_code:
            out.append(AccelSetOut(code=lot.set_code, label=_set_label(lot.set_code), players=0))
        out[-1].players += 1
    return out


def _accel_upcoming(a, r) -> list[str]:
    """[A370] In an accelerated round by nomination, who is still to come on this round's
    list; nothing in the re-run of the unsold, which has never shown a list."""
    lists = getattr(a, "accel_lists", None) or []
    if r.round_no > len(lists):
        return []
    order = lists[r.round_no - 1]
    later = order[order.index(r.lot.index) + 1:] if r.lot.index in order else []
    return [a.lots[i].card.name for i in later]


def _accel_out(room: rooms.Room, r, you_idx: int | None) -> AccelOut | None:
    after = room_auction.accel_after(room)
    if after is None or room_auction._upto(r.auction.lots, after) is None:
        return None
    lists = getattr(r.auction, "accel_lists", None) or []
    if r.phase in ("accel_gate", "nominate"):
        stage = "gate" if r.phase == "accel_gate" else "nominate"
    elif r.phase in ("bid",) and r.round_no >= 1:
        stage = "bidding"
    elif r.phase in ("fill", "trade", "twelve", "complete", "failed"):
        stage = "done"
    else:
        stage = "main"
    out = AccelOut(after=after, after_label=_set_label(after), stage=stage,
                   window=r.accel_window or len(lists), seconds=list(room_auction.NOMINATE_SECONDS),
                   default_seconds=room_auction.NOMINATE_DEFAULT,
                   max_names=room_auction.NOMINATE_MAX, rounds=[len(x) for x in lists])
    if stage == "bidding" and r.round_no <= len(lists):
        order = lists[r.round_no - 1]
        out.called = order.index(r.lot.index) + 1 if r.lot.index in order else 0
    if stage == "gate":
        out.nominable = len(r.auction.unsold)
    if stage == "nominate":
        out.nominable = len(r.nominable)
        out.people = len(r.team_of)
        out.done = len(r.nom_done)
        if you_idx is not None:
            out.you_name = True
            out.your_names = list(r.nominations.get(you_idx, []))
            out.you_done = you_idx in r.nom_done
    return out


def _pre_retain_out(r, you) -> PreRetainOut:
    """[A350] Salaries are what this screen is about; a mini auction shows no ratings, and
    `_card` hides them here as everywhere (A298)."""
    p = r.preset
    return PreRetainOut(
        squad=[PreRetainPlayerOut(person_id=c.person_id, card=_card(c),
                                  salary=p.salary.get(c.person_id, 0))
               for c in p.squads[you.short]],
        released=[PreRetainPlayerOut(person_id=c.person_id, card=_card(c), salary=pay)
                  for c, pay in p.released.get(you.short, [])],
        purse=p.purse[you.short], squad_size=p.squad_size[you.short],
        overseas_cap=p.overseas_cap[you.short], squad_min=auction.MINI_SQUAD_MIN,
        submitted=you.index in r.pre_retained,
        release=list(r.pre_retained[you.index].release) if you.index in r.pre_retained else [],
        resign=list(r.pre_retained[you.index].resign) if you.index in r.pre_retained else [])


def _room_whispers(r) -> dict[int, list[str]]:
    """Worked out once per replay [A231's memo]: every seat polls the floor each second."""
    if "whispers" not in r.memo:
        r.memo["whispers"] = auction_report.whispers(r.auction)
    return r.memo["whispers"]


def _trade_side_out(room, r, idx: int, owners: dict) -> TradeSideOut:
    t = r.auction.teams[idx]
    pre = r.preset is not None
    # [A350] before a mini auction nobody can be traded twice, whichever side he is on now,
    # and a player's price is his salary (a retained player was paid nothing in this auction)
    arrived = r.all_arrived() if pre else r.arrived(idx)
    prices = [r.preset.salary.get(c.person_id, 0) for c in t.squad] if pre else t.paid
    return TradeSideOut(
        short=t.short, franchise=t.franchise, crest=crest_url(t.franchise),
        owner=owners.get(t.short), player_id=r.pid_of.get(idx),
        trades_left=r.trades_per_team - r.trades_used(idx),
        ready=idx in r.trade_ready, overseas=t.overseas,
        purse=r.preset.purse[t.short] if pre else None,
        squad=[TradePlayerOut(person_id=c.person_id, card=_card(c), price=p,
                              tradeable=c.person_id not in arrived)
               for c, p in zip(t.squad, prices)])


def _trade_window_out(room, r, you_idx: int) -> TradeWindowOut:
    owners = {p.franchise: p.name for p in room.players.values() if not p.is_cpu}
    teams = r.auction.teams
    offers = []
    for o in r.offers:
        if you_idx not in (o.a, o.b):
            continue
        d = None
        # [A350] no rating changes before a mini auction, which shows no ratings (A298)
        if o.state == "open" and r.preset is None:
            d = room_auction.swap_deltas(teams[o.a], teams[o.b], o.give, o.get)
        mine = o.a == you_idx
        offers.append(TradeOfferOut(
            n=o.n, from_short=teams[o.a].short, to_short=teams[o.b].short,
            give=_card(o.give), get=_card(o.get) if o.get is not None else None,
            cash=r.preset.salary.get(o.give.person_id) if o.get is None and r.preset else None,
            status=o.state, yours=mine,
            delta_you=(d["you"] if mine else d["them"]) if d else None,
            delta_them=(d["them"] if mine else d["you"]) if d else None))
    return TradeWindowOut(
        you=_trade_side_out(room, r, you_idx, owners),
        partners=[_trade_side_out(room, r, i, owners)
                  for i in sorted(set(r.team_of.values())) if i != you_idx],
        offers=offers, per_team=r.trades_per_team, before=r.preset is not None)


def _trade_out(r, t, owners: dict) -> TradeOut:
    a, b = r.auction.teams[t.a], r.auction.teams[t.b]
    return TradeOut(
        n=t.n, a_short=a.short, a_franchise=a.franchise, a_crest=crest_url(a.franchise),
        a_owner=owners.get(a.short), a_gave=_card(t.a_gave),
        b_short=b.short, b_franchise=b.franchise, b_crest=crest_url(b.franchise),
        b_owner=owners.get(b.short), b_gave=_card(t.b_gave) if t.b_gave is not None else None,
        cash=t.a_paid if t.b_gave is None else None)


def _room_legends_all(room, caller_id: str | None) -> dict[str, list[RoomLegendOut]]:
    """[A215] Each seat's legends as the lobby shows them. [A269] The career each came from
    goes to its own seat only: nobody else's picker needs it. [A311] A seat may hold more
    than one."""
    out = {}
    for pid in room.legends or {}:
        if pid not in room.players:
            continue
        ls = [RoomLegendOut(name=room_auction.legend_name(v["name"]), rating=v["rating"],
                            year=v["year"], role_label=v["role_label"],
                            career=v.get("career") if pid == caller_id else None,
                            boosted=bool(v.get("boosted")), perk=rooms.is_perk(v))
              for v in rooms.seat_legends(room, pid)
              if v.get("skilled") or room.status != "lobby"]
        if ls:
            out[pid] = ls
    return out


def _room_legends_out(room, caller_id: str | None) -> dict[str, RoomLegendOut]:
    return {pid: ls[0] for pid, ls in _room_legends_all(room, caller_id).items()}


def _room_more_legends_out(room, caller_id: str | None) -> dict[str, list[RoomLegendOut]]:
    return {pid: ls[1:] for pid, ls in _room_legends_all(room, caller_id).items()
            if len(ls) > 1}


def _watch_fields(room: rooms.Room, caller_id: str | None) -> dict:
    """[A345] What a page needs to know about watching. Watchers appear by NAME only: a
    watcher's id, like a seat's, is the only proof of who they are (A233)."""
    return dict(host_name=room.host_name, host_watching=room.host_watching,
                watch_open=rooms.can_watch(room), watchers=list(room.watchers.values()),
                watchers_max=rooms.WATCHERS_MAX,
                you_watch=caller_id is not None and caller_id in room.spectators
                and caller_id not in room.players,
                you_wait=rooms.waiting_for_seat(room, caller_id),
                **_seat_fields(room, caller_id),
                chat_seq=room.chat_seq, voice_seq=room.voice_seq,
                voice_on=voice.why_not(room, caller_id) is None)


def _seat_fields(room: rooms.Room, caller_id: str | None) -> dict:
    """[A374] What only the host needs to change who plays while the bidding runs."""
    ops = room_auction.seat_ops(room) if caller_id == room.host_id else []
    if not ops:
        return {}
    return dict(seat_ops=ops, arrivals=[
        RoomArrivalOut(player_id=k, name=v or "Player")
        for k, v in room.spectators.items() if k not in room.players])


def _room_state_out(room: rooms.Room, deck, caller_id: str | None = None) -> RoomStateOut:
    return _public_ids(_with_presence(_room_state_core(room, deck, caller_id), room, caller_id),
                       room, caller_id)


# [A364] Every field that carries a seat's or watcher's id, and the maps keyed by one. Each
# is rewritten on the way out: the caller's own id stays, everybody else's becomes a handle
# (rooms.seat_handle). One pass over the finished response, so a field added to a nested
# model later is covered by naming it here rather than at every place it is built.
_ID_FIELDS = frozenset({"player_id", "host_id", "active_player_id", "a_pid", "b_pid",
                        "pending_toss_winner_pid"})
_ID_KEYED = frozenset({"legends", "more_legends"})


def _mask_ids(obj, pub):
    if isinstance(obj, BaseModel):
        for name in type(obj).model_fields:
            v = getattr(obj, name, None)      # a field never set has nothing to mask
            if name in _ID_FIELDS and isinstance(v, str):
                setattr(obj, name, pub(v))
            elif name in _ID_KEYED and isinstance(v, dict):
                setattr(obj, name, {pub(k): _mask_ids(x, pub) for k, x in v.items()})
            else:
                _mask_ids(v, pub)
    elif isinstance(obj, list):
        for x in obj:
            _mask_ids(x, pub)
    elif isinstance(obj, dict):
        for x in obj.values():
            _mask_ids(x, pub)
    return obj


def _public_ids(out, room: rooms.Room, caller_id: str | None):
    known = set(room.players) | set(room.spectators) | {room.host_id}
    cache: dict[str, str] = {}

    def pub(v: str) -> str:
        if v == caller_id or v not in known:
            return v
        if v not in cache:
            cache[v] = rooms.seat_handle(room, v)
        return cache[v]
    return _mask_ids(out, pub)


def _with_presence(out: RoomStateOut, room: rooms.Room, caller_id: str | None) -> RoomStateOut:
    """[A361] Who is here and ready, and the schedule. Flags against seats the page already
    knows; a watcher's presence is never sent by id."""
    for p in out.players:
        p.online = rooms.is_online(room, p.player_id)
        p.ready = rooms.is_ready(room, p.player_id)
    away = rooms.host_away(room)
    seat = room.players.get(caller_id) if caller_id else None
    out.scheduled_at = room.scheduled_at
    out.host_online = rooms.is_online(room, room.host_id)
    out.host_away = away
    out.you_can_claim = (away and seat is not None and not seat.is_cpu
                         and caller_id != room.host_id)
    return out


def _room_state_core(room: rooms.Room, deck, caller_id: str | None = None) -> RoomStateOut:
    if room.game != "draft":
        return _auction_room_state_out(room, deck, caller_id)
    replay = rooms.replay_room(room, deck)
    kits = rooms.seat_kits(room)
    remaining = 0
    if room.status == "drafting":
        remaining = max(0, round(room.timer_seconds - (time.time() - room.turn_started_at)))
    return RoomStateOut(
        code=room.code, format=room.format, seats=room.seats,
        timer_seconds=room.timer_seconds, host_id=room.host_id,
        status=room.status, round=room.round,
        seconds_remaining=remaining, active_player_id=replay.pending_seat_id,
        players=[
            _room_player_out(
                p, replay.seats[pid], is_active=(pid == replay.pending_seat_id),
                caller_id=caller_id, pending_deal=replay.pending_deal,
                pending_blocked=replay.pending_blocked, kit=kits.get(pid),
            )
            for pid, p in room.players.items()
        ],
        failure_reason=rooms.public_failure_reason(room),
        draft_mode=room.draft_mode,
        is_open=room.is_open,
        version=room.version,
        server_now=time.time(),
        turn_started_at=room.turn_started_at,
        pro=room.pro, perks=room.perks, run=room_match_lib.run_number(room),
        **_watch_fields(room, caller_id),
    )


def _auction_room_state_out(room: rooms.Room, deck, caller_id: str | None) -> RoomStateOut:
    """An auction room's state. Seats carry their franchise; once the auction is over they
    carry their twelve too, which is what the squad-review screen and the season read.
    [A301] A mini room shows no ratings anywhere, as the single-player mini does (A298)."""
    with _mini_view(room.game == "mini"):
        return _auction_room_state_shown(room, deck, caller_id)


def _auction_room_state_shown(room: rooms.Room, deck, caller_id: str | None) -> RoomStateOut:
    sides = {}
    if room.status == "complete":
        sides = {pid: (order, impact) for pid, _p, order, impact
                 in rooms.room_sides(room, deck)}
    players = []
    for pid, p in room.players.items():
        order, impact = sides.get(pid, ([None] * XI_SIZE, None))
        done = pid in sides
        rating = team_rating(list(order) + [impact]) if done and not _ratings_hidden() else None
        players.append(RoomPlayerOut(
            player_id=pid, name=p.name, is_cpu=p.is_cpu, franchise=p.franchise,
            crest=crest_url(dict(auction.FRANCHISES).get(p.franchise)),
            picks_made=TWELVE_SIZE if done else 0, done=done,
            order=[_card(c) if c else None for c in order],
            impact=_card(impact) if impact else None,
            overall_rating=rating.overall if rating else None,
            batting_rating=rating.batting if rating else None,
            bowling_rating=rating.bowling if rating else None))
    auction_view = None
    if room.status in ("auctioning", "complete") and not rooms.waiting_for_seat(room, caller_id):
        auction_view = _room_auction_out(room, deck, caller_id)       # [A374] not a waiter
    return RoomStateOut(
        code=room.code, format=room.format, seats=room.seats,
        timer_seconds=room.timer_seconds, host_id=room.host_id, status=room.status,
        round=0, seconds_remaining=max(0, round(room.turn_started_at - time.time()))
        if room.status == "auctioning" else 0,
        active_player_id=None, players=players, failure_reason=rooms.public_failure_reason(room),
        draft_mode=room.draft_mode, is_open=room.is_open, version=room.version,
        server_now=time.time(), turn_started_at=room.turn_started_at,
        game=room.game, trades=room.trades, auction=auction_view,
        legends_on=room.legends is not None,
        legends=_room_legends_out(room, caller_id),
        more_legends=_room_more_legends_out(room, caller_id),
        pro=room.pro, perks=room.perks, run=room_match_lib.run_number(room),
accel_after=room_auction.accel_after(room),
        accel_sets=_accel_sets(room, deck),
                house_rules=house_rules.changed(room),
        house_rule_options=house_rules.options(room.game) if room.status == "lobby" else [],
        house_economies=(house_rules.offered_economies(room.game)
                         if room.status == "lobby" and room.game != "mini" else []),
        **_watch_fields(room, caller_id))


# --- the daily challenge ------------------------------------------------------------------
#
# Signed in only, and that is the FEATURE rather than a restriction bolted onto it: a
# leaderboard needs a stable identity to rank, and one attempt per day is enforced against
# an account (migration 032's primary key). A signed-out visitor gets a 401 with a shape
# the page can act on, and the page sends them to sign in rather than showing a draft they
# could never submit.


def _today():
    """The challenge date, in UTC. One shared day boundary for everybody rather than each
    player's own midnight -- a "daily" whose day depends on your timezone would put two
    people on different challenges and rank them against each other anyway."""
    return datetime.datetime.now(datetime.timezone.utc).date()


# Who, if anyone, may discard their own daily attempt and play the day again.
#
# An ENVIRONMENT VARIABLE rather than a constant, for two reasons. This repository is
# public, so a hardcoded id would publish which account carries the privilege for no gain.
# And unset means the route does not exist at all -- a fork, a preview deployment or a
# local checkout has the feature switched off by default rather than switched on by
# accident, which is the direction a privilege check should fail in.
DAILY_RESET_ACCOUNT_ID = "DAILY_RESET_ACCOUNT_ID"


def _may_reset_daily(account_id: int) -> bool:
    """Read at CALL time, not captured into a module constant at import.

    `load_dotenv()` runs inside `lifespan`, which is app startup and therefore after this
    module is imported -- so a value read at import would see the real environment on
    Vercel and miss `.env` entirely in local development. The failure mode is the quiet
    kind: the control simply never appears, and nothing says why.

    Compared as a stripped STRING against the id, never as a substring: `"7" in "17"` is
    true, and an account that merely appears inside the configured one is a different
    account."""
    # [A154] An admin may too: the console can already take any non-admin's attempt off
    # the board, so withholding the admin's own would protect nothing.
    return (os.environ.get(DAILY_RESET_ACCOUNT_ID, "").strip() == str(account_id)
            or admin_lib.is_admin(account_id))


def _require_account(request: Request) -> int:
    account_id = _current_account_id(request)
    if account_id is None:
        raise HTTPException(status_code=401, detail="sign in to play the daily challenge")
    return account_id


DAILY_DEVICE_HEADER = "X-Daily-Device"


def _daily_player(request: Request) -> int | str:
    """Who is playing today's daily: the signed-in account if there is one, otherwise the
    anonymous key for the device id the page sends.

    The account always wins. Somebody who played signed out and then signs in has that
    attempt recorded against the account by an explicit claim (`DailySubmitIn.claim`,
    A194) rather than by this function quietly switching identity: a plain read as an
    account is still the account's own deal. The cost, accepted at the owner's direction,
    is that a result can be shopped for -- clearing the browser deals a fresh anonymous
    hand, and any of them can be claimed."""
    account_id = _current_account_id(request)
    if account_id is not None:
        return account_id
    try:
        return daily_lib.anon_key(request.headers.get(DAILY_DEVICE_HEADER))
    except daily_lib.DailyError as exc:
        raise HTTPException(status_code=401,
                            detail="sign in to play the daily challenge") from exc


class DailyOut(BaseModel):
    challenge_date: str
    scenario: str = Field(description="the one line shown before a ball is bowled")
    kind: str
    margin_unit: str = Field(
        description="'runs', 'wickets' or 'balls' -- what today ranks on")
    opposition: str
    opposition_crest: str | None = None
    stage: str
    target: int | None = Field(
        description="the score to REACH; null on every kind generated today, whose target "
                    "is whatever the opposition make against the player's own bowlers")
    bonuses: list[str] = Field(description="what today's bonuses are, in plain words")
    played: bool = Field(description="true once this account has used its one attempt")
    result: dict | None = Field(description="their own recorded attempt, once played")
    rank: int | None = Field(
        default=None, description="where this account stands today; null until played")
    players_today: int = Field(
        default=0, description="how many have finished today -- the rank's denominator")
    streak: int = Field(
        default=0,
        description="consecutive days played. Alive rather than broken when today has not "
                    "been played yet -- a day is only missed once it has passed.")
    longest_streak: int = Field(default=0, description="the best run ever, not the current one")
    can_reset: bool = Field(
        default=False,
        description="whether THIS caller may discard their own attempt and replay the day. "
                    "False for everybody unless DAILY_RESET_ACCOUNT_ID names them, and the "
                    "page only draws the control when it is true -- the route enforces it "
                    "again regardless, since a hidden button is not a permission check.")
    match: dict | None = Field(
        default=None,
        description="the played match, shaped exactly like a ResultOut so the same "
                    "reveal and scorecard the season and rooms use can render it "
                    "unmodified. Null until played. Re-derived on every read rather than "
                    "stored: the match is a pure function of the day, the account and the "
                    "state, all of which are stored, so a reload reproduces the very "
                    "innings the player watched.")
    share_text: str | None = Field(
        default=None,
        description="the one-tap line to post somewhere, built server-side so its wording "
                    "cannot drift from the scoring. Deliberately SPOILER-FREE: it carries "
                    "the challenge and the outcome and never a player who was picked, "
                    "because everyone gets the same deal and a reader should get the "
                    "question rather than the answer. Null until played.")
    state: str | None = Field(
        description="a fresh draft state for this player's own deal; null once played")
    anonymous: bool = Field(
        default=False,
        description="true when playing signed out: the result is scored exactly as a ranked "
                    "one but not recorded -- until the player signs in and claims it -- and "
                    "nothing about the player is stored")
    would_rank: int | None = Field(
        default=None,
        description="for an anonymous result only: where it WOULD stand on today's board, "
                    "out of players_today + 1. Never a real rank -- nothing was recorded.")


class DailySubmitIn(BaseModel):
    state: str
    claim: bool = Field(
        default=False,
        description="signed in, record the attempt this browser made signed out instead of "
                    "playing again. The state must be the one dealt to this browser's "
                    "device id (the X-Daily-Device header).")


class DailyBoardRow(BaseModel):
    rank: int
    username: str
    objective_met: bool
    margin: int
    bonus_points: int
    bonuses: list[str]
    margin_words: str = Field(description="the margin in words, against the day's own "
                                          "requirement -- the same wording as the result")
    kit: dict | None = Field(default=None, description="the account's team kit, if it has one")


def _daily_innings_out(innings, *, bowled_by_a_player: bool) -> dict:
    """An innings for the daily scorecard, with the bowling card dropped when nobody
    actually bowled it.

    A LEGACY chase's innings were played against the synthetic league-average attack that
    fixed the day's target. Those bowlers are named "bowler 1".."bowler 5" and are not
    people; putting them on a scorecard would credit wickets to somebody who does not
    exist. The batting is entirely real and stays. Every kind generated today plays both
    innings with real attacks, so both cards are shown in full."""
    out = _innings_out(innings).model_dump()
    if not bowled_by_a_player:
        out["bowling"] = []
        # The same reason reaches the live scoreboard: a five-for by "bowler 3" would be
        # a celebration of somebody who does not exist, and so would his running figures.
        out["milestones"] = [m for m in out["milestones"]
                             if m["kind"] in ("fifty", "hundred")]
        for o in out["over_log"]:
            o["bowler_balls"] = o["bowler_runs"] = o["bowler_wickets"] = 0
    return out


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _daily_match_out(play, scenario) -> dict:
    """A daily match in `ResultOut`'s own shape.

    Deliberately the same shape rather than a new one: `renderScorecard` and the
    over-by-over reveal already read it, and a second shape would mean a second renderer
    for the same thing. `home` is simply whoever batted first, which is what it means
    everywhere else in this engine.

    Everything kind-specific is read off `DayPlay`, which knows it for certain because it
    built the innings. This used to re-derive `kind == "defend_by"` here, and that is what
    made it wrong once already -- reporting the second side as the winner handed a defence
    the player had just won by 77 runs to the opposition. It is also what would have gone
    stale the moment a fourth kind existed."""
    first, second = play.first, play.second
    player_is_first = play.player_bats_first
    player_label = play.first_label if player_is_first else play.second_label
    other_label = play.second_label if player_is_first else play.first_label
    # From the innings themselves rather than from the margin: a margin is in the day's own
    # unit, and "balls to spare" being positive says nothing about who won.
    player_won = first.runs > second.runs if player_is_first else second.chased
    # The player's own side is no single franchise, so only the opposition has a crest.
    opposition = _fs_crest(scenario.opposition_fs_id)
    return {
        "stage": f"Daily · {scenario.stage}",
        "home": play.first_label, "away": play.second_label,
        "home_crest": None if player_is_first else opposition,
        "away_crest": opposition if player_is_first else None,
        "home_score": _score(first.runs, first.wickets),
        "away_score": _score(second.runs, second.wickets),
        "winner": (player_label if player_won else other_label)
                  if first.runs != second.runs else None,
        # The day's own wording, which knows what was ASKED -- `summary` alone said "1.0
        # overs to spare" for a chase that took 19 on a day allowing 17.
        "margin": _sentence(daily_lib.outcome_words(scenario, play.outcome.objective_met,
                                                    play.outcome.margin)),
        "yours": True,
        # [A151] which side is the player's, so the page can put their kit on it.
        "you_home": player_is_first,
        "home_innings": _daily_innings_out(first, bowled_by_a_player=play.first_real_bowling),
        "away_innings": _daily_innings_out(second, bowled_by_a_player=play.second_real_bowling),
        # A level daily still goes to a super over -- the day's own objective is a margin
        # and is unmoved by one, so this is shown and never scored. `winner` above stays
        # null on a level match for exactly that reason: the DAY was not won.
        "super_overs": [so.model_dump() for so in _super_overs_out(play)],
    }


def _anon_daily_out(conn, player: str, day, finished_state: str | None) -> DailyOut:
    """An anonymous player's view of today: a fresh deal, or -- when the page hands back
    the finished state it kept -- that attempt scored, played and placed against the real
    board, with nothing written anywhere.

    The page holds the state and re-sends it on a reload, so the result survives a refresh
    without a row; the server re-derives the same match every time for the reason the
    ranked path does (the match is a pure function of the day and the state)."""
    from game.scenarios import BONUS_LABELS, bonuses_on_offer
    result = match = share = would = None
    players = daily_lib.players_today(conn, day.challenge_date)
    if finished_state is not None:
        outcome = daily_lib.mark(STATE["deck"], STATE["model"], day, player, finished_state)
        result = {"state": finished_state, "objective_met": outcome.objective_met,
                  "margin": outcome.margin, "bonus_points": outcome.bonus_points,
                  "bonuses": list(outcome.bonuses_met)}
        # No rank and no streak in the shared line: neither exists for somebody who was
        # never recorded, and a line claiming one would be a figure nothing backs.
        share = daily_lib.share_text(day, result)
        would = daily_lib.would_rank(conn, day.challenge_date, outcome)
        result = dict(result, bonus_labels=[BONUS_LABELS.get(b, b) for b in result["bonuses"]],
                      outcome=daily_lib.outcome_words(day.scenario, outcome.objective_met,
                                                      outcome.margin))
        play = daily_lib.play_and_score(STATE["deck"], STATE["model"], day, player,
                                        finished_state)
        match = _daily_match_out(play, day.scenario)
    return DailyOut(
        challenge_date=str(day.challenge_date),
        scenario=day.scenario.describe(),
        kind=day.scenario.kind,
        margin_unit=day.scenario.margin_unit,
        opposition=day.scenario.opposition_name,
        opposition_crest=_fs_crest(day.scenario.opposition_fs_id),
        stage=day.scenario.stage,
        target=(None if day.scenario.target is None else day.scenario.target + 1),
        bonuses=[BONUS_LABELS[b] for b in bonuses_on_offer(day.scenario)],
        played=result is not None,
        result=result,
        state=(None if result is not None
               else sess.encode(daily_lib.player_seed(day.challenge_date, player), ())),
        players_today=players,
        match=match,
        share_text=share,
        anonymous=True,
        would_rank=would,
    )


def _daily_out(conn, account_id: int | str, day,
               finished_state: str | None = None) -> DailyOut:
    if daily_lib.is_anonymous(account_id):
        return _anon_daily_out(conn, account_id, day, finished_state)
    from game.scenarios import BONUS_LABELS, bonuses_on_offer
    result = daily_lib.result_for(conn, day.challenge_date, account_id)
    # The key the recorded state was drafted under: the account's own, unless it was a
    # signed-out attempt the account claimed. Internal -- never sent to the page.
    dealt_as = result.pop("dealt_as") if result is not None else None
    # Read whether or not today has been played: an unplayed day still has a streak to
    # keep, and that is precisely when saying so is worth anything.
    streak, longest = daily_lib.streaks(
        daily_lib.played_dates(conn, account_id), day.challenge_date)
    rank = players = None
    share = match = None
    if result is not None:
        rank = daily_lib.rank_of(conn, day.challenge_date, account_id)
        players = daily_lib.players_today(conn, day.challenge_date)
        # Built BEFORE the labels are attached: `share_text` maps the raw keys itself, and
        # handing it a dict already carrying labels would just be two spellings of the same
        # mapping in flight at once.
        share = daily_lib.share_text(day, result, rank, players, streak)
        # The page shows what was earned in words, not the storage key -- the result screen
        # was reading "finished_early" straight out of the database at the player.
        result = dict(result, bonus_labels=[BONUS_LABELS.get(b, b)
                                            for b in (result.get("bonuses") or [])],
                      outcome=daily_lib.outcome_words(day.scenario, result["objective_met"],
                                                      result["margin"]))
        play = daily_lib.play_and_score(STATE["deck"], STATE["model"], day,
                                        dealt_as or account_id, result["state"])
        match = _daily_match_out(play, day.scenario)
    return DailyOut(
        can_reset=_may_reset_daily(account_id),
        challenge_date=str(day.challenge_date),
        scenario=day.scenario.describe(),
        kind=day.scenario.kind,
        margin_unit=day.scenario.margin_unit,
        opposition=day.scenario.opposition_name,
        opposition_crest=_fs_crest(day.scenario.opposition_fs_id),
        stage=day.scenario.stage,
        target=(None if day.scenario.target is None else day.scenario.target + 1),
        bonuses=[BONUS_LABELS[b] for b in bonuses_on_offer(day.scenario)],
        played=result is not None,
        result=result,
        state=(None if result is not None
               else sess.encode(daily_lib.player_seed(day.challenge_date, account_id), ())),
        rank=rank,
        players_today=players or 0,
        streak=streak,
        longest_streak=longest,
        match=match,
        share_text=share,
    )


class DailyTeaserOut(BaseModel):
    challenge_date: str
    scenario: str
    opposition: str
    crest: str | None = None


@app.get("/api/daily/today", response_model=DailyTeaserOut)
def daily_teaser(response: Response) -> DailyTeaserOut:
    """Today's challenge in one line, for the home page. The same for everybody, so it is
    cached at the edge: the home page stays off the database for all but the first visitor
    in each window. Up to five minutes stale across midnight UTC, which the /daily page
    itself never is."""
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
    response.headers["Cache-Control"] = "public, max-age=300, s-maxage=300"
    return DailyTeaserOut(
        challenge_date=str(day.challenge_date), scenario=day.scenario.describe(),
        opposition=day.scenario.opposition_name,
        crest=_fs_crest(day.scenario.opposition_fs_id))


def _fs_crest(fs_id: int) -> str | None:
    """The crest of one franchise-season in the deck, read off its own cards. None when
    no deck is loaded: a crest is decoration and must never be what fails a response."""
    deck = STATE.get("deck")
    if deck is None or fs_id is None:
        return None
    squad = deck.cards_by_fs.get(fs_id) or []
    return crest_url(squad[0].franchise, squad[0].season_year) if squad else None


@app.get("/api/daily", response_model=DailyOut)
def daily_today(request: Request) -> DailyOut:
    account_id = _daily_player(request)
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        return _daily_out(conn, account_id, day)


def _daily_session(conn, account_id: int | str, state: str, day) -> sess.Session:
    """Replay one daily state against the day's own deck, refusing a seed this player was
    never dealt -- the check `web.daily.decode_own_state` exists for."""
    try:
        seed, moves = daily_lib.decode_own_state(state, day.challenge_date, account_id)
    except (daily_lib.DailyError, sess.InvalidState) as exc:
        # InvalidState too: a state that will not even parse is the caller's error (400),
        # exactly as the solo draft answers it -- it used to escape as a 500.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return daily_lib.replay_day(STATE["deck"], day.challenge_date, account_id,
                                     day.deck_fs_ids, moves,
                                     unique_deals=day.scenario.deal_unique)
    except sess.InvalidState as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/daily/draft/{state}", response_model=SessionOut)
def daily_draft(state: str, request: Request) -> SessionOut:
    account_id = _daily_player(request)
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        return _session_out(_daily_session(conn, account_id, state, day))


@app.post("/api/daily/draft/{state}/pick", response_model=SessionOut)
def daily_pick(state: str, body: PickIn, request: Request) -> SessionOut:
    """One move, pick and placement together, exactly as the solo draft (A73). There is no
    reroll route here at all -- not merely a refusal, but no endpoint: today's picks are
    meant to be final and from memory, and everybody is answering the same question off the
    same squads."""
    account_id = _daily_player(request)
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        current = _daily_session(conn, account_id, state, day)
        if current.squad_complete:
            raise HTTPException(status_code=409, detail="this squad is already full")
        seed, moves = sess.decode(state)
        return _session_out(_daily_session(
            conn, account_id, sess.encode(seed, moves + (sess.Pick(body.index, body.slot),)),
            day))


@app.post("/api/daily/draft/{state}/reposition", response_model=SessionOut)
def daily_reposition(state: str, body: RepositionIn, request: Request) -> SessionOut:
    """Rearranging the order IS allowed here, unlike rerolling: it is skill applied to what
    you were dealt rather than an escape from it. Still bounded by A76 eligibility.

    [A157] Also once the twelve is complete, right up until it is played: there every slot
    is full, so a reposition is a swap, kept as one `Arrange` segment (`sess.with_swap`)
    rather than appended, so the state cannot outgrow its move cap however long somebody
    spends on the order. A twelve already submitted is past this: the result screen has no
    draft to send, and the attempt is recorded once (`daily_results`' primary key)."""
    account_id = _daily_player(request)
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        current = _daily_session(conn, account_id, state, day)
        seed, moves = sess.decode(state)
        if current.squad_complete:
            try:
                arranged = sess.with_swap(current, body.from_slot, body.to_slot)
            except sess.InvalidState as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return _session_out(_daily_session(conn, account_id,
                                               sess.encode(seed, arranged), day))
        return _session_out(_daily_session(
            conn, account_id,
            sess.encode(seed, moves + (sess.Reposition(body.from_slot, body.to_slot),)),
            day))


@app.post("/api/daily/submit", response_model=DailyOut)
def daily_submit(body: DailySubmitIn, request: Request) -> DailyOut:
    """Mark the attempt and record it. The client sends a state and never a score --
    everything is recomputed here, so a fabricated submission either fails to replay or
    replays into a real, played result.

    Signed out, the same checks and the same scoring run and nothing is written: the page
    keeps the state and sends it again on a reload. Signed in afterwards, it sends that same
    state once more with `claim` and the attempt is recorded and ranked [A194]."""
    account_id = _daily_player(request)
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        try:
            if daily_lib.is_anonymous(account_id):
                return _daily_out(conn, account_id, day, finished_state=body.state)
            dealt_as = None
            if body.claim:
                if daily_lib.is_anonymous(account_id):
                    raise daily_lib.DailyError("sign in to claim a signed-out attempt")
                dealt_as = daily_lib.anon_key(request.headers.get(DAILY_DEVICE_HEADER))
            daily_lib.submit(conn, day.challenge_date, account_id, body.state,
                             STATE["deck"], STATE["model"], dealt_as=dealt_as)
        except daily_lib.DailyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except sess.InvalidState as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _daily_out(conn, account_id, day)


@app.post("/api/daily/reset", response_model=DailyOut)
def daily_reset(request: Request) -> DailyOut:
    """Discard your OWN attempt at today and play it again.

    Answers 404 rather than 403 to anyone not named by DAILY_RESET_ACCOUNT_ID, and 404
    when the variable is unset at all: a privileged route should not advertise that it
    exists to the people who may not use it.

    The permission and the deletion are checked in two different places on purpose. Here
    decides WHO may call it; `daily_lib.reset_attempt` scopes the statement itself to the
    caller's own session account, so the worst a mistake in this function can do is let
    somebody discard their own attempt. Nothing reachable from here can touch another
    player's row, and nothing touches the challenge -- deleting that would cascade into
    everybody else's result for the day.
    """
    account_id = _require_account(request)
    if not _may_reset_daily(account_id):
        raise HTTPException(status_code=404, detail="not found")
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        daily_lib.reset_attempt(conn, day.challenge_date, account_id)
        return _daily_out(conn, account_id, day)


@app.get("/api/daily/leaderboard", response_model=list[DailyBoardRow])
def daily_board(request: Request, response: Response, limit: int = 50,
                scope: Literal["everyone", "following"] = "everyone") -> list[DailyBoardRow]:
    """Public to everyone, signed in or not. Not gated on having played: seeing what today
    asked and who is doing well is most of the reason to come back tomorrow, and for a
    signed-out visitor it is most of the reason to make an account.

    `scope=following` [A344] keeps the caller and the players they follow, ranked among
    themselves; it depends on who is asking, so it is never cached."""
    only = None
    if scope == "following":
        response.headers["Cache-Control"] = "no-store"
        me = _current_account_id(request)
        if me is None:
            raise HTTPException(status_code=401, detail="sign in to see the people you follow")
    with _db() as conn:
        day = daily_lib.ensure_day(conn, _today(), STATE["deck"], STATE["model"])
        if scope == "following":
            only = social.following_ids(conn, me) | {me}
        rows = daily_lib.leaderboard(conn, day.challenge_date, limit, only=only)
    return [DailyBoardRow(rank=i, margin_words=daily_lib.outcome_words(
                              day.scenario, r["objective_met"], r["margin"]), **r)
            for i, r in enumerate(rows, 1)]


@app.post("/api/rooms", response_model=CreatedRoomOut)
def create_room(body: CreateRoomIn, request: Request) -> CreatedRoomOut:
    with _db() as conn:
        try:
            room, player_id = rooms.create_room(
                conn, body.format, body.timer_seconds, body.host_name, body.draft_mode,
                body.is_open, body.game, body.kit.model_dump() if body.kit else None,
                body.trades, body.legends,
                kit_premium_ok=_kit_premium_ok(conn, request,
                                               body.kit.colour if body.kit else None),
                pro=body.pro and _require_pass(conn, request, "A Pro room needs a pass."))
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return CreatedRoomOut(
            player_id=player_id,
            room=_room_state_out(room, STATE["deck"], caller_id=player_id))


@app.post("/api/rooms/{code}/join", response_model=CreatedRoomOut)
def join_room(code: str, body: JoinRoomIn, request: Request) -> CreatedRoomOut:
    with _db() as conn:
        try:
            room, player_id = rooms.join_room(
                conn, code, body.name, STATE["deck"],
                body.kit.model_dump() if body.kit else None,
                kit_premium_ok=_kit_premium_ok(conn, request,
                                               body.kit.colour if body.kit else None))
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return CreatedRoomOut(
            player_id=player_id,
            room=_room_state_out(room, STATE["deck"], caller_id=player_id))


@app.post("/api/rooms/{code}/leave", response_model=RoomStateOut)
def leave_room(code: str, body: HostActionIn) -> RoomStateOut:
    """A non-host seat leaving the LOBBY frees it for real -- see `rooms.leave_room`'s
    own docstring for why this is a real seat removal, not just the caller going home.
    Refused once drafting has started, and refused for the host (nobody to hand the
    room off to)."""
    with _db() as conn:
        try:
            room = rooms.leave_room(conn, code, body.player_id)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        voice.drop(conn, code, body.player_id)    # [A362] out of the room, out of the call
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/kick", response_model=RoomStateOut)
def kick_room_player(code: str, body: KickPlayerIn) -> RoomStateOut:
    """The host's mirror of `/leave` -- see `rooms.kick_player`'s own docstring. Same
    scope: lobby only, and the host itself can never be the target."""
    with _db() as conn:
        try:
            room = rooms.kick_player(conn, code, body.player_id, body.target_id)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        voice.drop(conn, code, body.target_id)    # [A362]
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/start", response_model=RoomStateOut)
def start_room(code: str, body: HostActionIn) -> RoomStateOut:
    """Host-only. Fills every seat still empty with a CPU seat and starts the first
    turn's clock -- a CPU's own twelve is no longer drafted up front (see web.rooms'
    own docstring): it depends on what humans take at their own turns, so it resolves
    turn by turn like everyone else, instantly whenever its turn comes up."""
    with _db() as conn:
        try:
            room = rooms.start_room(conn, code, body.player_id, STATE["deck"])
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/play-again", response_model=RoomStateOut)
def play_again_room(code: str, body: HostActionIn) -> RoomStateOut:
    """Any seated player, not the host only -- resets a finished ('complete' or
    'failed') room back to its own lobby: same code, same seats, same format/timer/
    draft_mode, but a fresh seed and both move logs cleared, ready for the host to
    start a new draft. Idempotent (see `rooms.play_again`'s own docstring), so it's
    safe for more than one player to click "play again" without coordinating."""
    with _db() as conn:
        try:
            room = rooms.play_again(conn, code, body.player_id)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class WatchRoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@app.post("/api/rooms/{code}/watch", response_model=CreatedRoomOut)
def watch_room(code: str, body: WatchRoomIn) -> CreatedRoomOut:
    """[A345] Join a Pro auction room to watch, at any stage. No account: a name only.
    `player_id` in the answer is the watcher's own id, kept by the page like a seat's."""
    with _db() as conn:
        try:
            room, watcher_id = rooms.watch_room(conn, code, body.name)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
    return CreatedRoomOut(player_id=watcher_id,
                          room=_room_state_out(room, STATE["deck"], caller_id=watcher_id))


# --- scheduling, ready and the host [A361] ----------------------------------------------

class RoomScheduleIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    at: float | None = Field(default=None, description="epoch seconds; null clears it")


class RoomReadyIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    on: bool


class RoomHandHostIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=64)


def _room_act(code: str, player_id: str, act) -> RoomStateOut:
    with _db() as conn:
        try:
            room = act(conn)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
    return _room_state_out(room, STATE["deck"], caller_id=player_id)


@app.post("/api/rooms/{code}/schedule", response_model=RoomStateOut)
def room_schedule(code: str, body: RoomScheduleIn) -> RoomStateOut:
    """The host sets or clears when the room is planned to start. Never a hard start."""
    return _room_act(code, body.player_id,
                     lambda conn: rooms.set_schedule(conn, code, body.player_id, body.at))


@app.post("/api/rooms/{code}/ready", response_model=RoomStateOut)
def room_ready(code: str, body: RoomReadyIn) -> RoomStateOut:
    return _room_act(code, body.player_id,
                     lambda conn: rooms.set_ready(conn, code, body.player_id, body.on))


@app.post("/api/rooms/{code}/host/hand", response_model=RoomStateOut)
def room_hand_host(code: str, body: RoomHandHostIn) -> RoomStateOut:
    return _room_act(code, body.player_id,
                     lambda conn: rooms.hand_host(conn, code, body.player_id, body.target))


@app.post("/api/rooms/{code}/host/claim", response_model=RoomStateOut)
def room_claim_host(code: str, body: HostActionIn) -> RoomStateOut:
    """A seated player takes over a scheduled room whose host has not turned up."""
    return _room_act(code, body.player_id,
                     lambda conn: rooms.claim_host(conn, code, body.player_id))


# --- chat [A360] -----------------------------------------------------------------------
#
# A page fetches here only when the room poll's `chat_seq` moves (web/room_chat.py), so these
# are not polled. Reading needs only the code, like the room itself (A345's stated limit);
# posting and moderating need the caller's own id.

class ChatMessageOut(BaseModel):
    id: int
    name: str
    kind: str = Field(description="'text' or 'system'")
    body: str | None = Field(description="null once the host has removed it")
    hidden: bool
    team: str | None = Field(description="an auction seat's franchise short")
    kit_colour: str | None = Field(description="a draft seat's kit colour key")
    host: bool
    watcher: bool
    mine: bool
    at: float
    can_mute: bool = Field(description="the caller is the host and may remove or mute")
    private: bool = Field(default=False, description="[A366] a private message: only its "
                          "sender and recipient ever receive it")
    with_name: str | None = Field(default=None, description="[A366] the other side of a "
                                  "private message, by name")
    card: dict | None = Field(default=None, description="[A366] a trade card's facts")
    event: bool = Field(default=False, description="[A365] an auction event line")


class ChatReactionOut(BaseModel):
    message: int
    emoji: str
    n: int
    mine: bool


class ChatDmOut(BaseModel):
    to: str = Field(description="a handle (A364), never an id")
    name: str


class ChatMuteOut(BaseModel):
    id: int
    name: str


class ChatOut(BaseModel):
    messages: list[ChatMessageOut]
    may_post: bool
    why_not: str | None = None
    is_host: bool
    watchers_can_post: bool
    muted: list[ChatMuteOut] = Field(default_factory=list, description="the host's only")
    seq: int
    reactions: list[ChatReactionOut] = Field(default_factory=list, description="[A365] the "
                                             "reactions of every message whose reactions "
                                             "changed since `after`")
    dm_off: bool = Field(default=False, description="[A366] you have turned private "
                         "messages off")
    dm_to: list[ChatDmOut] = Field(default_factory=list, description="[A366] whom you may "
                                   "message privately")


class ChatPostIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    body: str = Field(min_length=1, max_length=2000)
    after: int = Field(default=0, ge=0, description="the newest message the page holds")
    to: str | None = Field(default=None, max_length=64,
                           description="[A366] a handle: makes it a private message")


class ChatReactIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    message: int = Field(ge=1)
    emoji: str = Field(min_length=1, max_length=8)
    after: int = Field(default=0, ge=0)


class ChatDmIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    on: bool


class ChatCardIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    offer: int = Field(ge=0)
    after: int = Field(default=0, ge=0)


class ChatModIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    message: int = Field(ge=1)


class ChatUnmuteIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    mute: int = Field(ge=1)


class ChatWatchersIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)
    on: bool


def _chat_call(code: str, player_id: str | None, act, after: int = 0) -> ChatOut:
    """Load the room without a lock (chat touches nothing the room's moves depend on), run
    `act`, and answer with the chat as it now is for the caller."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
            if act is not None:
                act(conn, room)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        if act is not None:
            room = rooms._load_room(conn, code, lock=False)
        out = room_chat.fetch(conn, room, player_id, after)
    return ChatOut(**out)


@app.get("/api/rooms/{code}/chat", response_model=ChatOut)
def room_chat_get(code: str, player_id: str | None = None, after: int = 0) -> ChatOut:
    return _chat_call(code, player_id, None, after)


@app.post("/api/rooms/{code}/chat", response_model=ChatOut)
def room_chat_post(code: str, body: ChatPostIn) -> ChatOut:
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.post(conn, room, body.player_id, body.body,
                                                        to=body.to),
                      body.after)


@app.post("/api/rooms/{code}/chat/react", response_model=ChatOut)
def room_chat_react(code: str, body: ChatReactIn) -> ChatOut:
    """[A365] Add a reaction, or take it back."""
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.react(conn, room, body.player_id,
                                                         body.message, body.emoji),
                      body.after)


@app.post("/api/rooms/{code}/chat/dm", response_model=ChatOut)
def room_chat_dm(code: str, body: ChatDmIn) -> ChatOut:
    """[A366] Turn private messages to you on or off in this room."""
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.set_dm(conn, room, body.player_id, body.on))


@app.post("/api/rooms/{code}/chat/card", response_model=ChatOut)
def room_chat_card(code: str, body: ChatCardIn) -> ChatOut:
    """[A366] Post one of your own open trade offers into the chat."""
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.post_trade_card(
                          conn, room, STATE["deck"], body.player_id, body.offer),
                      body.after)


@app.post("/api/rooms/{code}/chat/remove", response_model=ChatOut)
def room_chat_remove(code: str, body: ChatModIn) -> ChatOut:
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.remove(conn, room, body.player_id,
                                                          body.message))


@app.post("/api/rooms/{code}/chat/mute", response_model=ChatOut)
def room_chat_mute(code: str, body: ChatModIn) -> ChatOut:
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.mute(conn, room, body.player_id,
                                                        body.message))


@app.post("/api/rooms/{code}/chat/unmute", response_model=ChatOut)
def room_chat_unmute(code: str, body: ChatUnmuteIn) -> ChatOut:
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.unmute(conn, room, body.player_id,
                                                          body.mute))


@app.post("/api/rooms/{code}/chat/watchers", response_model=ChatOut)
def room_chat_watchers(code: str, body: ChatWatchersIn) -> ChatOut:
    return _chat_call(code, body.player_id,
                      lambda conn, room: room_chat.set_watchers(conn, room, body.player_id,
                                                                body.on))


# --- voice [A362] ------------------------------------------------------------------------
#
# Cloudflare carries the audio; these routes only decide who may do what and pass the setup
# messages through (web/voice.py). A page fetches the call when the room poll's `voice_seq`
# moves. Every route answers with no seat id and no Cloudflare id in it.

class VoicePersonOut(BaseModel):
    tag: str = Field(description="this server's handle on a person in the call; nothing else")
    name: str
    team: str | None
    kit_colour: str | None
    host: bool
    sending: bool = Field(description="their mic is reaching the call")
    rev: int = Field(description="moves when they start sending afresh: pull them again")
    muted: bool = Field(description="the host has muted them")
    you: bool


class VoiceOut(BaseModel):
    people: list[VoicePersonOut]
    in_call: bool
    muted: bool = Field(description="the host has muted the caller")
    may_join: bool
    why_not: str | None = None
    is_host: bool
    max: int
    seq: int


class VoiceJoinOut(BaseModel):
    voice: VoiceOut
    ice_servers: list[dict]
    tag: str


class VoiceIn(BaseModel):
    player_id: str = Field(min_length=1, max_length=64)


class VoicePublishIn(VoiceIn):
    sdp: str = Field(min_length=1, max_length=30000)
    mid: str = Field(min_length=1, max_length=16, pattern=r"^[0-9A-Za-z_-]+$")


class VoicePullIn(VoiceIn):
    tags: list[str] = Field(max_length=20)


class VoiceAnswerIn(VoiceIn):
    sdp: str = Field(min_length=1, max_length=30000)


class VoiceMuteIn(VoiceIn):
    tag: str = Field(min_length=1, max_length=16)
    on: bool


class VoiceSdpOut(BaseModel):
    sdp: str | None
    tracks: list[dict] = Field(default_factory=list,
                               description="[{tag, mid, rev}]: which receiving slot is whose")


def _voice_call(code: str, player_id: str | None, act):
    """Load the room without a lock (voice touches nothing the room's moves depend on), run
    `act`, and map a refusal to 400 (404 for no room) and Cloudflare trouble to 503."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
            out = act(conn, room)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except voice.VoiceUnavailable as exc:
            print(f"[voice] {code}: {exc}", file=sys.stderr)
            raise HTTPException(status_code=503,
                                detail="Voice is not reachable right now. Try again.") from exc
        return out


def _voice_out(conn, code: str, player_id: str | None) -> VoiceOut:
    room = rooms._load_room(conn, code, lock=False)
    return VoiceOut(**voice.call(conn, room, player_id))


@app.get("/api/rooms/{code}/voice", response_model=VoiceOut)
def room_voice_get(code: str, player_id: str | None = None) -> VoiceOut:
    return _voice_call(code, player_id,
                       lambda conn, room: VoiceOut(**voice.call(conn, room, player_id)))


@app.post("/api/rooms/{code}/voice/join", response_model=VoiceJoinOut)
def room_voice_join(code: str, body: VoiceIn) -> VoiceJoinOut:
    def act(conn, room):
        out = voice.join(conn, room, body.player_id)
        return VoiceJoinOut(voice=_voice_out(conn, code, body.player_id),
                            ice_servers=out["ice_servers"], tag=out["tag"])
    return _voice_call(code, body.player_id, act)


@app.post("/api/rooms/{code}/voice/publish", response_model=VoiceSdpOut)
def room_voice_publish(code: str, body: VoicePublishIn) -> VoiceSdpOut:
    return _voice_call(code, body.player_id, lambda conn, room: VoiceSdpOut(
        **voice.publish(conn, room, body.player_id, body.sdp, body.mid)))


@app.post("/api/rooms/{code}/voice/pull", response_model=VoiceSdpOut)
def room_voice_pull(code: str, body: VoicePullIn) -> VoiceSdpOut:
    return _voice_call(code, body.player_id, lambda conn, room: VoiceSdpOut(
        **voice.pull(conn, room, body.player_id, body.tags)))


@app.post("/api/rooms/{code}/voice/answer", status_code=204)
def room_voice_answer(code: str, body: VoiceAnswerIn) -> Response:
    _voice_call(code, body.player_id,
                lambda conn, room: voice.answer(conn, room, body.player_id, body.sdp))
    return Response(status_code=204)


@app.post("/api/rooms/{code}/voice/leave", response_model=VoiceOut)
def room_voice_leave(code: str, body: VoiceIn) -> VoiceOut:
    def act(conn, room):
        voice.leave(conn, room, body.player_id)
        return _voice_out(conn, code, body.player_id)
    return _voice_call(code, body.player_id, act)


@app.post("/api/rooms/{code}/voice/mute", response_model=VoiceOut)
def room_voice_mute(code: str, body: VoiceMuteIn) -> VoiceOut:
    def act(conn, room):
        voice.mute(conn, room, body.player_id, body.tag, body.on)
        return _voice_out(conn, code, body.player_id)
    return _voice_call(code, body.player_id, act)


@app.post("/api/rooms/{code}/unwatch")
def unwatch_room(code: str, body: HostActionIn) -> dict:
    """[A345] A watcher leaves."""
    with _db() as conn:
        try:
            rooms.unwatch(conn, code, body.player_id)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
    return {"ok": True}


class HostWatchIn(BaseModel):
    player_id: str
    on: bool


@app.post("/api/rooms/{code}/host-watch", response_model=RoomStateOut)
def room_host_watch(code: str, body: HostWatchIn) -> RoomStateOut:
    """[A345] The host gives up their seat to run the room without playing, or takes one
    back. Needs no pass check of its own: it comes with a Pro room, and only a pass holder
    can make a room Pro (A311)."""
    with _db() as conn:
        try:
            room = rooms.set_host_watch(conn, code, body.player_id, body.on)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.get("/api/rooms/open", response_model=list[OpenRoomOut])
def list_open_rooms() -> list[OpenRoomOut]:
    """The public browse list -- open, still-joinable rooms, newest first. Declared
    textually BEFORE `GET /api/rooms/{code}` below: FastAPI/Starlette matches routes in
    declaration order, so with the order reversed this path would be swallowed by
    `{code}` as a literal (nonexistent) room code lookup instead of ever reaching here."""
    with _db() as conn:
        return [
            OpenRoomOut(
                code=r.code, format=r.format, seats_filled=r.seats_filled,
                seats_total=rooms.ROOM_FORMATS[r.format], timer_seconds=r.timer_seconds,
                draft_mode=r.draft_mode, host_name=r.host_name, game=r.game,
                trades=r.trades, watchable=r.watchable, scheduled_at=r.scheduled_at)
            for r in rooms.list_open_rooms(conn)
        ]


@app.get("/api/rooms/{code}", response_model=RoomStateOut)
def get_room(code: str, player_id: str | None = None) -> RoomStateOut:
    """Poll target. Resolves any expired turn (auto-picking whoever timed out, or
    instantly resolving a CPU's turn) before returning, so a slow-polling client still
    sees an up-to-date room. `player_id` identifies the caller so only the currently
    active seat's own options are ever sent back to them -- everyone else sees that
    seat's franchise/season and every seat's team-so-far, never anyone's options."""
    with _db() as conn:
        try:
            room = rooms.room_state(conn, code, STATE["deck"], caller=player_id)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        rooms.note_presence(conn, room, player_id)    # [A361] at most every 20 seconds
    # After the commit: a poll that caught the room up took the row lock to do it [A146].
    return _room_state_out(room, STATE["deck"], caller_id=player_id)


def _stale_move_response(exc: rooms.StaleMove, caller_id: str) -> JSONResponse:
    """[A146] A refused move answers 409 WITH the room as it really is now, so the page
    redraws on this response instead of sitting on the state the player clicked against
    until its next poll -- which is most of what "my bid wasn't taken" looked like: the
    refusal arrived and the stale price stayed on screen."""
    out = _room_state_out(exc.room, STATE["deck"], caller_id=caller_id)
    return JSONResponse(status_code=409,
                        content={"detail": str(exc), "room": out.model_dump(mode="json")})


@app.post("/api/rooms/{code}/pick", response_model=RoomStateOut)
def room_pick(code: str, body: RoomPickIn):
    # The response is built AFTER the `with` block, i.e. after the commit that releases
    # the room's row lock [A146]: building it holds nothing the next seat's request needs.
    with _db() as conn:
        try:
            room = rooms.submit_pick(conn, code, body.player_id, body.index, body.slot,
                                     STATE["deck"], picks_made=body.picks_made)
            stale = None
        except rooms.StaleMove as exc:
            stale = exc
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if stale is not None:
        return _stale_move_response(stale, body.player_id)
    return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class FranchiseIn(BaseModel):
    player_id: str
    short: str


class RoomKitIn(KitIn):
    player_id: str


class _LotMoveIn(BaseModel):
    player_id: str
    # [A146] Which lot the page was showing. Optional so an older page still works; when
    # given, a move that arrives after its lot closed is refused rather than landing on
    # the next one.
    lot: int | None = None
    round: str | None = None


class RoomBidIn(_LotMoveIn):
    price: int = Field(description="the price you raise to: must be the current next bid")


class RoomLimitIn(_LotMoveIn):
    max: int = Field(description="lakh; the server bids for you up to this")


class RoomPassIn(_LotMoveIn):
    scope: Literal["lot", "set", "all", "player"]    # 'player': the host skips this lot [A249]


class RoomPauseIn(BaseModel):
    player_id: str
    on: bool


class RoomSpeedIn(BaseModel):
    player_id: str
    speed: str = Field(description="[A369] quick, standard or relaxed")


class RoomFillIn(BaseModel):
    player_id: str
    index: int = Field(ge=0)


class RoomRetainIn(BaseModel):
    player_id: str
    picks: list[int] = Field(default=[], max_length=auction.MAX_RETENTIONS)


class RoomRtmIn(BaseModel):
    player_id: str
    yes: bool
    price: int | None = None
    # [A241] which question this answers, so a resent answer cannot land on another one
    lot: int | None = None
    round: str | None = None
    kind: Literal["rtm_use", "rtm_match", "rtm_raise"] | None = None


class RoomTwelveIn(BaseModel):
    player_id: str
    order: list[int] = Field(min_length=XI_SIZE, max_length=XI_SIZE)
    impact: int


@app.post("/api/rooms/{code}/franchise", response_model=RoomStateOut)
def room_franchise(code: str, body: FranchiseIn) -> RoomStateOut:
    with _db() as conn:
        try:
            room = rooms.choose_franchise(conn, code, body.player_id, body.short)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/franchise/random", response_model=RoomStateOut)
def room_franchise_random(code: str, body: HostActionIn) -> RoomStateOut:
    """The host hands every person a random franchise, in the lobby; again to reroll."""
    with _db() as conn:
        try:
            room = rooms.randomise_franchises(conn, code, body.player_id)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/kit", response_model=RoomStateOut)
def room_kit(code: str, body: RoomKitIn, request: Request) -> RoomStateOut:
    """[A151] A draft room seat chooses its team kit -- until the matches start."""
    with _db() as conn:
        try:
            room = rooms.set_kit(conn, code, body.player_id,
                                 {"name": body.name, "monogram": body.monogram,
                                  "colour": body.colour},
                                 _kit_premium_ok(conn, request, body.colour))
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


def _auction_move(code: str, player_id: str, action, *args):
    """Every auction-room move goes through `room_auction.submit`, under the row lock.
    A refusal is a 409 -- the move was reasonable when sent, but the room moved on (most
    often "outbid") -- and carries the room as it now is, so the page redraws at once.
    The response is built after the commit, so the lock is not held while it is [A146]."""
    with _db() as conn:
        try:
            room = room_auction.submit(conn, code, STATE["deck"], action, player_id, *args)
            stale = None
        except rooms.StaleMove as exc:
            stale = exc
        except (room_auction.AuctionRoomError, rooms.RoomError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if stale is not None:
        return _stale_move_response(stale, player_id)
    return _room_state_out(room, STATE["deck"], caller_id=player_id)


@app.post("/api/rooms/{code}/auction/bid", response_model=RoomStateOut)
def room_auction_bid(code: str, body: RoomBidIn):
    return _auction_move(code, body.player_id, room_auction.bid, body.price, body.lot,
                         body.round)


@app.get("/api/rooms/{code}/auction/sets", response_model=AuctionCatalogueOut)
def room_auction_sets(code: str) -> AuctionCatalogueOut:
    """[A172] An auction room's sets, for anyone in it. Read-only and lock-free."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not room_auction.is_auction(room):
        raise HTTPException(status_code=409, detail="this is not an auction room")
    if room.status == "lobby":
        return AuctionCatalogueOut(sets=[], current_set=None)
    try:
        r = room_auction.replay(room, STATE["deck"])
    except room_auction.AuctionRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with _mini_view(room.game == "mini"):
        return _catalogue_out(r.auction, r.lot, r.phase)


class RoomTeamSquadOut(BaseModel):
    team: str
    purse: int = Field(description="lakh")
    squad: list[AuctionSquadOut]


@app.get("/api/rooms/{code}/auction/squad", response_model=RoomTeamSquadOut)
def room_auction_squad(code: str, team: str) -> RoomTeamSquadOut:
    """[A345] One team's squad so far, for a watcher following it. Every player in it was
    bought on the floor or kept in the open, so nothing here is private. Read-only and
    lock-free, and fetched on demand rather than added to every poll: ten squads in the
    poll every watcher makes every two seconds would be most of what it carries."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not room_auction.is_auction(room) or room.status == "lobby":
        raise HTTPException(status_code=409, detail="no auction to follow yet")
    try:
        r = room_auction.replay(room, STATE["deck"])
    except room_auction.AuctionRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    t = next((t for t in r.auction.teams if t.short == team), None)
    if t is None:
        raise HTTPException(status_code=404, detail=f"no team {team!r} in this auction")
    with _mini_view(room.game == "mini"):
        squad = [AuctionSquadOut(card=_card(c), price=pr, retained=i < t.retained,
                                 legend=any(c is lg for lg in t.legends), how=h)
                 for i, (c, pr, h) in enumerate(zip(t.squad, t.paid,
                                                    auction.acquisitions(r.auction, t)))]
    return RoomTeamSquadOut(team=t.short, purse=t.purse, squad=squad)


@app.post("/api/rooms/{code}/auction/limit", response_model=RoomStateOut)
def room_auction_limit(code: str, body: RoomLimitIn):
    return _auction_move(code, body.player_id, room_auction.limit, body.max, body.lot,
                         body.round)


@app.post("/api/rooms/{code}/auction/pass", response_model=RoomStateOut)
def room_auction_pass(code: str, body: RoomPassIn):
    return _auction_move(code, body.player_id, room_auction.pass_lot, body.scope, body.lot,
                         body.round)


@app.post("/api/rooms/{code}/auction/pause", response_model=RoomStateOut)
def room_auction_pause(code: str, body: RoomPauseIn):
    """[A249] The host pauses (`on`) or resumes the room's auction. A repeat is a no-op."""
    return _auction_move(code, body.player_id, room_auction.set_paused, body.on)


@app.post("/api/rooms/{code}/auction/finish", response_model=RoomStateOut)
def room_auction_finish(code: str, body: RoomPauseIn):
    """[A377] A person finishes their own auction (`on`), or comes back to the bidding while
    lots are still being sold. Any person playing; a repeat is a no-op."""
    return _auction_move(code, body.player_id, room_auction.finish, body.on)


@app.post("/api/rooms/{code}/auction/speed", response_model=RoomStateOut)
def room_auction_speed(code: str, body: RoomSpeedIn):
    """[A369] The host changes how fast the clocks run, from the next lot. Every auction
    room's host; a repeat is a no-op."""
    return _auction_move(code, body.player_id, room_auction.set_speed, body.speed)


class RoomSeatIn(BaseModel):
    player_id: str
    op: str = Field(description="[A374] hand (a seat to someone without one), cpu (remove a "
                                "person: a computer team runs their franchise) or seat (give "
                                "a computer team's franchise to someone without one)")
    seat: str | None = Field(default=None, description="the person playing: a handle")
    to: str | None = Field(default=None, description="who takes it: a handle")
    franchise: str | None = Field(default=None, description="for seat: the franchise")


@app.post("/api/rooms/{code}/auction/seat", response_model=RoomStateOut)
def room_auction_seat(code: str, body: RoomSeatIn) -> RoomStateOut:
    """[A374] The host changes who plays once the bidding has started. Handing a seat over
    is every auction room's; removing a person and giving a computer team's franchise
    away are a Pro room's. A refusal is a 409 with the reason."""
    with _db() as conn:
        try:
            room, gone = room_auction.change_seat(conn, code, STATE["deck"], body.player_id,
                                                  body.op, body.seat, body.to, body.franchise)
        except (room_auction.AuctionRoomError, rooms.RoomError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        for pid in gone:
            voice.drop(conn, code, pid)               # [A362] out of the seat, out of the call
    return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class RoomAccelIn(BaseModel):
    player_id: str
    set: str | None = Field(default=None, description="[A370] the set after which the "
                            "accelerated auction is by nomination; null to turn it off")


class RoomAccelOpenIn(BaseModel):
    player_id: str
    w: int = Field(ge=1, description="[A370] the window being opened: one more than so far")
    secs: int = Field(description="its time limit, one of AccelOut.seconds")


class RoomAccelFinishIn(BaseModel):
    player_id: str


class RoomNominateIn(BaseModel):
    player_id: str
    w: int = Field(ge=1)
    names: list[str] = Field(default=[], max_length=40, description="person ids, the whole "
                             "list each time; at most AccelOut.max_names")
    done: bool = False


@app.post("/api/rooms/{code}/auction/accel", response_model=RoomStateOut)
def room_auction_accel(code: str, body: RoomAccelIn):
    """[A370] The host sets where the accelerated auction by nomination starts: in the
    lobby, or during the auction until that set is reached."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if room.status == "lobby":
            try:
                room_auction.set_accel(room, STATE["deck"], body.player_id, body.set)
            except room_auction.AuctionRoomError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            rooms._save_room(conn, room)
            return _room_state_out(room, STATE["deck"], caller_id=body.player_id)
    return _auction_move(code, body.player_id, room_auction.set_accel, body.set)


@app.post("/api/rooms/{code}/auction/accel-open", response_model=RoomStateOut)
def room_auction_accel_open(code: str, body: RoomAccelOpenIn):
    """[A370] The host opens a window of names, with its time limit."""
    return _auction_move(code, body.player_id, room_auction.accel_open, body.w, body.secs)


@app.post("/api/rooms/{code}/auction/accel-finish", response_model=RoomStateOut)
def room_auction_accel_finish(code: str, body: RoomAccelFinishIn):
    """[A370] The host ends the auction: no more names, on to the fill round."""
    return _auction_move(code, body.player_id, room_auction.accel_finish)


@app.post("/api/rooms/{code}/auction/nominate", response_model=RoomStateOut)
def room_auction_nominate(code: str, body: RoomNominateIn):
    """[A370] A person's names for this window: the whole list, saved as it changes."""
    return _auction_move(code, body.player_id, room_auction.nominate, body.w, body.names,
                         body.done)


class NomineeOut(BaseModel):
    """[A370] One player who may be named. No rating: the mini auction shows none (A298)."""
    person_id: str
    lot: int
    name: str
    set_code: str
    set_label: str
    kind: str
    bowling: str | None = Field(default=None, description="pace | spin")
    overseas: bool | None
    positions: list[int] = []
    base: int = Field(description="lakh")
    called: bool = Field(description="already called and went unsold")
    history: str | None = None
    country: str = ""
    code: str = ""
    specialism: str = ""
    batting: str = ""
    bowling_style: str = ""
    capped: str = ""
    age: float | None = None
    team_2026: str = ""
    crest: str | None = None
    ipl: int = 0
    t20i: int = 0
    note: str | None = None


class NomineesOut(BaseModel):
    window: int
    players: list[NomineeOut]


@app.get("/api/rooms/{code}/auction/nominees", response_model=NomineesOut)
def room_auction_nominees(code: str, player_id: str | None = None) -> NomineesOut:
    """[A370] Everybody who may be named in the window that is open. Read-only and
    lock-free; nobody's names are in it."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if room.game not in room_auction.ACCEL_GAMES or room.status != "auctioning":
        raise HTTPException(status_code=409, detail="nothing to name here")
    try:
        r = room_auction.replay(room, STATE["deck"])
    except room_auction.AuctionRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if r.phase != "nominate":
        raise HTTPException(status_code=409, detail="the nominations are not open")
    key = ("nominees",)
    if key not in r.memo:
        r.memo[key] = _nominees(r)
    return NomineesOut(window=r.accel_window, players=r.memo[key])


def _nominees(r) -> list[NomineeOut]:
    from web.mini_card import lot_profile
    preset = room_auction.mini_preset()
    called = {s.lot.index for s in r.auction.sales}
    out = []
    with _mini_view(True):
        for lot in r.nominable:
            c = lot.card
            p = lot_profile(preset, c.person_id) or {}
            note = (preset.notes.get(c.person_id) or "").split("\n")[0] or None
            out.append(NomineeOut(
                person_id=c.person_id, lot=lot.index, name=c.name, set_code=lot.set_code,
                set_label=_set_label(lot.set_code), kind=_kind(c),
                bowling=c.bowling_style if c.bowling_style in ("pace", "spin") else None,
                overseas=c.overseas, positions=sorted(c.positions), base=lot.base,
                called=lot.index in called, history=preset.status.get(c.person_id),
                country=p.get("country", ""), code=p.get("code", ""),
                specialism=p.get("specialism", ""), batting=p.get("batting", ""),
                bowling_style=p.get("bowling", ""), capped=p.get("capped", ""),
                age=p.get("age"), team_2026=p.get("team_2026", ""), crest=p.get("crest"),
                ipl=p.get("ipl", 0), t20i=p.get("t20i", 0), note=note))
    return out


@app.post("/api/rooms/{code}/auction/fill", response_model=RoomStateOut)
def room_auction_fill(code: str, body: RoomFillIn):
    return _auction_move(code, body.player_id, room_auction.fill, body.index)


@app.post("/api/rooms/{code}/auction/retain", response_model=RoomStateOut)
def room_auction_retain(code: str, body: RoomRetainIn):
    return _auction_move(code, body.player_id, room_auction.retain, body.picks)


@app.post("/api/rooms/{code}/auction/rtm", response_model=RoomStateOut)
def room_auction_rtm(code: str, body: RoomRtmIn):
    return _auction_move(code, body.player_id, room_auction.rtm, body.yes, body.price,
                         body.lot, body.round, body.kind)


class RoomTradesIn(BaseModel):
    player_id: str
    on: bool


@app.post("/api/rooms/{code}/legends", response_model=RoomStateOut)
def room_legends(code: str, body: RoomTradesIn) -> RoomStateOut:
    """[A215] The host turns career legends on or off, in the lobby."""
    with _db() as conn:
        try:
            room = rooms.set_legends(conn, code, body.player_id, body.on)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class RoomLegendIn(BaseModel):
    player_id: str
    slot: int = Field(default=0, ge=0, le=2, description="[A311] which of the seat's legends: "
                                                         "0 the first")
    career: str | None = Field(default=None, pattern="^[0-9a-f]{64}(@[0-9]{4})?$",
                               description="a saved career's key (GET /api/career/hall), with "
                                           "'@<year>' for one of its extra seasons [A272], or "
                                           "null to bring no legend")


@app.post("/api/rooms/{code}/legend", response_model=RoomStateOut)
def room_legend(code: str, body: RoomLegendIn, request: Request) -> RoomStateOut:
    """[A215] Bring one of YOUR saved careers' best season into this room. The career is
    read from your own Hall of Fame by the signed-in account, never sent by the page, so a
    seat cannot bring a legend it did not earn."""
    legend = None
    with _db() as conn:
        if body.career is not None:
            token = request.cookies.get(auth.COOKIE_NAME)
            account_id = auth.verify_session_cookie(token) if token is not None else None
            if account_id is None:
                raise HTTPException(status_code=401, detail="Sign in to bring a career legend.")
            legend = career_results.legend_of(conn, account_id, body.career)
            if legend is None:
                raise HTTPException(status_code=400, detail="That career cannot bring a legend: "
                                    "only careers built with skills can be used in rooms.")
            # [A269] which one, for the picker; [A284] skilled: it passed the skills check
            legend = {**legend, "career": body.career, "skilled": True}
        try:
            room = rooms.set_legend(conn, code, body.player_id, legend, body.slot,
                                    holder=_holds_pass(conn, request) if body.slot else False)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class RoomProIn(BaseModel):
    player_id: str
    on: bool


@app.post("/api/rooms/{code}/pro", response_model=RoomStateOut)
def room_pro(code: str, body: RoomProIn, request: Request) -> RoomStateOut:
    """[A311] The host makes this a Pro room, in the lobby. Turning it on needs a pass;
    turning it off does not."""
    with _db() as conn:
        if body.on:
            _require_pass(conn, request, "A Pro room needs a pass.")
        try:
            room = rooms.set_pro(conn, code, body.player_id, body.on)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not room.pro:
            voice.drop(conn, code)                # [A362] voice is a Pro room's
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class RoomRulesIn(BaseModel):
    player_id: str
    # A bound against a request of junk, not the count of rules: the lobby sends every
    # rule at once, and parse refuses any key that is not one. [A335] It was 12, exactly
    # the stage B count, so stage C's thirteenth rule made every lobby change a 422.
    rules: dict[str, int] = Field(default_factory=dict, max_length=40)


@app.post("/api/rooms/{code}/rules", response_model=RoomStateOut)
def room_rules(code: str, body: RoomRulesIn) -> RoomStateOut:
    """[A331] The host of a Pro auction room sets its house rules, in the lobby. The pass was
    asked when the room was made Pro; an empty set of rules is the standard ones."""
    with _db() as conn:
        try:
            room = rooms.set_rules(conn, code, body.player_id, body.rules)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/perks", response_model=RoomStateOut)
def room_perks(code: str, body: RoomProIn) -> RoomStateOut:
    """[A312] The host turns pass perks on or off, in the lobby. No pass needed either way:
    it is the room's consent, not a perk of its own."""
    with _db() as conn:
        try:
            room = rooms.set_perks(conn, code, body.player_id, body.on)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/match/run-back", response_model=RoomStateOut)
def room_run_back(code: str, body: HostActionIn) -> RoomStateOut:
    """[A311] A Pro room's host plays a fresh tournament with the same squads."""
    with _db() as conn:
        try:
            room = room_match_lib.run_it_back(conn, code, body.player_id, STATE["deck"],
                                              STATE["model"])
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


@app.post("/api/rooms/{code}/trades", response_model=RoomStateOut)
def room_trades(code: str, body: RoomTradesIn) -> RoomStateOut:
    """[A174] The host turns the trade window on or off, in the lobby."""
    with _db() as conn:
        try:
            room = rooms.set_trades(conn, code, body.player_id, body.on)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _room_state_out(room, STATE["deck"], caller_id=body.player_id)


class RoomOfferIn(BaseModel):
    player_id: str
    to: str = Field(description="the partner's player_id")
    give: str = Field(description="person_id of your player")
    get: str | None = Field(default=None, description="person_id of theirs; omitted for a "
                            "cash offer before a mini auction [A350]")


class RoomAnswerIn(BaseModel):
    player_id: str
    offer: int = Field(ge=0)
    yes: bool


class RoomWithdrawIn(BaseModel):
    player_id: str
    offer: int = Field(ge=0)


class RoomReadyIn(BaseModel):
    player_id: str
    on: bool = True


@app.post("/api/rooms/{code}/auction/offer", response_model=RoomStateOut)
def room_auction_offer(code: str, body: RoomOfferIn):
    return _auction_move(code, body.player_id, room_auction.offer, body.to, body.give,
                         body.get)


@app.post("/api/rooms/{code}/auction/answer", response_model=RoomStateOut)
def room_auction_answer(code: str, body: RoomAnswerIn):
    return _auction_move(code, body.player_id, room_auction.answer, body.offer, body.yes)


@app.post("/api/rooms/{code}/auction/withdraw", response_model=RoomStateOut)
def room_auction_withdraw(code: str, body: RoomWithdrawIn):
    return _auction_move(code, body.player_id, room_auction.withdraw, body.offer)


@app.post("/api/rooms/{code}/auction/ready", response_model=RoomStateOut)
def room_auction_ready(code: str, body: RoomReadyIn):
    return _auction_move(code, body.player_id, room_auction.trade_ready, body.on)


@app.post("/api/rooms/{code}/auction/trade-end", response_model=RoomStateOut)
def room_auction_trade_end(code: str, body: HostActionIn):
    return _auction_move(code, body.player_id, room_auction.end_trades)


class RoomLockIn(BaseModel):
    player_id: str
    stage: Literal["pretrade", "retain", "preretain"] | None = Field(
        default=None, description="the stage being locked; a lock for another is refused")


@app.post("/api/rooms/{code}/auction/lock", response_model=RoomStateOut)
def room_auction_lock(code: str, body: RoomLockIn):
    """[A363] The host moves the pre-auction stage on: closes trades, or locks retentions
    (anyone who has not chosen gets the default)."""
    return _auction_move(code, body.player_id, room_auction.lock_stage, body.stage)


@app.post("/api/rooms/{code}/auction/bid-start", response_model=RoomStateOut)
def room_auction_bid_start(code: str, body: HostActionIn):
    """[A363] The host opens the first lot; anything still open before it is locked."""
    return _auction_move(code, body.player_id, room_auction.start_bidding)


class RoomPreRetainIn(BaseModel):
    player_id: str
    release: list[str] = Field(default=[], max_length=25, description="person_ids to release")
    resign: list[str] = Field(default=[], max_length=25, description="person_ids to re-sign")


@app.post("/api/rooms/{code}/auction/pre-retain", response_model=RoomStateOut)
def room_auction_pre_retain(code: str, body: RoomPreRetainIn):
    """[A350] A person's retention before a Pro mini room's auction."""
    return _auction_move(code, body.player_id, room_auction.pre_retain, body.release,
                         body.resign)


class TradeCheckOut(BaseModel):
    errors: list[str]
    you: float | None = Field(default=None, description="your best twelve's change, per player")
    them: float | None = None
    purse_you: int | None = Field(default=None, description="[A350] before a mini auction: "
                                  "your purse if it goes through, in lakh")
    purse_them: int | None = None


@app.get("/api/rooms/{code}/auction/trade-check", response_model=TradeCheckOut)
def room_auction_trade_check(code: str, player_id: str, to: str, give: str,
                             get: str = "") -> TradeCheckOut:
    """[A174] What an offer would do before it is made. Read-only and lock-free, so a
    player can try pairings freely without anything being recorded."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not room_auction.is_auction(room):
        raise HTTPException(status_code=409, detail="this is not an auction room")
    try:
        r = room_auction.replay(room, STATE["deck"])
    except room_auction.AuctionRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    to = rooms.resolve_member(room, to) or to                   # [A364] a handle
    return TradeCheckOut(**room_auction.trade_check(r, player_id, to, give, get))


def _room_auction_replay(code: str):
    """(room, replay) for a read-only auction-room route: lock-free, like the sets list."""
    with _db() as conn:
        try:
            room = rooms._load_room(conn, code, lock=False)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not room_auction.is_auction(room):
        raise HTTPException(status_code=409, detail="this is not an auction room")
    try:
        return room, room_auction.replay(room, STATE["deck"])
    except room_auction.AuctionRoomError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/rooms/{code}/auction/report", response_model=AuctionReportOut)
def room_auction_report(code: str, player_id: str | None = None) -> AuctionReportOut:
    """[A232] The morning after, for a room: the same paper and table for everyone, with
    the caller's own signing and brief. Once every squad is full (the trade window, the
    twelves, or later)."""
    room, r = _room_auction_replay(code)
    if r.phase not in ("trade", "twelve", "complete"):
        raise HTTPException(status_code=409, detail="the auction is not over yet")
    a = r.auction
    you = r.team_of.get(player_id)
    twelves = {}
    for t in a.teams:
        arranged = room_auction.best_twelve_for(r, t)
        twelves[t.index] = (list(arranged[0]) + [arranged[1]]) if arranged else None
    owners = {p.franchise: p.name for p in room.players.values() if not p.is_cpu}
    if room.game == "mini":        # [A301] no ratings, no squad ranking, no brief (A298)
        with _mini_view(True):
            return _report_out(a, you, {}, [], owners)
    brief = (auction_report.board_brief(STATE["deck"], room.seed, a.teams[you].short,
                                        room.game == "mega") if you is not None else [])
    return _report_out(a, you, twelves, brief, owners)


@app.get("/api/rooms/{code}/auction/verdict", response_model=VerdictOut)
def room_auction_verdict(code: str, player_id: str) -> VerdictOut:
    """[A232] The season's verdict on one seat's buys, once the room's league is done."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room, replay = room_match_lib.room_match_state(conn, code, deck, model)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
    if not room_auction.is_auction(room):
        raise HTTPException(status_code=409, detail="this is not an auction room")
    if not replay.complete:
        raise HTTPException(status_code=409, detail="room not complete")
    r = room_auction.replay(room, deck)
    a = r.auction
    you = r.team_of.get(player_id)
    if you is None:
        raise HTTPException(status_code=404, detail="no such player in this room")
    by_short = {t.short: t.index for t in a.teams}
    team_of_side = {}
    for e in replay.results:
        if e.result is None:
            continue
        for side, pid in ((e.result.home, e.home_pid), (e.result.away, e.away_pid)):
            p = room.players.get(pid)
            if p is not None and p.franchise in by_short:
                team_of_side[id(side)] = by_short[p.franchise]
    finish = next((n for n, row in enumerate(replay.table or [], 1) if row.pid == player_id),
                  None)
    mini = room.game == "mini"
    with _mini_view(mini):
        return _verdict_out(a, [e.result for e in replay.results if e.result is not None],
                            team_of_side, you, finish,
                            [] if mini else auction_report.board_brief(
                                deck, room.seed, a.teams[you].short, room.game == "mega"))


@app.post("/api/rooms/{code}/auction/twelve", response_model=RoomStateOut)
def room_auction_twelve(code: str, body: RoomTwelveIn):
    return _auction_move(code, body.player_id, room_auction.twelve, body.order, body.impact)


def _room_form(entries, pid: str) -> list[str]:
    """A room seat's last FORM_LENGTH league results, oldest first -- matched by player
    id through each entry's own home/away pids rather than by `Side` identity, because a
    cached round-robin's entries (room_match._ROUND_ROBIN_CACHE) can hold Side objects
    from an earlier replay than the table's. In the order the room revealed them."""
    mine = [e for e in entries if e.stage == "league" and pid in (e.home_pid, e.away_pid)]
    out = []
    for e in mine[-FORM_LENGTH:]:
        r = e.result
        if r.winner is None:
            out.append("T")
        else:
            winner_pid = e.home_pid if r.winner is r.home else e.away_pid
            out.append(_form_letter(winner_pid == pid))
    return out


def _room_result_out(entry, player_id: str | None, kits: dict | None = None) -> RoomMatchResultOut:
    kits = kits or {}
    r = entry.result
    # `home_pid`/`away_pid` (not `a_pid`/`b_pid`) decide `you_home` -- the toss, not the
    # fixture list, is what actually assigns home/away, and `RoomResultEntry` keeps the
    # two pairs separate for exactly this reason (its own docstring has the why).
    you_home = None
    if player_id == entry.home_pid:
        you_home = True
    elif player_id == entry.away_pid:
        you_home = False
    return RoomMatchResultOut(
        stage=entry.stage,
        result=ResultOut(
            stage=r.stage, home=r.home.short, away=r.away.short,
            home_crest=_side_crest(r.home), away_crest=_side_crest(r.away),
            home_kit=_kit_out(kits.get(entry.home_pid)),
            away_kit=_kit_out(kits.get(entry.away_pid)),
            home_score=_score(r.home_runs, r.home_wickets),
            away_score=_score(r.away_runs, r.away_wickets),
            winner=None if r.winner is None else r.winner.short,
            margin=r.margin, yours=player_id in (entry.a_pid, entry.b_pid),
            you_home=you_home,
            home_innings=_innings_out(r.home_innings) if r.home_innings else None,
            away_innings=_innings_out(r.away_innings) if r.away_innings else None,
            # No single "the human" in a room -- see game.season.play_open's own
            # docstring for why a peer-to-peer match records neither of these at all.
            toss_won_by_you=None, toss_elected=None,
            super_overs=_super_overs_out(r),
        ),
    )


def _kit_by_short(kits: dict, side):
    if side.franchise:
        return None
    return next((k for k in kits.values() if k.monogram == side.short), None)


def _room_current_match_out(fs, display_names: dict, player_id: str | None,
                            seat_crests: dict | None = None,
                            kits: dict | None = None) -> RoomCurrentMatchOut:
    seat_crests = seat_crests or {}
    kits = kits or {}
    def name(pid: str) -> str:
        return display_names.get(pid, "")

    return RoomCurrentMatchOut(
        stage=fs.stage, a_name=name(fs.a_pid), b_name=name(fs.b_pid),
        a_crest=seat_crests.get(fs.a_pid), b_crest=seat_crests.get(fs.b_pid),
        a_kit=_kit_out(kits.get(fs.a_pid)), b_kit=_kit_out(kits.get(fs.b_pid)),
        a_pid=fs.a_pid, b_pid=fs.b_pid,
        pending_toss_winner_pid=fs.pending_toss_winner_pid,
        you_decide_toss=player_id is not None and player_id == fs.pending_toss_winner_pid,
        result=None if fs.result is None else ResultOut(
            stage=fs.stage, home=fs.result.home.short, away=fs.result.away.short,
            home_crest=_side_crest(fs.result.home), away_crest=_side_crest(fs.result.away),
            # Matched on the short, which for a drafted side IS its kit's monogram and is
            # unique in the room (rooms.seat_kits) -- a franchise side never matches one.
            home_kit=_kit_out(_kit_by_short(kits, fs.result.home)),
            away_kit=_kit_out(_kit_by_short(kits, fs.result.away)),
            home_score=_score(fs.result.home_runs, fs.result.home_wickets),
            away_score=_score(fs.result.away_runs, fs.result.away_wickets),
            winner=None if fs.result.winner is None else fs.result.winner.short,
            margin=fs.result.margin,
            yours=player_id in (fs.a_pid, fs.b_pid),
            home_innings=_innings_out(fs.result.home_innings) if fs.result.home_innings else None,
            away_innings=_innings_out(fs.result.away_innings) if fs.result.away_innings else None,
            toss_won_by_you=None, toss_elected=None,
            super_overs=_super_overs_out(fs.result),
        ),
    )


def _room_match_out(room: rooms.Room, replay, player_id: str | None, deck) -> RoomMatchOut:
    """Maps `web.room_match.RoomMatchReplay` (pids throughout, since that module has no
    concept of display names) to the wire format (names, plus per-caller `you_decide_*`
    flags telling the frontend whether IT is the seat that can act -- the toss winner's
    own seat for a fixture's toss, the host's for advancing the round).
    [A301] A mini room's match phase shows no ratings either."""
    with _mini_view(room.game == "mini"):
        return _public_ids(_room_match_shown(room, replay, player_id, deck), room, player_id)


def _room_match_shown(room: rooms.Room, replay, player_id: str | None, deck) -> RoomMatchOut:

    # A filler seat's display name is its historical squad's own name (`room_sides`'s
    # own override, `RoomPlayer.name` for a REAL seat) -- read from ONE `room_sides`
    # call rather than separately in every place that names a seat below (the champion
    # banner, each current fixture's a_name/b_name, the journey squad), so none of them
    # can drift back to the raw stored placeholder ("CPU 1") the way
    # `_room_current_match_out` used to.
    sides = rooms.room_sides(room, deck)
    # [A151] A drafted side is named by its kit, the same name `_sides_with_pid` gave it
    # on the scoreboard -- the champion banner must not call it something else.
    kits = rooms.seat_kits(room)
    display_names = {pid: (kits[pid].name if pid in kits else p.name)
                     for pid, p, _, _ in sides}

    def name(pid: str | None) -> str:
        return display_names.get(pid, "") if pid else ""

    seat_crests = {pid: crest_url(*room_match_lib._franchise_of_seat(p, order))
                   for pid, p, order, _ in sides}
    current_matches = [_room_current_match_out(fs, display_names, player_id, seat_crests, kits)
                        for fs in (replay.current_round or [])]

    table = None
    if replay.table is not None:
        table = [StandingOut(pos=i, name=row.standing.side.name, short=row.standing.side.short,
                             crest=_side_crest(row.standing.side),
                             kit=_kit_out(kits.get(row.pid)),
                             you=row.pid == player_id, played=row.standing.played,
                             won=row.standing.won, lost=row.standing.lost,
                             tied=row.standing.tied, points=row.standing.points,
                             nrr=round(row.standing.nrr, 3),
                             form=_room_form(replay.results, row.pid),
                             **_standing_extras(row.standing))
                 for i, row in enumerate(replay.table, 1)]

    league_revealed = league_total = None
    if replay.league_progress is not None:
        league_revealed, league_total = replay.league_progress

    you_are_out = player_id is not None and (
        player_id == replay.champion_pid or player_id in replay.eliminated_pids)
    leaders = (tournament_leaders([e.result for e in replay.results])
               if replay.results else None)
    journey = room_match_lib.room_journey(room, replay, player_id) if player_id else None
    squad = None
    rating = None
    if journey is not None:
        your_order, your_impact = next(
            ((order, impact) for pid, _, order, impact in sides if pid == player_id),
            ([], None))
        all_twelve = list(your_order) + ([your_impact] if your_impact is not None else [])
        squad = [_journey_entry(c, journey.acc) for c in all_twelve]
        rating = None if _ratings_hidden() else team_rating(all_twelve)

    return RoomMatchOut(
        format=room.format,
        results=[_room_result_out(e, player_id, kits) for e in replay.results],
        table=table, complete=replay.complete,
        awaiting_start=replay.awaiting_start,
        you_decide_start=replay.awaiting_start and player_id == room.host_id,
        you_watch=player_id is not None and player_id not in room.players,
        champion=name(replay.champion_pid) if replay.champion_pid else None,
        you_champion=(player_id is not None and replay.champion_pid == player_id)
                     if replay.complete else None,
        round_label=replay.round_label,
        current_matches=current_matches,
        advance_ready=replay.advance_ready,
        you_decide_advance=replay.advance_ready and player_id == room.host_id,
        league_revealed=league_revealed, league_total=league_total,
        you_decide_league_reveal=(replay.league_progress is not None
                                   and player_id == room.host_id),
        league_next_result=(_room_result_out(replay.league_next, player_id, kits)
                             if replay.league_next is not None else None),
        you_are_out=you_are_out,
        runs=journey.runs if journey else None,
        wickets=journey.wickets if journey else None,
        played=journey.played if journey else None,
        won=journey.won if journey else None,
        lost=journey.lost if journey else None,
        tied=journey.tied if journey else None,
        top_scorer=journey.top_scorer[0] if journey else None,
        top_scorer_runs=journey.top_scorer[1] if journey else None,
        top_wicket_taker=journey.top_wicket_taker[0] if journey else None,
        top_wicket_taker_wickets=journey.top_wicket_taker[1] if journey else None,
        orange_cap=leaders.top_scorer[0] if leaders else None,
        orange_cap_runs=leaders.top_scorer[1] if leaders else None,
        purple_cap=leaders.top_wicket_taker[0] if leaders else None,
        purple_cap_wickets=leaders.top_wicket_taker[1] if leaders else None,
        orange_cap_side=_cap_side(leaders.top_scorer_side, kits=kits) if leaders else None,
        purple_cap_side=_cap_side(leaders.top_wicket_taker_side, kits=kits) if leaders else None,
        overall_rating=rating.overall if rating else None,
        squad=squad,
    )


@app.get("/api/rooms/{code}/match", response_model=RoomMatchOut)
def room_match(code: str, player_id: str | None = None) -> RoomMatchOut:
    """Once every seat's twelve is drafted: a real toss (called live by whichever seat
    wins it), for a single match ('final'), a three-match knockout ('cup'), or a full
    league-plus-playoffs ('league') -- `game.season.play_open` via
    `web.room_match.replay_room_matches`, replayed from scratch on every poll exactly
    like the draft phase (A62). Independent fixtures within the same round (a cup's two
    semis, a league's Qualifier 1 + Eliminator) are all returned in `current_matches`
    at once, since they resolve in parallel rather than one at a time."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room, replay = room_match_lib.room_match_state(conn, code, deck, model)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
    return _room_match_out(room, replay, player_id, deck)


@app.get("/api/rooms/{code}/analysis", response_model=AnalysisOut)
def room_analysis(code: str, player_id: str | None = None) -> AnalysisOut:
    """League rooms only. A `final` is one match and a `cup` is three -- a Manhattan over
    three innings is a scorecard drawn sideways, not an analysis, and the phase splits
    would be read as a claim about form rather than the coin-toss they'd actually be.

    The tracked side is resolved from the entries' OWN `home_pid`/`away_pid` rather than
    from a fresh `_sides_with_pid` call, because that call rebuilds brand-new `Side`
    objects every time and `Side` has no `eq=False` -- the identity trap A80 hit and
    `game.analysis` compares by. One replay holds one consistent set of `Side`s, so
    reading the track out of the results themselves is the only safe source."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room, replay = room_match_lib.room_match_state(conn, code, deck, model)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
    if room.format != "league":
        raise HTTPException(status_code=409, detail="analysis is for league rooms only")
    if not replay.complete:
        raise HTTPException(status_code=409, detail="room not complete")
    track = None
    for e in replay.results:
        if e.result is None:
            continue
        if e.home_pid == player_id:
            track = e.result.home
        elif e.away_pid == player_id:
            track = e.result.away
        if track is not None:
            break
    results = [e.result for e in replay.results]
    return _analysis_out(analysis.season_analysis(results, track=track), results)


@app.post("/api/rooms/{code}/save", response_model=SaveResultOut)
def room_save(code: str, body: SaveResultIn, request: Request) -> SaveResultOut:
    """Mirrors `season_save` for a single seat's own result -- not the room as a whole,
    since every seat's tournament ends at a different point (A82) and each saves
    separately. Keyed by `f"{code}:{room.seed}:{player_id}"`, not `code` alone: A84's
    `play_again` mints a fresh `seed` on the same code, so a room replayed in place is a
    genuinely distinct game and must be saveable again. `room_journey` returns `None`
    for a seat still alive and not yet champion -- there is nothing final to save yet,
    so that's a 409 rather than a wrong/empty save."""
    account_id = _current_account_id(request)
    if account_id is None:
        raise HTTPException(status_code=401, detail="sign in to save your result")
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room, replay = room_match_lib.room_match_state(conn, code, deck, model)
        except rooms.RoomError as exc:
            status = 404 if "no room" in str(exc) else 409
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        journey = room_match_lib.room_journey(room, replay, body.player_id)
        if journey is None:
            raise HTTPException(status_code=409, detail="your result isn't final yet")
        sides = rooms.room_sides(room, deck)
        your_order, your_impact = next(
            ((order, impact) for pid, _, order, impact in sides if pid == body.player_id),
            ([], None))
        all_twelve = list(your_order) + ([your_impact] if your_impact is not None else [])
        squad = [_journey_entry(c, journey.acc) for c in all_twelve]
        run = room_match_lib.run_number(room)       # [A311] each Run it back is its own game
        natural_key = f"{code}:{room.seed}:{body.player_id}" + (f":run{run}" if run else "")
        saved = accounts.save_game_result(
            conn, account_id, "room", natural_key, journey.champion, squad,
            matches_played=journey.played, matches_won=journey.won,
            finish=room_match_lib.room_finish(replay, body.player_id))   # [A344]
    return SaveResultOut(saved=saved, already_saved=not saved)


@app.post("/api/rooms/{code}/match/toss", response_model=RoomMatchOut)
def room_match_toss(code: str, body: RoomTossIn) -> RoomMatchOut:
    """Only the seat that actually won THIS fixture's toss may call it -- `submit_toss`
    itself enforces that; a wrong-seat, wrong-fixture, or wrong-moment call is a 409,
    not a silent no-op."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room = room_match_lib.submit_toss(
                conn, code, body.player_id, body.stage, body.elects, deck, model)
            replay = room_match_lib.replay_room_matches(room, deck, model)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _room_match_out(room, replay, body.player_id, deck)


@app.post("/api/rooms/{code}/match/advance", response_model=RoomMatchOut)
def room_match_advance(code: str, body: HostActionIn) -> RoomMatchOut:
    """Only the host paces the room from one ROUND of matches to the next -- gated on
    every fixture in the current round having resolved, not just one."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room = room_match_lib.advance_match(conn, code, body.player_id, deck, model)
            replay = room_match_lib.replay_room_matches(room, deck, model)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _room_match_out(room, replay, body.player_id, deck)


@app.post("/api/rooms/{code}/match/start", response_model=RoomMatchOut)
def room_match_start(code: str, body: HostActionIn) -> RoomMatchOut:
    """Only the host unlocks the room's first match, once every seat has reviewed their
    own finished twelve on the squad-review screen -- mirrors `room_match_advance`
    exactly."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room = room_match_lib.start_matches(conn, code, body.player_id, deck, model)
            replay = room_match_lib.replay_room_matches(room, deck, model)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _room_match_out(room, replay, body.player_id, deck)


class RoomLeagueRevealIn(BaseModel):
    player_id: str
    through: int = Field(ge=1, description="reveal the group stage through this many fixtures")


class RoomSkipIn(BaseModel):
    player_id: str
    target: str = Field(
        description="'group_stage' stops once a league room's round-robin is fully "
                    "revealed, leaving the playoffs to be watched normally; "
                    "'tournament' runs the whole room to its result.")


@app.post("/api/rooms/{code}/match/skip", response_model=RoomMatchOut)
def room_skip(code: str, body: RoomSkipIn) -> RoomMatchOut:
    """Resolve every remaining step up to a target in ONE request, with the same declared
    defaults every automatic move source here already uses.

    Host-only, like the other two pacing routes, because it advances SHARED state -- it
    means "move this room on for everybody", not "stop showing me animations". A viewer
    who has simply seen enough has per-match skips that touch only their own screen.

    Distinct from `/match/league-advance` with `through = total`, which this supersedes for
    the group stage: that could only ever move the reveal CURSOR, so it stalled the moment
    the room needed anything else (a pending toss, a round advance). This resolves whatever
    the room is actually waiting on, whatever kind of step that is."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room = room_match_lib.skip_ahead(
                conn, code, body.player_id, body.target, deck, model)
            replay = room_match_lib.replay_room_matches(room, deck, model)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _room_match_out(room, replay, body.player_id, deck)


@app.post("/api/rooms/{code}/match/league-advance", response_model=RoomMatchOut)
def room_league_advance(code: str, body: RoomLeagueRevealIn) -> RoomMatchOut:
    """Only the host paces a league room's own round-robin, one fixture ('Continue',
    through = revealed + 1) or the whole rest of it ('Skip ahead', through = the group
    stage's own total) at a time -- the round-robin's OUTCOME is already fully decided
    (cached) the instant it's first simulated; this only controls how much of it has
    been shown."""
    deck, model = STATE["deck"], STATE["model"]
    with _db() as conn:
        try:
            room = room_match_lib.advance_league_reveal(
                conn, code, body.player_id, body.through, deck, model)
            replay = room_match_lib.replay_room_matches(room, deck, model)
        except rooms.RoomError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _room_match_out(room, replay, body.player_id, deck)
