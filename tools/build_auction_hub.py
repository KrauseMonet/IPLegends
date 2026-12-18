"""Write the IPL 2027 auction hub, `/ipl-auction-2027`, as it stands after the auction [A324, A391].

    uv run python -m tools.build_auction_hub           # (re)write web/static/ipl-auction-2027.html
    uv run python -m tools.build_auction_hub --check   # exit 1 if the committed page is stale

WHAT. The auction of 16 December 2026 as it finished [A391]: what was sold and for how much,
the verdict on every franchise (A389, `tools.build_verdicts`), the ten dearest buys, each
franchise's final squad and money left, every sale beside its reserve price, and who went
unsold or withdrew. [A392] Also where the money went (by franchise, overseas against Indian,
by role, to players new to the IPL), every buy with no IPL match beside his latest T20 line,
and this auction against the mini auctions since 2019, with a record line that is printed
only when the history file bears it out. Everything the page showed before the auction (the countdown, the need
meters, the released players and the register) is gone; the needs article it linked to stays
under Articles. Plain HTML, because that is what a search engine and AdSense read (A253).

FROM WHAT. `data/mini2027.json.gz` (the retained squads, purses and the 3 December list, as
the mock auction plays them), `etl/overrides/auction_2027_official.csv` (reserve prices and
sets), `etl/overrides/auction_2027_results.csv` (every sale, read off the IPL's sold list), and
`etl/overrides/auction_history.csv` (A317: every auction sale 2008-2026, for the context and
the record).
That file's `void` status means void for Predict the Auction scoring only (A390): the player
was really bought, so the hub counts him. No database and no network, so `--check` runs
anywhere.

NO RATINGS. As before (A298): nothing here ranks a player by anything but what a franchise paid.
"""
from __future__ import annotations

import json
import sys

from etl.derive_people import OVERRIDES, read_override
from game import auction as au
from game import auction_hub as hub
from game import mini2027 as mini
from tools.build_history import STATIC, esc, page, para, plural, section
from tools import build_verdicts as verdicts   # [A389] the verdicts, near the top of the hub
from tools.snapshot_mini import load_preset
from web.crests import crest_key, crest_url
from web.premium import PASSES

OUT = STATIC / "ipl-auction-2027.html"
PATH = "/ipl-auction-2027"
COMPARE = STATIC / "almanack" / "compare.json"
RESULTS = OVERRIDES / "auction_2027_results.csv"
AUCTION_DATE = "16 December 2026"
TOP_BUYS = 10
CARD_BUYS = 3        # [A392] buys shown on a squad card before the rest fold
NEW_SHOWN = 10       # [A392] newcomers shown before the rest fold
OVERSEAS_CAP = 8     # a mini auction squad's overseas places (A297)
HISTORY = OVERRIDES / "auction_history.csv"

ROLE = {"batter": "Batter", "bowler": "Bowler", "allrounder": "All-rounder", "keeper": "Wicketkeeper"}
NAMES = dict(au.FRANCHISES)

# Retained players who left a squad on auction day, with their salary back to the purse. Hand
# kept: the sale list cannot see them. Checked against each verdict's money line by a test.
LEAVERS = [
    hub.Leaver("50c6bc2b", "CSK", "Liam Livingstone retired from the IPL on auction day; "
               "his ₹6 cr went back to Chennai's purse"),
]
# Bought players who were not on the 3 December list, so have no card: (country, role).
ADDED_LATE = {"Nahid Rana": ("Bangladesh", "bowler")}


def money(lakh: int | float) -> str:
    """₹47.45 cr, ₹8.75 cr, ₹75 lakh -- as the auction itself is read out."""
    if lakh < 100:
        return f"₹{lakh:g} lakh"
    return f"₹{lakh / 100:.2f}".rstrip("0").rstrip(".") + " cr"


def people() -> dict[str, tuple[str, str]]:
    """person id -> (Almanack page slug, country), for every player with an IPL record."""
    doc = json.loads(COMPARE.read_text())
    return {p["id"]: (slug, p.get("country") or "") for slug, p in doc["players"].items()}


def list_rows() -> list[dict]:
    """[A356] The BCCI's official list, in its own order, less anyone who withdrew before it [A381]."""
    return sorted((r for r in read_override(OVERRIDES / "auction_2027_official.csv") if mini.on_list(r)),
                  key=lambda r: int(r["sr"]))


