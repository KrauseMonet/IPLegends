"""Write the announcements pages from `web/announcements/*.md`. [A380]

    uv run python -m tools.build_announcements           # (re)write the pages
    uv run python -m tools.build_announcements --check   # exit 1 if a committed page is stale

One source file a post, named `YYYY-MM-DD-slug.md`: the date is the day the feature was first
committed, the slug the page's address. A header, a `---` line, then the body:

    title: The draft: twelve picks from nineteen IPL seasons
    kind: new                      # new | improved | fixed | notice
    summary: One sentence for the list and the strip.
    try: /draft | Start a draft    # optional: a link to the thing itself
    order: 1                       # optional: higher comes first among posts of the same day
    ---
    Paragraphs, separated by a blank line.

    ## A heading
    - a list item
    **bold**, and [a link](/draft). A link goes to this site (/...) or https:// only.

Written out: `/announcements` (every post, newest first, by month), one page a post, and
`announcements/latest.json`, which the strip on the reading pages fetches (`common.js`).
Plain HTML like the articles (A306) and the history pages (A253), so a crawler reads the
whole thing; the shell is filled and the assets stamped here, so `tools.shell --check` and
`tools.stamp_assets --check` pass on them. No database: `--check` runs anywhere.
"""

from __future__ import annotations

import html
import json
import pathlib
import re
import sys
from dataclasses import dataclass
from datetime import date

from game.site import FOUNDER_LINKS, FOUNDER_NAME, SITE_ORIGIN, SITE_SOCIALS

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / "web" / "announcements"
STATIC = ROOT / "web" / "static"
OUT = STATIC / "announcements"
HUB = STATIC / "announcements.html"
LATEST = OUT / "latest.json"

KINDS = {"new": "New", "improved": "Improved", "fixed": "Fixed", "notice": "Notice"}
LATEST_COUNT = 3
NAME = re.compile(r"(\d{4}-\d{2}-\d{2})-([a-z0-9]+(?:-[a-z0-9]+)*)\.md")
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


class PostError(ValueError):
    pass


@dataclass(frozen=True)
class Post:
    day: date
    slug: str
    title: str
    kind: str
    summary: str
    body: str                  # the markdown, unrendered
    try_href: str | None = None
    try_label: str | None = None
    order: int = 0

    @property
    def path(self) -> str:
        return f"/announcements/{self.slug}"


# --------------------------------------------------------------------------- reading

def _safe_href(href: str) -> str:
    if href.startswith("/") and not href.startswith("//"):
        return href
    if href.startswith("https://"):
        return href
    raise PostError(f"link must be /... or https://: {href!r}")


def parse(path: pathlib.Path) -> Post:
    m = NAME.fullmatch(path.name)
    if not m:
        raise PostError(f"{path.name}: name must be YYYY-MM-DD-slug.md")
    head, sep, body = path.read_text().partition("\n---\n")
    if not sep:
        raise PostError(f"{path.name}: no '---' line between header and body")
    fields = {}
    for line in head.strip().splitlines():
        key, colon, value = line.partition(":")
        if not colon:
            raise PostError(f"{path.name}: header line without a colon: {line!r}")
        fields[key.strip()] = value.strip()
    for key in ("title", "kind", "summary"):
        if not fields.get(key):
            raise PostError(f"{path.name}: missing {key}")
    if fields["kind"] not in KINDS:
        raise PostError(f"{path.name}: kind must be one of {', '.join(KINDS)}")
    try_href = try_label = None
    if fields.get("try"):
        try_href, bar, try_label = fields["try"].partition("|")
        try_href, try_label = _safe_href(try_href.strip()), try_label.strip()
        if not bar or not try_label:
            raise PostError(f"{path.name}: try must be 'href | label'")
    if not body.strip():
        raise PostError(f"{path.name}: empty body")
    try:
        order = int(fields.get("order", "0"))
    except ValueError:
        raise PostError(f"{path.name}: order must be a whole number") from None
    return Post(date.fromisoformat(m.group(1)), m.group(2), fields["title"], fields["kind"],
                fields["summary"], body.strip(), try_href, try_label, order)


def load(source: pathlib.Path = SOURCE) -> list[Post]:
    """Every post, newest first; on the same day the higher `order`, then the later slug."""
    posts = [parse(p) for p in sorted(source.glob("*.md"))]
    slugs = [p.slug for p in posts]
    dupes = {s for s in slugs if slugs.count(s) > 1}
    if dupes:
        raise PostError(f"slug used twice: {', '.join(sorted(dupes))}")
    return sorted(posts, key=lambda p: (p.day, p.order, p.slug), reverse=True)


# --------------------------------------------------------------------------- rendering

