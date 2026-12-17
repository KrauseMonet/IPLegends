"""[A380] The announcements: every post parses and is written, the pages say who wrote them,
every link in a post goes somewhere this site serves, the footer and about page carry the
founder's and the site's links from `game.site`, and the strip shows only where and when it
should (its functions run under node, from the code that ships)."""

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from game.site import FOUNDER_LINKS, FOUNDER_NAME, SITE_SOCIALS
from tools import build_announcements as B

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
FOOTER = (ROOT / "web" / "partials" / "footer.html").read_text()
COMMON = (STATIC / "common.js").read_text()


@pytest.fixture(scope="module")
def posts():
    return B.load()


def test_every_post_parses_with_a_real_kind_and_a_unique_slug(posts):
    assert len(posts) >= 90
    assert len({p.slug for p in posts}) == len(posts)
    assert all(p.kind in B.KINDS for p in posts)
    days = [p.day for p in posts]
    assert days == sorted(days, reverse=True), "newest first"
    assert days[-1].isoformat() == "2026-07-29"
    # the same day's posts follow `order`: Predict the Auction, which closes on 16 December,
    # leads the 14 December posts ahead of the announcements post written the same day. Read
    # within the day, since every later post moves the absolute positions [A391].
    dec14 = [p.slug for p in posts if p.day.isoformat() == "2026-12-14"]
    assert dec14[:2] == ["predict-the-auction", "where-to-find-us"]


def test_the_committed_pages_are_what_the_sources_build():
    assert B.main(check=True) == 0


def test_a_post_with_a_bad_header_is_refused(tmp_path):
    bad = tmp_path / "2026-12-01-x.md"
    bad.write_text("title: X\nkind: rumour\nsummary: y\n---\nbody")
    with pytest.raises(B.PostError):
        B.parse(bad)
    (tmp_path / "1-x.md").write_text("title: X\nkind: new\nsummary: y\n---\nbody")
    with pytest.raises(B.PostError):
        B.parse(tmp_path / "1-x.md")


def test_markup_is_escaped_and_only_safe_links_render():
    assert "<script>" not in B.inline("<script>alert(1)</script>")
    assert B.inline("**b**") == "<strong>b</strong>"
    assert 'href="/draft"' in B.inline("[d](/draft)")
    assert 'rel="noopener"' in B.inline("[x](https://x.com/a)")
    for href in ("javascript:alert(1)", "//evil.example", "http://plain.example"):
        with pytest.raises(B.PostError):
            B.inline(f"[x]({href})")
    assert B.render("- a\n- b") == "<ul><li>a</li><li>b</li></ul>"
    assert B.render("## H\n\npara\nline") == "<h2>H</h2>\n<p>para line</p>"


def _served(path: str) -> bool:
    path = re.split(r"[?#]", path)[0].rstrip("/") or "/"
    if path == "/":
        return True
    rel = path.lstrip("/")
    if (STATIC / f"{rel}.html").is_file():
        return True
    return any(re.fullmatch(r["src"], path) for r in _page_routes())


def _page_routes() -> list[dict]:
    """Vercel's routes that serve something: not the header and host rules (no dest), and
    not the catch-all to the app, which would make every path look served."""
    routes = json.loads((ROOT / "vercel.json").read_text())["routes"]
    return [r for r in routes if r.get("dest") and r["dest"] != "api/index.py" and r["src"] != "/(.*)"]


def test_every_link_in_a_post_goes_to_a_page_this_site_serves(posts):
    missing = []
    for p in posts:
        hrefs = [h for _, h in B.LINK.findall(p.body)] + ([p.try_href] if p.try_href else [])
        missing += [f"{p.slug}: {h}" for h in hrefs if h.startswith("/") and not _served(h)]
    assert not missing


def test_a_post_page_names_its_author_and_its_date(posts):
    p = posts[0]
    page = B.post_page(p, None, posts[1])       # built afresh, not read from the committed file
    assert f">{FOUNDER_NAME}</a>" in page and B.day_words(p.day) in page
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page).group(1))
    assert ld["author"]["name"] == FOUNDER_NAME
    assert set(ld["author"]["sameAs"]) == set(FOUNDER_LINKS.values())
    assert ld["datePublished"] == p.day.isoformat()


def test_latest_json_is_the_newest_posts(posts):
    data = json.loads(B.LATEST.read_text())
    assert [d["slug"] for d in data["posts"]] == [p.slug for p in posts[:B.LATEST_COUNT]]