def official_rows(preset) -> dict[str, dict]:
    """person id -> his row of the official list. The preset's lots ARE the list, in its order
    (`game.mini2027.build_preset`), so they pair one for one; each pair's set must agree, or
    the page refuses to build rather than describe a player by someone else's row."""
    rows = list_rows()
    if len(rows) != len(preset.lots):
        raise SystemExit("the preset's lots are not the official list: rebuild tools.snapshot_mini")
    out = {}
    for (c, _b, _cap), r in zip(preset.lots, rows):
        if preset.sets.get(c.person_id) != r["set"]:
            raise SystemExit(f"{c.name} is not row {r['sr']} ({r['name']}): rebuild the preset")
        out[c.person_id] = r
    return out


def read_results(rows: list[dict] | None = None) -> tuple[list[hub.Sale], list[dict]]:
    """(every sale, every withdrawal) from the results file. `sold` and `void` are sales;
    `void` is a Predict the Auction ruling (A390), not a sale that did not happen."""
    rows = read_override(RESULTS) if rows is None else rows
    sales, withdrawn = [], []
    for r in rows:
        status = (r.get("status") or "").strip().lower()
        if status in ("sold", "void"):
            sales.append(hub.Sale(r["name"], r["team"], int(r["price_lakh"]), r.get("person_id") or None))
        elif status == "withdrawn":
            withdrawn.append(r)
        else:
            raise SystemExit(f"{r['name']}: status {status!r} is not sold, void or withdrawn")
    return sales, withdrawn


class Who:
    """How a player is named and placed on the page."""

    def __init__(self) -> None:
        self.pages = people()
        self.countries = {r["name"]: r["country"] for r in list_rows() if r.get("country")}

    def name(self, card, fallback: str = "") -> str:
        if card is None:
            return esc(fallback)
        known = self.pages.get(card.person_id)
        if known and (STATIC / "almanack" / "players" / f"{known[0]}.html").exists():
            return f'<a href="/almanack/players/{known[0]}">{esc(card.name)}</a>'
        return esc(card.name)

    def country(self, card, fallback: str = "") -> str:
        if card is None:
            return ADDED_LATE.get(fallback, ("", ""))[0]
        known = self.pages.get(card.person_id)
        c = (known[1] if known else "") or self.countries.get(card.name, "")
        if c:
            return c
        return "India" if card.overseas is False else "Overseas" if card.overseas else ""


def role_of(card, name: str) -> str:
    return ROLE.get(card.role if card else ADDED_LATE.get(name, ("", ""))[1], "")


def marks(card) -> str:
    if card is None:
        return ""
    out = []
    if card.keeper_eligible:
        out.append('<span class="ah-mk" title="Keeps wicket">gloves</span>')
    if card.has_bowl and card.bowling_style:
        out.append(f'<span class="ah-mk">{card.bowling_style}</span>')
    if card.overseas:
        out.append('<span class="ah-mk os" title="Overseas">OS</span>')
    return "".join(out)


def crest_chip(short: str, size: int = 22) -> str:
    """A franchise's crest, small, naming it on hover, linking to its squad below."""
    name = NAMES[short]
    url = crest_url(name)
    inner = (f'<img src="{url}" alt="{esc(short)}" width="{size}" height="{size}" loading="lazy">'
             if url else esc(short))
    return f'<a class="ah-chip" href="#{short.lower()}" title="{esc(name)}">{inner}</a>'


def times_reserve(sale: hub.Sale, reserve: dict[str, int]) -> str:
    """'20× reserve', or why there is none."""
    r = reserve.get(sale.person_id or "")
    if not r:
        return "added to the auction late"
    x = sale.lakh / r
    if x < 1.05:
        return "at his reserve"
    if x >= 10:
        return f"{x:.0f}× reserve"
    return f"{x:.1f}× reserve".replace(".0×", "×")


# --------------------------------------------------------------------------- sections

