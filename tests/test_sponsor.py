"""The sponsor slot on the daily puzzles [A337].

Three layers, as tests/test_premium.py: the rules that need no database always run; the
page's own drawing runs under node (skipped without it); the SQL runs against a REAL Postgres
when IPLEGENDS_SCRATCH_DB points at a throwaway, fully migrated database (each test rolls
back), because a fake connection would never read the queries.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from web import admin, auth
from web import sponsor as S
from web import sponsor_routes as R

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
MIGRATION = (ROOT / "migrations" / "064_sponsors.sql").read_text()
UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


def fields(**over) -> dict:
    f = {"name": "Acme Bats", "url": "https://acme.example/bats?ref=7", "tagline": "Willow, hand pressed",
         "cta": "Shop bats", "colour": "#1A7F4B",
         "starts_at": "2026-12-05T00:00:00+00:00", "ends_at": "2026-12-12T00:00:00+00:00"}
    f.update(over)
    return f


# --- the schema and the code agree [CLAUDE.md: reconcile before applying] ---------------

def test_the_pages_the_code_counts_are_the_pages_the_table_allows():
    found = re.search(r"constraint sponsor_counts_page_ck check \(page in \(([^)]*)\)\)", MIGRATION)
    assert set(re.findall(r"'([^']+)'", found.group(1))) == set(S.PAGES)


def test_the_limits_in_code_match_the_table():
    assert f"between 1 and {S.NAME_MAX}" in MIGRATION
    assert f"char_length(tagline) <= {S.TAGLINE_MAX}" in MIGRATION
    assert f"char_length(cta) <= {S.CTA_MAX}" in MIGRATION
    assert f"char_length(url) <= {S.URL_MAX}" in MIGRATION
    assert f"octet_length(logo) <= {S.LOGO_MAX_BYTES}" in MIGRATION


# --- where the slot is -------------------------------------------------------------------

PUZZLE_PAGES = {"bingo.html": "bingo", "guess.html": "guess", "commonground.html": "common",
                "xi.html": "xi", "trio.html": "trio"}


@pytest.mark.parametrize("page,name", list(PUZZLE_PAGES.items()))
def test_every_daily_puzzle_carries_the_line_and_the_result_card(page, name):
    html = (STATIC / page).read_text()
    assert f'data-sponsor="line" data-page="{name}"' in html
    assert f'data-sponsor="card" data-page="{name}"' in html
    card = html.index('data-sponsor="card"')
    assert html.index('id="pzRank"') > card > html.index('class="bg-done'), "card on the result screen"
    assert re.search(r'<script src="/static/sponsor\.js\?v=\w+"></script>', html)


def test_the_puzzles_hub_carries_the_line_and_every_marked_page_is_one_the_server_counts():
    hub = (STATIC / "puzzles.html").read_text()
    assert 'data-sponsor="line" data-page="puzzles"' in hub
    for p in STATIC.glob("*.html"):
        for page in re.findall(r'data-page="([^"]+)"', p.read_text()):
            if 'data-sponsor' in p.read_text():
                assert page in S.PAGES, (p.name, page)


def test_the_sponsor_page_is_served_listed_and_go_is_kept_from_crawlers():
    from web.app import app
    # [A190] included routers are not in app.routes in this FastAPI; read the schema and the router
    assert {"/api/sponsor", "/api/sponsor/seen", "/api/sponsor/enquiry"} <= set(app.openapi()["paths"])
    assert "/go/sponsor/{booking_id}" in {r.path for r in R.router.routes}
    assert "/sponsor" in {r.path for r in app.routes if hasattr(r, "path")}
    vercel = (ROOT / "vercel.json").read_text()
    assert '"src": "/sponsor", "dest": "/web/static/sponsor.html"' in vercel
    assert "https://fineleg.app/sponsor<" in (STATIC / "sitemap.xml").read_text()
    assert "Disallow: /go/" in (STATIC / "robots.txt").read_text()


def test_the_rules_on_who_may_advertise_are_stated_where_people_read_them():
    for page in ("sponsor.html", "terms.html"):
        text = (STATIC / page).read_text().lower()
        for word in ("betting", "real-money", "tobacco", "alcohol", "official partner"):
            assert word in text, (page, word)


# --- what a booking may say --------------------------------------------------------------

def test_a_good_booking_is_cleaned_and_its_colour_lowered():
    f = S.clean(fields(name="  Acme   Bats "), NOW)
    assert f["name"] == "Acme Bats" and f["colour"] == "#1a7f4b"
    assert f["starts_at"].tzinfo is not None


@pytest.mark.parametrize("over,why", [
    ({"url": "http://acme.example"}, "https"),
    ({"url": "javascript:alert(1)"}, "https"),
    ({"url": 'https://a.example/"><script>'}, "https"),
    ({"name": "<b>Acme</b>"}, "< or >"),
    ({"name": ""}, "needed"),
    ({"tagline": "x" * (S.TAGLINE_MAX + 1)}, "at most"),
    ({"colour": "green"}, "colour"),
    ({"ends_at": "2026-12-05T00:00:00+00:00"}, "end after"),
    ({"starts_at": "2026-11-01T00:00:00+00:00", "ends_at": "2026-11-02T00:00:00+00:00"}, "already ended"),
    ({"starts_at": "2026-12-05T00:00:00"}, "time zone"),
])
def test_a_bad_booking_is_refused_with_a_reason(over, why):
    with pytest.raises(S.SponsorError, match=why):
        S.clean(fields(**over), NOW)


def test_a_logo_is_known_by_its_bytes():
    assert S.sniff_logo(PNG) == "image/png"
    assert S.sniff_logo(b"\xff\xd8\xff\xe0" + b"\0" * 20) == "image/jpeg"
    assert S.sniff_logo(b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 20) == "image/webp"
    for bad in (b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>", b"GIF89a" + b"\0" * 20):
        with pytest.raises(S.SponsorError, match="PNG, WebP or JPEG"):
            S.sniff_logo(bad)
    with pytest.raises(S.SponsorError, match="over"):
        S.sniff_logo(PNG + b"\0" * S.LOGO_MAX_BYTES)
    with pytest.raises(S.SponsorError, match="could not be read"):
        S.decode_logo("not base64!!")


def test_the_redirect_adds_our_tags_and_keeps_theirs():
    url = S.redirect_url("https://acme.example/bats?ref=7&utm_source=theirs", "bingo")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    assert url.startswith("https://acme.example/bats?")
    assert q["ref"] == "7" and q["utm_source"] == "theirs"          # theirs kept
    assert q["utm_medium"] == "sponsorship" and q["utm_content"] == "bingo"
    q2 = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(S.redirect_url("https://a.example", "elsewhere")).query))
    assert "utm_content" not in q2 and q2["utm_source"] == "fineleg"


def test_a_page_is_never_told_the_sponsors_link():
    b = S.Booking(3, "Acme", "https://acme.example/secret", "", "", "#1a7f4b", "image/png", "abc123",
                  NOW, NOW + datetime.timedelta(days=1), False)
    out = S.public(b)
    assert "acme.example" not in json.dumps(out)
    assert out["logo"] == "/api/sponsor/logo/3?v=abc123" and out["cta"] == "Visit Acme"


@pytest.mark.parametrize("colour,on", [("#1a7f4b", "#ffffff"), ("#f4d35e", "#0b0f1c"), ("#c8102e", "#ffffff")])
def test_the_button_text_is_whichever_of_white_or_dark_reads_better(colour, on):
    from tests.test_crests import _independent_contrast as contrast_ratio  # independent WCAG code
    b = S.Booking(1, "A", "https://a.example", "", "", colour, None, None, NOW, NOW, False)
    out = S.public(b)
    assert out["on"] == on
    assert contrast_ratio(out["on"], colour) >= 4.5


# --- the page's own drawing, under node ----------------------------------------------------

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
const store = {}, posts = [];
global.localStorage = { get length(){ return Object.keys(store).length; },
  key: i => Object.keys(store)[i], getItem: k => store[k] ?? null,
  setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
global.fetch = (url, opts) => { posts.push([url, JSON.parse(opts.body)]); return Promise.resolve({}); };
__ESC__
__SRC__
const s = {id: 7, name: '<img src=x onerror=1>Acme', tagline: '"quoted" & <b>', cta: 'Shop',
  colour: '#1a7f4b', deep: '#0d1f2a', ink: '#6fe0a3', logo: '/api/sponsor/logo/7?v=ab', ends_at: ''};
store['iplegends_sponsor_seen_7_bingo_2000-01-01'] = '1';
const out = {line: spLineHtml(s, 'bingo'), card: spCardHtml(s, 'xi'), house: spLineHtml(null, 'bingo'),
  houseCard: spCardHtml(null, 'xi')};
spSeen(s, ['bingo', 'guess']); spSeen(s, ['bingo', 'guess']);
out.posts = posts; out.keys = Object.keys(store);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def drawn():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    common = (STATIC / "common.js").read_text()
    esc_fn = re.search(r"function esc\(s\)\{[\s\S]*?\n\}\n", common).group(0)
    src = (STATIC / "sponsor.js").read_text()
    script = HARNESS.replace("__ESC__", esc_fn).replace("__SRC__", src)
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_the_line_names_the_sponsor_escaped_and_links_through_our_redirect(drawn):
    line = drawn["line"]
    assert "<img src=x" not in line and "&lt;img src=x onerror=1&gt;Acme" in line
    assert 'href="/go/sponsor/7?from=bingo"' in line
    assert 'rel="sponsored noopener"' in line and ">Sponsor<" in line


@needs_node
def test_the_card_escapes_its_line_and_links_from_its_own_page(drawn):
    card = drawn["card"]
    assert "<b>" not in card.split("sp-card-line")[1].split("</div>")[0]
    assert "&quot;quoted&quot; &amp; &lt;b&gt;" in card
    assert 'href="/go/sponsor/7?from=xi"' in card and ">Sponsor<" in card


@needs_node
def test_an_unsold_slot_offers_the_space(drawn):
    assert 'href="/sponsor"' in drawn["house"] and "go/sponsor" not in drawn["house"]
    assert 'href="/sponsor"' in drawn["houseCard"]


@needs_node
def test_a_view_is_reported_once_a_day_per_page_and_old_days_are_cleared(drawn):
    assert [p[1] for p in drawn["posts"]] == [{"booking": 7, "page": "bingo"}, {"booking": 7, "page": "guess"}]
    assert all(p[0] == "/api/sponsor/seen" for p in drawn["posts"])
    assert not any(k.endswith("2000-01-01") for k in drawn["keys"])
    assert len(drawn["keys"]) == 2


# --- the SQL, against a real Postgres -----------------------------------------------------

SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")


@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH)
    conn.execute("delete from sponsor_bookings")
    conn.execute("delete from sponsor_enquiries")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _admin_account(pg, name="sp_boss") -> int:
    (a,), = pg.execute("insert into accounts (username, email, password_hash) values (%s, %s, 'x') "
                       "returning account_id", (name, f"{name}@example.com")).fetchall()
    return a


@needs_pg
def test_a_booking_runs_between_its_times_and_only_one_at_a_time(pg):
    boss = _admin_account(pg)
    b = S.create(pg, boss, fields(), NOW, base64.b64encode(PNG).decode())
    assert S.active(pg, NOW).booking_id == b.booking_id and b.logo_type == "image/png"
    assert S.active(pg, datetime.datetime(2026, 12, 12, tzinfo=UTC)) is None      # half-open end
    with pytest.raises(S.SponsorError, match="overlaps the booking for Acme Bats"):
        S.create(pg, boss, fields(name="Rival", starts_at="2026-12-11T23:00:00+00:00",
                                  ends_at="2026-12-20T00:00:00+00:00"), NOW)
    nxt = S.create(pg, boss, fields(name="Next", starts_at="2026-12-12T00:00:00+00:00",
                                    ends_at="2026-12-19T00:00:00+00:00"), NOW)   # touching is fine
    S.update(pg, boss, b.booking_id, fields(tagline="changed"), NOW)              # overlaps only itself
    with pytest.raises(S.SponsorError, match="overlaps the booking for Next"):
        S.update(pg, boss, b.booking_id, fields(ends_at="2026-12-13T00:00:00+00:00"), NOW)
    S.cancel(pg, boss, b.booking_id)
    assert S.active(pg, NOW) is None
    S.create(pg, boss, fields(name="Replacement"), NOW)                           # a cancelled one blocks nothing
    assert S.active(pg, NOW).name == "Replacement" and nxt.booking_id


@needs_pg
def test_the_table_refuses_what_the_code_refuses(pg):
    import psycopg
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.execute("insert into sponsor_bookings (name, url, starts_at, ends_at) values "
                   "('<b>x</b>', 'https://a.example', now(), now() + interval '1 day')")


@needs_pg
def test_views_count_only_the_running_booking_on_a_real_page(pg):
    boss = _admin_account(pg)
    b = S.create(pg, boss, fields(), NOW)
    assert S.count_view(pg, b.booking_id, "bingo", NOW)
    assert S.count_view(pg, b.booking_id, "bingo", NOW)
    assert not S.count_view(pg, b.booking_id, "home", NOW)
    assert not S.count_view(pg, b.booking_id + 999, "bingo", NOW)
    assert not S.count_view(pg, b.booking_id, "bingo", datetime.datetime(2026, 12, 13, tzinfo=UTC))
    rows = pg.execute("select day, page, views, clicks from sponsor_counts").fetchall()
    assert rows == [(datetime.date(2026, 12, 5), "bingo", 2, 0)]


@needs_pg
def test_a_click_goes_to_the_stored_link_and_counts_only_while_running(pg):
    boss = _admin_account(pg)
    b = S.create(pg, boss, fields(), NOW)
    url = S.click(pg, b.booking_id, "guess", NOW)
    assert url.startswith("https://acme.example/bats?ref=7&utm_source=fineleg")
    assert S.click(pg, b.booking_id + 999, "guess", NOW) is None
    S.click(pg, b.booking_id, "nowhere", NOW)                                     # not a page: not counted
    S.cancel(pg, boss, b.booking_id)
    assert S.click(pg, b.booking_id, "guess", NOW).startswith("https://acme.example")
    (n,), = pg.execute("select coalesce(sum(clicks), 0) from sponsor_counts").fetchall()
    assert n == 1


@needs_pg
def test_the_report_adds_up_by_day_and_page(pg):
    boss = _admin_account(pg)
    b = S.create(pg, boss, fields(), NOW)
    later = NOW + datetime.timedelta(days=1)
    for when, page in ((NOW, "bingo"), (NOW, "xi"), (later, "bingo")):
        S.count_view(pg, b.booking_id, page, when)
    S.click(pg, b.booking_id, "xi", NOW)
    r = S.report(pg, b.booking_id)
    assert (r["views"], r["clicks"]) == (3, 1)
    days = {d["day"]: d for d in r["days"]}
    assert days["2026-12-05"]["pages"] == {"bingo": {"views": 1, "clicks": 0}, "xi": {"views": 1, "clicks": 1}}
    assert days["2026-12-06"]["views"] == 1 and "finishers" in days["2026-12-06"]
    totals = {x["booking_id"]: (x["views"], x["clicks"]) for x in S.bookings(pg)}
    assert totals[b.booking_id] == (3, 1)


@needs_pg
def test_enquiries_are_kept_checked_and_capped(pg, monkeypatch):
    good = {"name": "Asha", "brand": "Acme", "email": "asha@acme.example", "message": "Hi"}
    assert S.enquire(pg, good)
    with pytest.raises(S.SponsorError, match="email"):
        S.enquire(pg, good | {"email": "not-an-email"})
    monkeypatch.setattr(S, "ENQUIRY_HOURLY_CAP", 2)
    assert S.enquire(pg, good)
    assert not S.enquire(pg, good)                                              # dropped, not refused
    rows = S.enquiries(pg)
    assert len(rows) == 2 and rows[0]["brand"] == "Acme"
    S.mark_handled(pg, rows[0]["enquiry_id"])
    assert sum(r["handled"] for r in S.enquiries(pg)) == 1


# --- over HTTP ---------------------------------------------------------------------------

@pytest.fixture
def client(pg, monkeypatch):
    from web.app import app

    @contextlib.contextmanager
    def same_conn():
        yield pg
    monkeypatch.setattr(R.db, "connection", same_conn)
    monkeypatch.setattr(R, "_now", lambda: NOW)
    with TestClient(app) as c:
        yield c


@needs_pg
def test_the_page_reads_the_running_sponsor_cached_and_without_its_link(pg, client):
    assert client.get("/api/sponsor").json() == {"sponsor": None}
    b = S.create(pg, _admin_account(pg), fields(), NOW, base64.b64encode(PNG).decode())
    r = client.get("/api/sponsor")
    assert r.json()["sponsor"]["name"] == "Acme Bats" and "acme.example" not in r.text
    assert "s-maxage=60" in r.headers["cache-control"]
    logo = client.get(r.json()["sponsor"]["logo"])
    assert logo.content == PNG and logo.headers["content-type"] == "image/png"
    assert "immutable" in logo.headers["cache-control"]
    assert client.get(f"/api/sponsor/logo/{b.booking_id + 999}").status_code == 404


@needs_pg
def test_go_never_sends_anybody_where_the_request_says(pg, client):
    b = S.create(pg, _admin_account(pg), fields(), NOW)
    r = client.get(f"/go/sponsor/{b.booking_id}?from=bingo&url=https://evil.example&next=https://evil.example",
                   follow_redirects=False)
    assert r.status_code == 302 and r.headers["cache-control"] == "no-store"
    assert r.headers["location"].startswith("https://acme.example/bats?") and "evil" not in r.headers["location"]
    assert client.get("/go/sponsor/999999", follow_redirects=False).status_code == 404


@needs_pg
def test_seen_always_answers_204_and_a_bot_filled_form_keeps_nothing(pg, client):
    b = S.create(pg, _admin_account(pg), fields(), NOW)
    assert client.post("/api/sponsor/seen", json={"booking": b.booking_id, "page": "trio"}).status_code == 204
    assert client.post("/api/sponsor/seen", json={"booking": b.booking_id, "page": "nope"}).status_code == 204
    (n,), = pg.execute("select sum(views) from sponsor_counts").fetchall()
    assert n == 1
    form = {"name": "Bot", "brand": "Spam", "email": "b@spam.example"}
    assert client.post("/api/sponsor/enquiry", json=form | {"fax": "http://x"}).status_code == 204
    assert S.enquiries(pg) == []
    assert client.post("/api/sponsor/enquiry", json=form).status_code == 204
    assert len(S.enquiries(pg)) == 1
    assert client.post("/api/sponsor/enquiry", json=form | {"email": "nope"}).status_code == 400


@needs_pg
def test_the_admin_routes_are_404_to_everybody_else_and_work_for_an_admin(pg, client, monkeypatch):
    boss, other = _admin_account(pg), _admin_account(pg, "sp_other")
    monkeypatch.setenv(admin.ADMIN_ACCOUNT_IDS, str(boss))
    body = fields() | {"logo": base64.b64encode(PNG).decode()}
    assert client.get("/api/admin/sponsors").status_code == 404                   # signed out
    client.cookies.set(auth.COOKIE_NAME, auth.make_session_cookie(other))
    assert client.post("/api/admin/sponsors", json=body).status_code == 404
    client.cookies.set(auth.COOKIE_NAME, auth.make_session_cookie(boss))
    made = client.post("/api/admin/sponsors", json=body)
    assert made.status_code == 200, made.text
    bid = made.json()["booking_id"]
    assert client.post("/api/admin/sponsors", json=body).status_code == 400       # overlap
    listed = client.get("/api/admin/sponsors").json()
    assert listed["running"] == bid and listed["bookings"][0]["url"].startswith("https://acme")
    assert client.get(f"/api/admin/sponsors/{bid}/report").status_code == 200
    assert client.post(f"/api/admin/sponsors/{bid}/cancel").status_code == 200
    assert client.get("/api/admin/sponsors").json()["running"] is None


SW_HARNESS = r"""
const handlers = {};
global.self = { location: { origin: 'https://fineleg.app' },
  addEventListener: (k, f) => { handlers[k] = f; }, skipWaiting(){}, clients: { claim(){} } };
global.caches = { open: () => Promise.resolve({ addAll(){ return Promise.resolve(); }, put(){} }),
  keys: () => Promise.resolve([]), match: () => Promise.resolve(undefined) };
global.fetch = () => Promise.resolve({ ok: true, clone(){ return this; } });
__SRC__
const out = {};
for (const path of ['/go/sponsor/3?from=bingo', '/api/sponsor', '/guess']) {
  let answered = false;
  handlers.fetch({ request: { method: 'GET', url: 'https://fineleg.app' + path },
                   respondWith(){ answered = true; } });
  out[path] = answered;
}
console.log(JSON.stringify(out));
"""


@needs_node
def test_the_service_worker_leaves_a_sponsor_click_to_the_browser():
    """A worker that answered /go/ itself would follow the redirect to the sponsor's site
    and show the offline card whenever that site is slow."""
    src = (STATIC / "sw.js").read_text()
    out = subprocess.run(["node", "-e", SW_HARNESS.replace("__SRC__", src)],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got == {"/go/sponsor/3?from=bingo": False, "/api/sponsor": False, "/guess": True}