def test_footer_and_about_carry_every_link_from_site():
    about = (STATIC / "about.html").read_text()
    for url in list(FOUNDER_LINKS.values()) + list(SITE_SOCIALS.values()):
        assert url in FOOTER, url
        assert url in about, url
    assert f">{FOUNDER_NAME}</a>" in FOOTER
    assert 'href="/announcements"' in FOOTER
    assert 'id="founder"' in about
    # no feed or placeholder link slipped in
    assert "linkedin.com/feed" not in FOOTER


def test_the_routes_serve_the_pages(posts):
    from web.app import app
    c = TestClient(app)
    assert c.get("/announcements").status_code == 200
    assert c.get(f"/announcements/{posts[0].slug}").status_code == 200
    r = c.get("/announcements/latest.json")
    assert r.status_code == 200 and r.json()["posts"][0]["slug"] == posts[0].slug
    assert c.get("/announcements/no-such-post").status_code == 404


# --------------------------------------------------------------------------- the strip

pytestmark_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def strip_block() -> str:
    return COMMON[COMMON.index("/* --- announcements strip [A380]"):COMMON.index("/* --- end announcements strip")]


def run_node(body: str):
    src = ("const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')"
           ".replace(/\"/g,'&quot;');\nglobal.document = {addEventListener(){}};\n"
           + strip_block() + "\n" + body)
    out = subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytestmark_node
def test_the_strip_shows_only_on_reading_pages():
    paths = ["/", "/almanack", "/almanack/players/virat-kohli", "/seasons/2016", "/teams",
             "/articles/death-overs", "/guides/draft", "/puzzles", "/records", "/about", "/faq",
             "/ipl-auction-2027",
             "/draft", "/season", "/auction", "/rooms", "/room/ABCD", "/career", "/daily", "/bingo",
             "/guess", "/announcements", "/announcements/x", "/premium", "/profile", "/almanackx",
             "/seasonsx", "/ipl-auction-2027/predict"]
    got = run_node(f"console.log(JSON.stringify({json.dumps(paths)}.map(newsStripWanted)))")
    assert dict(zip(paths, got)) == {p: i < 12 for i, p in enumerate(paths)}


@pytestmark_node
def test_the_strip_picks_the_newest_post_unless_closed_old_or_being_read():
    day = 86400000
    now = "Date.parse('2026-12-14T12:00:00Z')"
    data = {"posts": [{"slug": "b", "path": "/announcements/b", "title": "B", "date": "2026-12-14", "kind": "new"},
                      {"slug": "a", "path": "/announcements/a", "title": "A", "date": "2026-12-01", "kind": "fixed"}]}
    old = {"posts": [dict(data["posts"][0], date="2026-11-10")]}
    got = run_node(f"""
const d = {json.dumps(data)}, o = {json.dumps(old)}, n = {now};
console.log(JSON.stringify([
  (newsToShow(d, '/', null, n) || {{}}).slug,
  newsToShow(d, '/', 'b', n),
  (newsToShow(d, '/', 'a', n) || {{}}).slug,
  newsToShow(d, '/announcements/b', null, n),
  newsToShow(o, '/', null, n),
  (newsToShow(o, '/', null, Date.parse('2026-12-09T00:00:00Z')) || {{}}).slug,
  newsToShow({{posts: []}}, '/', null, n),
  newsToShow(null, '/', null, n),
]));""")
    assert got == ["b", None, "b", None, None, "b", None, None]


@pytestmark_node
def test_the_strip_escapes_what_it_draws():
    post = {"slug": "x", "path": "/announcements/x", "title": "<img src=x onerror=alert(1)>", "kind": "new"}
    html = run_node(f"console.log(JSON.stringify(newsStripHtml({json.dumps(post)})))")
    assert "<img" not in html and "&lt;img" in html and 'href="/announcements/x"' in html


def test_vercel_serves_the_hub_the_posts_and_the_json_from_the_cdn(posts):
    """The first route that matches wins on Vercel, so latest.json must come before the slug
    route (which would look for a page called latest.json) and carry a short cache."""
    def first(path):
        return next(r for r in _page_routes() if re.fullmatch(r["src"], path))
    assert first("/announcements")["dest"] == "/web/static/announcements.html"
    assert first(f"/announcements/{posts[0].slug}")["dest"] == "/web/static/announcements/$1.html"
    j = first("/announcements/latest.json")
    assert j["dest"] == "/web/static/announcements/latest.json"
    assert "max-age=300" in j["headers"]["cache-control"]