def record_line(top: hub.Sale, history: list[dict]) -> str:
    """[A392] '... the highest price ever paid at an IPL auction', but only if the history says
    so: the dearest rupee-era sale and a generous bound on every dollar-era one are both beaten."""
    before, dollar_bound = hub.dearest_before(history)
    if top.lakh <= hub.price_of(before) or top.lakh <= dollar_bound:
        return ""
    return (f'    <p class="ah-record"><span>Record</span>{esc(top.name)} went to {esc(NAMES[top.team])} '
            f'for {money(top.lakh)}, the highest price ever paid at an IPL auction. The old mark was '
            f'{esc(hub.plain_name(before["name"]))}\'s {money(hub.price_of(before))} to {esc(before["team"])} in '
            f'{before["year"]}.</p>\n')


def hero(sales: list[hub.Sale], unsold: int, history: list[dict]) -> str:
    total = sum(s.lakh for s in sales)
    top = max(sales, key=lambda s: s.lakh)
    tiles = [(str(len(sales)), "players sold"), (money(total), "spent"),
             (money(top.lakh), f"{top.name}, {top.team}"), (str(unsold), "went unsold")]
    stats = "".join(f'<div class="ah-stat"><b>{v}</b><span>{esc(k)}</span></div>' for v, k in tiles)
    return (
        f'    <section class="hx-sec ah-top"><p class="ah-when">The mini auction · {AUCTION_DATE}</p>'
        f'<div class="ah-stats">{stats}</div>\n'
        + record_line(top, history)
        + '    <p class="actions ah-cta"><a class="go" href="/ipl-auction-2027/pauls-calls">Paul\'s calls for the season</a>'
          '<a class="go ghost" href="/auction">Run the auction yourself</a></p>\n'
        + pass_note() + '</section>\n')


def pass_note() -> str:
    """[A330] The Auction Pass, from `web.premium.PASSES` so the price cannot drift."""
    p = PASSES["auction"]
    return (f'    <p class="ah-pass"><a href="/premium">★ {esc(p.name)}, ₹{p.rupees}</a>: '
            f'Pro rooms with friends, career boosts and every premium extra until '
            f'{p.ends_on.day} {p.ends_on:%B} {p.ends_on.year}. The mock auction stays free.</p>\n')


def top_section(teams: list[hub.FinalTeam], reserve: dict[str, int], who: Who) -> str:
    buys = all_buys(teams)
    cards = []
    for i, (s, c) in enumerate(buys[:TOP_BUYS], 1):
        key = crest_key(NAMES[s.team]) or s.team
        crest = crest_url(NAMES[s.team])
        img = f'<img class="ah-crest" src="{crest}" alt="" width="56" height="56" loading="lazy">' if crest else ""
        facts = " · ".join(x for x in (who.country(c, s.name), role_of(c, s.name)) if x)
        cards.append(
            f'<div class="ah-buy crest-{key}">{img}<span class="ah-buy-n">{i}</span>'
            f'<b class="ah-buy-price">{money(s.lakh)}</b>'
            f'<span class="ah-buy-name">{who.name(c, s.name)}</span>'
            f'<span class="ah-buy-to"><a href="#{s.team.lower()}">{esc(NAMES[s.team])}</a></span>'
            f'<span class="ah-buy-facts">{esc(facts)}<em>{esc(times_reserve(s, reserve))}</em></span></div>')
    return section("The dearest buys", f'<div class="ah-buys">{"".join(cards)}</div>')


def all_buys(teams: list[hub.FinalTeam]) -> list[tuple[hub.Sale, object]]:
    return sorted(((s, c) for t in teams for s, c in t.bought), key=lambda sc: (-sc[0].lakh, sc[0].name))


def new_to_ipl(s: hub.Sale, c, who: Who) -> bool:
    """[A392] A buy with no IPL match in the archive (2008-2026). Nahid Rana, added late, has
    no card and no IPL match either."""
    return not (c and c.person_id in who.pages)