def inline(text: str) -> str:
    """Escape, then the two inline forms: **bold** and [text](href)."""
    out = html.escape(text, quote=True)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)

    def link(m: re.Match) -> str:
        href = _safe_href(html.unescape(m.group(2)))
        rel = ' rel="noopener"' if href.startswith("https://") else ""
        return f'<a href="{html.escape(href, quote=True)}"{rel}>{m.group(1)}</a>'
    return LINK.sub(link, out)


def render(body: str) -> str:
    blocks = [b.strip() for b in re.split(r"\n\s*\n", body) if b.strip()]
    out = []
    for b in blocks:
        lines = b.splitlines()
        if b.startswith("### "):
            out.append(f"<h3>{inline(b[4:].strip())}</h3>")
        elif b.startswith("## "):
            out.append(f"<h2>{inline(b[3:].strip())}</h2>")
        elif all(l.startswith("- ") for l in lines):
            out.append("<ul>" + "".join(f"<li>{inline(l[2:].strip())}</li>" for l in lines) + "</ul>")
        else:
            out.append(f"<p>{inline(' '.join(l.strip() for l in lines))}</p>")
    return "\n".join(out)


def day_words(d: date) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def _links(links: dict[str, str]) -> str:
    return " · ".join(f'<a href="{html.escape(u)}" rel="noopener me">{html.escape(k)}</a>'
                      for k, u in links.items())


HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="google-adsense-account" content="ca-pub-2624074910535553">
<title>{title} · Fine Leg XI</title>
<meta name="description" content="{description}">
<link rel="canonical" href="{origin}{path}">
<link rel="alternate" type="application/json" href="/announcements/latest.json">
<link rel="icon" type="image/png" sizes="32x32" href="/static/favicon-32.png">
<link rel="icon" type="image/png" sizes="512x512" href="/static/favicon-512.png">
<link rel="apple-touch-icon" sizes="180x180" href="/static/favicon-180.png">
<link rel="manifest" href="/manifest.webmanifest">
<meta name="theme-color" content="#050b1a">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Fine Leg XI">
<meta property="og:title" content="Fine Leg XI">
<meta property="og:description" content="{description}">
<meta property="og:image" content="{origin}/static/og-image.png">
<meta property="og:type" content="{og_type}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:site" content="@finelegXI">
<meta name="twitter:image" content="{origin}/static/og-image.png">
<link rel="preload" href="/static/fonts/Archivo.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/static/fonts/Anton.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/static/fonts.css">
<link rel="stylesheet" href="/static/style.css">
<link rel="stylesheet" href="/static/crests.css">
{ld}</head>
<body>
<!-- shell:nav -->
<!-- /shell:nav -->
<div class="sheet">
  <article class="prose-page hx ann">
    <div class="report">
      <div class="over-line">{over}</div>
      <h1 class="call">{heading}</h1>
{byline}    </div>
{body}
  </article>

  <!-- shell:auth -->
<!-- /shell:auth -->

  <!-- shell:footer -->
<!-- /shell:footer -->
</div>