def pct(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else "0%"


def bar(parts: list[tuple[str, int, str]], whole: int) -> str:
    """A stacked bar of (label, lakh, class) parts, each labelled in text beside it too."""
    segs = "".join(f'<i class="{cls}" style="width:{100 * v / whole:.2f}%" title="{esc(k)}: {money(v)}"></i>'
                   for k, v, cls in parts if v)
    return f'<div class="ah-stack" aria-hidden="true">{segs}</div>'


def money_section(teams: list[hub.FinalTeam], reserve: dict[str, int], who: Who) -> str:
    """[A392] Where the ₹223.25 cr went: by franchise (overseas and Indian), by role, to players
    new to the IPL, and how far over the reserve. Counts and money only, no rating."""
    buys = all_buys(teams)
    total = sum(s.lakh for s, _c in buys)
    foreign = {(t.short, s.name) for t in teams for s, _c in t.bought if s.name in t.overseas_sales}
    os_l = sum(s.lakh for s, _c in buys if (s.team, s.name) in foreign)
    os_n = sum(1 for s, _c in buys if (s.team, s.name) in foreign)
    new = [(s, c) for s, c in buys if new_to_ipl(s, c, who)]
    new_l = sum(s.lakh for s, _c in new)
    at_res = [s for s, _c in buys if reserve.get(s.person_id or "") and s.lakh < reserve[s.person_id] * 1.05]
    multiple = [(s.lakh / reserve[s.person_id], s) for s, _c in buys if reserve.get(s.person_id or "")]
    big_x, big = max(multiple, key=lambda xs: (xs[0], xs[1].lakh))
    tiles = [
        (pct(os_l, total), f"to {plural(os_n, 'overseas player')} · {money(os_l)}"),
        (pct(new_l, total), f"to {plural(len(new), 'player')} new to the IPL · {money(new_l)}"),
        (f"{len(at_res)} of {len(buys)}", "sold at their reserve"),
        (f"{big_x:.0f}×", f"{big.name}: price over reserve"),
    ]
    stat = "".join(f'<div class="ah-stat"><b>{esc(v)}</b><span>{esc(k)}</span></div>' for v, k in tiles)
    top = max(t.spent for t in teams)
    rows = []
    for t in sorted(teams, key=lambda t: (-t.spent, t.short)):
        os_t = sum(s.lakh for s, _c in t.bought if s.name in t.overseas_sales)
        key = crest_key(t.name) or t.short
        rows.append(
            f'<li class="crest-{key}"><span class="ah-spend-who">{crest_chip(t.short, 20)}<b>{esc(t.short)}</b></span>'
            f'<span class="ah-spend-bar" style="width:{100 * t.spent / top:.2f}%">'
            f'<i class="os" style="width:{100 * os_t / t.spent if t.spent else 0:.2f}%"></i><i class="in"></i></span>'
            f'<span class="ah-spend-n">{money(t.spent)}<small>{money(os_t)} overseas</small></span></li>')
    roles: dict[str, int] = {}
    for s, c in buys:
        r = role_of(c, s.name) or "Other"
        roles[r] = roles.get(r, 0) + s.lakh
    order = [r for r in ("Bowler", "Batter", "All-rounder", "Wicketkeeper", "Other") if r in roles]
    cls = {"Bowler": "r1", "Batter": "r2", "All-rounder": "r3", "Wicketkeeper": "r4", "Other": "r5"}
    legend = "".join(f'<span><i class="{cls[r]}"></i>{esc(r)}s {money(roles[r])} · {pct(roles[r], total)}</span>'
                     for r in order).replace("Others", "Other")
    body = (f'<div class="ah-stats ah-stats-money">{stat}</div>'
            '<h3 class="ah-sub">By franchise</h3>'
            '<p class="ah-key"><span><i class="os"></i>Overseas</span><span><i class="in"></i>Indian</span></p>'
            f'<ol class="ah-spend">{"".join(rows)}</ol>'
            '<h3 class="ah-sub">By role</h3>'
            + bar([(r, roles[r], cls[r]) for r in order], total)
            + f'<p class="ah-key ah-roles">{legend}</p>')
    return section("Where the money went", body)


def context_section(sales: list[hub.Sale], history: list[dict]) -> str:
    """[A392] This auction beside the mini auctions before it, from the Almanack's auction history."""
    past = hub.past_minis(history)
    top = max(sales, key=lambda s: s.lakh)
    rows = [(2027, len(sales), sum(s.lakh for s in sales), top.name, NAMES[top.team], top.lakh, True)]
    rows += [(p.year, p.sold, p.lakh, p.top_name, p.top_team, p.top_lakh, False) for p in reversed(past)]
    most = max(r[2] for r in rows)
    trs = "".join(
        f'<tr{" class=now" if now else ""}><td>{y}</td><td class="n">{n}</td>'
        f'<td class="ah-ctx-bar"><span style="width:{100 * l / most:.1f}%"></span>{money(l)}</td>'
        f'<td>{esc(name)} <small>{esc(team)}</small></td><td class="n">{money(tl)}</td></tr>'
        for y, n, l, name, team, tl, now in rows)
    table = ('<div class="hx-scroll"><table class="hx-table ah-ctx"><thead><tr><th>Season</th>'
             '<th class="n">Sold</th><th>Spent</th><th>Dearest</th><th class="n">Price</th></tr></thead>'
             f'<tbody>{trs}</tbody></table></div>')
    intro = para("The mini auctions since 2019, by the season each was for. The mega auctions of "
                 "2022 and 2025 rebuilt every squad, so they are left out.")
    more = '<p class="ah-more-link"><a href="/almanack/auctions">Every IPL auction since 2008 →</a></p>'
    return section("Against the mini auctions before it", intro + table + more)


def line_of(c, figures: dict[str, list[dict]]) -> str:
    """His latest line in other T20 cricket, in his own discipline, from the 2027 preset."""
    rows = figures.get(c.person_id if c else "", [])
    if not rows:
        return ""
    r = rows[0]
    bat = f'{r["runs"]} runs, SR {100 * r["runs"] / r["balls"]:.0f}' if r["balls"] else ""
    bowl = f'{r["wkts"]} wkts, econ {6 * r["conceded"] / r["bowled"]:.2f}' if r["bowled"] else ""
    role = c.role if c else ""
    parts = [bowl] if role == "bowler" else [bat, bowl] if role == "allrounder" else [bat]
    parts = [p for p in parts if p] or [p for p in (bat, bowl) if p][:1]
    season = "career" if r["season"] == "career" else r["season"]
    return f'{r["label"]} {season}: ' + "; ".join(parts) if parts else ""


def newcomers_section(teams: list[hub.FinalTeam], who: Who, figures: dict[str, list[dict]]) -> str:
    """[A392] Every buy with no IPL match, with his latest line in other T20 cricket."""
    new = [(s, c) for s, c in all_buys(teams) if new_to_ipl(s, c, who)]

    def tr(s, c) -> str:
        return (f'<tr><td>{who.name(c, s.name)}<small class="ah-nc-c">{esc(who.country(c, s.name))}</small></td>'
                f'<td><span class="ah-sale-to">{crest_chip(s.team, 18)}{esc(s.team)}</span></td>'
                f'<td class="n">{money(s.lakh)}</td><td>{esc(role_of(c, s.name))}</td>'
                f'<td class="ah-nc-line">{esc(line_of(c, figures)) or "–"}</td></tr>')
    head = ('<thead><tr><th>Player</th><th>Team</th><th class="n">Price</th><th>Role</th>'
            '<th>Latest T20 line</th></tr></thead>')
    first = "".join(tr(s, c) for s, c in new[:NEW_SHOWN])
    rest = "".join(tr(s, c) for s, c in new[NEW_SHOWN:])
    body = (para(f"{plural(len(new), 'buy')} had never played an IPL match. Each is shown with the latest "
                 "line in other T20 cricket: the Syed Mushtaq Ali Trophy, a league, or his T20I career.")
            + f'<div class="hx-scroll"><table class="hx-table ah-nc">{head}<tbody>{first}</tbody></table></div>'
            + (f'<details class="ah-set"><summary><b>The other {len(new) - NEW_SHOWN}</b>'
               f'<span>{plural(len(new) - NEW_SHOWN, "player")}</span></summary>'
               f'<div class="hx-scroll"><table class="hx-table ah-nc">{head}<tbody>{rest}</tbody></table></div></details>'
               if rest else ""))
    return section("New to the IPL", body)


def squad_card(t: hub.FinalTeam, who: Who, verdict) -> str:
    key = crest_key(t.name) or t.short
    crest = crest_url(t.name)
    img = f'<img class="ah-crest" src="{crest}" alt="" width="64" height="64" loading="lazy">' if crest else ""
    pct_ = 100 * t.spent / t.start if t.start else 0
    new = sum(1 for s, c in t.bought if new_to_ipl(s, c, who))
    facts = [("Spent", money(t.spent)), ("Overseas", f"{t.overseas}/{OVERSEAS_CAP}"), ("New to IPL", new)]

    def li(s, c) -> str:
        return f'<li><span>{who.name(c, s.name)}{marks(c)}</span><b>{money(s.lakh)}</b></li>'
    shown = "".join(li(s, c) for s, c in t.bought[:CARD_BUYS])
    rest = t.bought[CARD_BUYS:]
    more = (f'<details class="ah-more"><summary>{plural(len(rest), "more buy")}</summary>'
            f'<ul class="ah-bought">{"".join(li(s, c) for s, c in rest)}</ul></details>' if rest else "")
    groups = []
    for b in hub.BANDS:
        rows = [c for c in t.kept if hub.band_of(c) == b]
        if rows:
            lis = "".join(f'<li>{who.name(c)}{marks(c)}</li>' for c in rows)
            groups.append(f'<h4>{hub.BAND_LABEL[b]} <small>{len(rows)}</small></h4><ul>{lis}</ul>')
    grade = (f'<span class="vd-card-grade {verdicts.grade_cls(verdict.grade)}">{esc(verdict.grade)}</span>'
             if verdict and verdict.grade else "")
    link = (f'<a class="ah-analysis" href="{verdict.path}">Read the verdict →</a>' if verdict else "")
    return (
        f'<article class="ah-team crest-{key}" id="{t.short.lower()}">{img}'
        f'<header><em>{t.short}</em>{grade}<h3>{esc(t.name)}</h3></header>'
        f'<div class="ah-purse"><b>{money(t.remaining)}</b><span>left of {money(t.start)}</span></div>'
        f'<div class="ah-bar" aria-hidden="true"><i style="width:{pct_:.1f}%"></i></div>'
        '<dl class="ah-facts">' + "".join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in facts) + '</dl>'
        f'<h4 class="ah-bought-h">Bought · {len(t.bought)}</h4><ul class="ah-bought">{shown}</ul>{more}'
        f'<details class="ah-squad"><summary>Retained ({len(t.kept)})</summary>{"".join(groups)}</details>'
        f'{link}</article>')


def squads_section(teams: list[hub.FinalTeam], who: Who) -> str:
    by_code = {v.code: v for v in verdicts.load() if v.code != verdicts.CALLS}
    jump = "".join(crest_chip(t.short, 28) for t in teams)
    intro = para("Each franchise's squad as the auction ended: money left, its three dearest buys and "
                 "the rest folded, then the retained players, trades included.")
    cards = "".join(squad_card(t, who, by_code.get(t.short)) for t in teams)
    return section("The ten squads", intro + f'<nav class="ah-jump" aria-label="Jump to a squad">{jump}</nav>'
                   + f'<div class="ah-teams">{cards}</div>')


def sales_section(teams: list[hub.FinalTeam], reserve: dict[str, int], sets: dict[str, str], who: Who) -> str:
    buys = all_buys(teams)
    rows = []
    for i, (s, c) in enumerate(buys, 1):
        r = reserve.get(s.person_id or "")
        rows.append(
            f'<tr class="ah-sale"><td>{i}</td><td>{who.name(c, s.name)}</td>'
            f'<td><span class="ah-sale-to">{crest_chip(s.team, 18)}{esc(s.team)}</span></td>'
            f'<td class="n">{money(s.lakh)}</td><td class="n">{money(r) if r else "–"}</td>'
            f'<td class="n">{esc(times_reserve(s, reserve).replace(" reserve", "")) if r else "late"}</td>'
            f'<td>{esc(sets.get(s.person_id or "", ""))}</td></tr>')
    table = ('<div class="hx-scroll"><table class="hx-table ah-sales"><thead><tr><th>#</th><th>Player</th>'
             '<th>Team</th><th class="n">Price</th><th class="n">Reserve</th><th class="n">×</th>'
             f'<th>Set</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')
    body = (f'<details class="ah-set ah-all-sales"><summary><b>All {plural(len(buys), "sale")}, dearest first</b>'
            '<span>each beside the reserve the BCCI listed</span></summary>' + table + '</details>')
    return section("Every sale", body)