<script src="/static/common.js"></script>
<script src="/static/auth.js"></script>
<script src="/static/info.js"></script>
</body>
</html>
"""


def _person() -> dict:
    return {"@type": "Person", "name": FOUNDER_NAME, "url": f"{SITE_ORIGIN}/about",
            "sameAs": list(FOUNDER_LINKS.values())}


def _publisher() -> dict:
    return {"@type": "Organization", "name": "Fine Leg XI", "url": SITE_ORIGIN,
            "logo": f"{SITE_ORIGIN}/static/favicon-512.png", "sameAs": list(SITE_SOCIALS.values())}


def _ld(obj: dict) -> str:
    text = json.dumps({"@context": "https://schema.org", **obj}, ensure_ascii=False)
    text = text.replace("</", "<\\/")
    return f'<script type="application/ld+json">{text}</script>\n'


def _page(path: str, title: str, description: str, over: str, heading: str, byline: str,
          body: str, ld: str, og_type: str) -> str:
    from tools.build_history import finish_page
    return finish_page(HEAD.format(
        title=html.escape(title), description=html.escape(description), origin=SITE_ORIGIN,
        path=path, over=html.escape(over), heading=html.escape(heading), byline=byline,
        body=body, ld=ld, og_type=og_type))


def kind_tag(kind: str) -> str:
    return f'<span class="ann-kind ann-{kind}">{KINDS[kind]}</span>'


def author_box() -> str:
    return (f'<aside class="ann-author"><b>{html.escape(FOUNDER_NAME)}</b> builds Fine Leg XI, '
            f'alone, for fun. Find {html.escape(FOUNDER_NAME)} on {_links(FOUNDER_LINKS)}; '
            f'follow the site on {_links(SITE_SOCIALS)}.</aside>')


def post_page(post: Post, newer: Post | None, older: Post | None) -> str:
    byline = (f'      <p class="hx-byline">{kind_tag(post.kind)} By '
              f'<a href="/about#founder">{html.escape(FOUNDER_NAME)}</a> · '
              f'<time datetime="{post.day.isoformat()}">{day_words(post.day)}</time></p>\n')
    parts = [f'<section class="hx-sec ann-body">\n<p class="hx-lede">{inline(post.summary)}</p>\n'
             f'{render(post.body)}\n']
    if post.try_href:
        parts.append(f'<p class="ann-try"><a class="go-link" href="{html.escape(post.try_href)}">'
                     f'{html.escape(post.try_label)} &rarr;</a></p>\n')
    parts.append(author_box() + "\n</section>\n")
    nav = []
    if older:
        nav.append(f'<a class="ann-prev" href="{older.path}"><em>Earlier</em>{html.escape(older.title)}</a>')
    if newer:
        nav.append(f'<a class="ann-next" href="{newer.path}"><em>Later</em>{html.escape(newer.title)}</a>')
    parts.append('<section class="hx-sec"><nav class="ann-pager" aria-label="More announcements">'
                 + "".join(nav) + '</nav><p><a href="/announcements">All announcements</a></p></section>')
    ld = _ld({"@type": "BlogPosting", "headline": post.title, "description": post.summary,
              "datePublished": post.day.isoformat(), "dateModified": post.day.isoformat(),
              "author": _person(), "publisher": _publisher(),
              "mainEntityOfPage": SITE_ORIGIN + post.path,
              "image": f"{SITE_ORIGIN}/static/og-image.png"})
    return _page(post.path, post.title, post.summary, "ANNOUNCEMENT", post.title, byline,
                 "".join(parts), ld, "article")


def hub_page(posts: list[Post]) -> str:
    months: dict[str, list[Post]] = {}
    for p in posts:
        months.setdefault(p.day.strftime("%B %Y"), []).append(p)
    parts = ['<section class="hx-sec">\n<p class="hx-lede">Everything new on Fine Leg XI, from the '
             'first draft in July 2026 to today: each game, each feature and each change worth '
             'knowing about, dated by the day it was built and written up by the person who built '
             f'it. {len(posts)} posts, newest first.</p>\n'
             f'<p>Follow along on {_links(SITE_SOCIALS)}.</p>\n</section>\n']
    for month, ps in months.items():
        rows = "".join(
            f'<li><a href="{p.path}"><time datetime="{p.day.isoformat()}">{p.day.day} {p.day.strftime("%b")}'
            f'</time>{kind_tag(p.kind)}<b>{html.escape(p.title)}</b>'
            f'<span>{inline(p.summary)}</span></a></li>' for p in ps)
        parts.append(f'<section class="hx-sec"><h2>{month}</h2><ul class="ann-list">{rows}</ul></section>\n')
    parts.append(f'<section class="hx-sec">{author_box()}</section>\n')
    ld = _ld({"@type": "Blog", "name": "Fine Leg XI announcements",
              "url": f"{SITE_ORIGIN}/announcements", "author": _person(), "publisher": _publisher(),
              "blogPost": [{"@type": "BlogPosting", "headline": p.title, "url": SITE_ORIGIN + p.path,
                            "datePublished": p.day.isoformat()} for p in posts[:20]]})
    return _page("/announcements", "Announcements",
                 "Every new game, feature and change on Fine Leg XI, dated and explained.",
                 "FINE LEG XI", "Announcements",
                 f'      <p class="hx-byline">By <a href="/about#founder">{html.escape(FOUNDER_NAME)}</a></p>\n',
                 "".join(parts), ld, "website")


def latest(posts: list[Post]) -> str:
    rows = [{"slug": p.slug, "path": p.path, "title": p.title, "date": p.day.isoformat(),
             "kind": p.kind, "summary": p.summary} for p in posts[:LATEST_COUNT]]
    return json.dumps({"posts": rows}, ensure_ascii=False, indent=1) + "\n"


def outputs(posts: list[Post]) -> dict[pathlib.Path, str]:
    want = {HUB: hub_page(posts), LATEST: latest(posts)}
    for i, p in enumerate(posts):
        newer = posts[i - 1] if i > 0 else None
        older = posts[i + 1] if i + 1 < len(posts) else None
        want[OUT / f"{p.slug}.html"] = post_page(p, newer, older)
    return want


def main(check: bool = False) -> int:
    want = outputs(load())
    have = {p for p in OUT.glob("*.html")} | {LATEST}
    stale = sorted(p.name for p, t in want.items() if not p.exists() or p.read_text() != t)
    orphans = sorted(p.name for p in have - set(want))
    if check:
        for name in stale:
            print(f"stale: {name}")
        for name in orphans:
            print(f"no source: {name}")
        if not stale and not orphans:
            print(f"announcements current ({len(want) - 2} posts)")
        return 1 if stale or orphans else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for p in orphans:
        (OUT / p).unlink()
    for p, t in want.items():
        p.write_text(t)
    print(f"announcements written ({len(want) - 2} posts, {len(stale)} changed, {len(orphans)} removed)")
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv))