def unsold_section(preset, sold_ids: set[str], withdrawn: list[dict], reserve: dict[str, int], who: Who) -> str:
    out_ids = {r.get("person_id") for r in withdrawn}
    unsold = [(c, cap) for c, _b, cap in preset.lots if c.person_id not in sold_ids and c.person_id not in out_ids]
    capped = [c for c, cap in unsold if cap]
    uncapped = [c for c, cap in unsold if not cap]

    def names(cs) -> str:
        cs = sorted(cs, key=lambda c: (-reserve.get(c.person_id, 0), c.name))
        return "".join(f'<li>{who.name(c)}{marks(c)}<small>{money(reserve.get(c.person_id, 0))}</small></li>' for c in cs)

    gone = "".join(f'<li>{esc(r["name"])}</li>' for r in withdrawn)
    body = (para(f"{plural(len(unsold), 'player')} on the list of 3 December found no buyer, in "
                 "reserve-price order.")
            + f'<details class="ah-set"><summary><b>Capped</b><span>{plural(len(capped), "player")}</span></summary>'
              f'<ul class="ah-unsold">{names(capped)}</ul></details>'
            + f'<details class="ah-set"><summary><b>Uncapped</b><span>{plural(len(uncapped), "player")}</span></summary>'
              f'<ul class="ah-unsold">{names(uncapped)}</ul></details>'
            + (f'<h3 class="ah-sub">Withdrew before their lots</h3><ul class="ah-unsold">{gone}</ul>' if withdrawn else ""))
    return section("Unsold and withdrawn", body)


def notes_section() -> str:
    left = " ".join(lv.note + "." for lv in LEAVERS)
    return ('    <p class="hx-note">Sales and prices from the IPL\'s list of players sold on '
            f'{AUCTION_DATE}, accelerated rounds included; reserve prices and sets from the BCCI\'s '
            'auction list of 3 December. Nahid Rana was added to the auction on 15 December, so he has '
            f'no reserve price here. {esc(left)} Each franchise starts from the money it took into '
            'the auction, from the BCCI\'s media advisory of 25 November with the later refunds and '
            'trades. Earlier auctions are from the Almanack\'s auction history, read off Wikipedia and '
            'checked against the IPL\'s own totals from 2021. Nothing on this page rates a player.</p>\n')


def build() -> str:
    preset = load_preset()
    if preset is None:
        raise SystemExit("data/mini2027.json.gz is missing: run uv run python -m tools.snapshot_mini")
    sales, withdrawn = read_results()
    overseas_extra = {n: c != "India" for n, (c, _r) in ADDED_LATE.items()}
    teams = hub.final_teams(preset, sales, LEAVERS, overseas_extra)
    rows = official_rows(preset)
    reserve = {p: int(r["reserve_lakh"]) for p, r in rows.items()}
    sets = {p: r["set"] for p, r in rows.items()}
    sold_ids = {s.person_id for s in sales if s.person_id}
    unsold = sum(1 for c, _b, _cap in preset.lots
                 if c.person_id not in sold_ids and c.person_id not in {r.get("person_id") for r in withdrawn})
    who = Who()
    history = read_override(HISTORY)
    body = (hero(sales, unsold, history) + verdicts.hub_section() + top_section(teams, reserve, who)
            + money_section(teams, reserve, who) + newcomers_section(teams, who, preset.figures)
            + squads_section(teams, who) + context_section(sales, history)
            + sales_section(teams, reserve, sets, who)
            + unsold_section(preset, sold_ids, withdrawn, reserve, who) + notes_section())
    return page(PATH, "IPL 2027 auction: every sale, the final squads and the verdicts",
                f"The IPL 2027 auction of {AUCTION_DATE}: {len(sales)} players sold, every price, each "
                "franchise's final squad and money left, and a verdict on every team.",
                "IPL 2027 · AUCTION", "The IPL 2027 auction", body, subnav="")   # not an Almanack page [A383]


def main(check: bool = False) -> int:
    text = build()
    if check:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"stale: {OUT.name} -- run uv run python -m tools.build_auction_hub")
            return 1
        print(f"{OUT.name} current")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(STATIC.parent.parent)} ({len(text) // 1024} kB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv))
