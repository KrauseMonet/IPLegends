"""Write the IPL 2027 auction hub, `/ipl-auction-2027`, as it stands after the auction [A324, A391].

    uv run python -m tools.build_auction_hub           # (re)write web/static/ipl-auction-2027.html
    uv run python -m tools.build_auction_hub --check   # exit 1 if the committed page is stale

WHAT. The auction of 16 December 2026 as it finished [A391]: what was sold and for how much,
the verdict on every franchise (A389, `tools.build_verdicts`), the ten dearest buys, each
franchise's final squad and money left, every sale beside its reserve price, and who went
unsold or withdrew. Everything the page showed before the auction (the countdown, the need
meters, the released players and the register) is gone; the needs article it linked to stays
under Articles. Plain HTML, because that is what a search engine and AdSense read (A253).

FROM WHAT. `data/mini2027.json.gz` (the retained squads, purses and the 3 December list, as
the mock auction plays them), `etl/overrides/auction_2027_official.csv` (reserve prices and
sets), and `etl/overrides/auction_2027_results.csv` (every sale, read off the IPL's sold list).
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

def hero(sales: list[hub.Sale], unsold: int, withdrawn: int) -> str:
    total = sum(s.lakh for s in sales)
    top = max(sales, key=lambda s: s.lakh)
    tiles = [(str(len(sales)), "players sold"), (money(total), "spent"),
             (money(top.lakh), f"{top.name}, {top.team}"), (str(unsold), "went unsold")]
    stats = "".join(f'<div class="ah-stat"><b>{v}</b><span>{esc(k)}</span></div>' for v, k in tiles)
    return (
        f'    <section class="hx-sec ah-top"><div class="ah-hero"><div class="ah-date"><b>{AUCTION_DATE}</b>'
        f'<span class="ah-count">The auction is done</span></div>'
        f'<div class="ah-stats">{stats}</div></div>\n'
        + para(f"The ten franchises bought {plural(len(sales), 'player')} for {money(total)} in the "
               f"mini auction. The dearest was {esc(top.name)}, to {esc(NAMES[top.team])} for "
               f"{money(top.lakh)}. {plural(unsold, 'player')} on the list went unsold, and "
               f"{plural(withdrawn, 'player')} withdrew before their lots.")
        + '\n    <p class="actions ah-cta"><a class="go" href="/ipl-auction-2027/pauls-calls">Paul\'s calls for the season</a>'
          '<a class="go ghost" href="/ipl-auction-2027/predict">Predict the Auction</a>'
          '<a class="go ghost" href="/auction">Run the auction yourself</a></p>\n'
        + pass_note() + '</section>\n')


def pass_note() -> str:
    """[A330] The Auction Pass, from `web.premium.PASSES` so the price cannot drift."""
    p = PASSES["auction"]
    return (f'    <p class="ah-pass"><a href="/premium">★ {esc(p.name)}, ₹{p.rupees}</a>: '
            f'Pro rooms with friends, career boosts and every premium extra until '
            f'{p.ends_on.day} {p.ends_on:%B} {p.ends_on.year}. The mock auction stays free.</p>\n')


def top_section(teams: list[hub.FinalTeam], reserve: dict[str, int], who: Who) -> str:
    buys = sorted(((s, c) for t in teams for s, c in t.bought), key=lambda sc: (-sc[0].lakh, sc[0].name))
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


def squad_card(t: hub.FinalTeam, who: Who, verdict) -> str:
    key = crest_key(t.name) or t.short
    crest = crest_url(t.name)
    img = f'<img class="ah-crest" src="{crest}" alt="" width="64" height="64" loading="lazy">' if crest else ""
    pct = 100 * t.spent / t.start if t.start else 0
    facts = [("Spent", money(t.spent)), ("Bought", len(t.bought)), ("Squad", t.size), ("Overseas", t.overseas)]
    bought = "".join(
        f'<li><span>{who.name(c, s.name)}{marks(c)}</span><b>{money(s.lakh)}</b></li>' for s, c in t.bought)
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
        f'<div class="ah-bar" aria-hidden="true"><i style="width:{pct:.1f}%"></i></div>'
        '<dl class="ah-facts">' + "".join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in facts) + '</dl>'
        f'<h4 class="ah-bought-h">Bought</h4><ul class="ah-bought">{bought}</ul>'
        f'<details class="ah-squad"><summary>Retained ({len(t.kept)})</summary>{"".join(groups)}</details>'
        f'{link}</article>')


def squads_section(teams: list[hub.FinalTeam], who: Who) -> str:
    by_code = {v.code: v for v in verdicts.load() if v.code != verdicts.CALLS}
    intro = para("Each franchise's squad as the auction ended: what it spent, what is left, and who it "
                 "bought, dearest first. The retained players, trades included, fold away below.")
    cards = "".join(squad_card(t, who, by_code.get(t.short)) for t in teams)
    return section("The ten squads", intro + f'<div class="ah-teams">{cards}</div>')


def sales_section(teams: list[hub.FinalTeam], reserve: dict[str, int], sets: dict[str, str], who: Who) -> str:
    buys = sorted(((s, c) for t in teams for s, c in t.bought), key=lambda sc: (-sc[0].lakh, sc[0].name))
    rows = []
    for i, (s, c) in enumerate(buys, 1):
        r = reserve.get(s.person_id or "")
        rows.append(
            f'<tr><td>{i}</td><td>{who.name(c, s.name)}</td>'
            f'<td><span class="ah-sale-to">{crest_chip(s.team, 18)}{esc(s.team)}</span></td>'
            f'<td class="n">{money(s.lakh)}</td><td class="n">{money(r) if r else "–"}</td>'
            f'<td class="n">{esc(times_reserve(s, reserve).replace(" reserve", "")) if r else "late"}</td>'
            f'<td>{esc(sets.get(s.person_id or "", ""))}</td></tr>')
    table = ('<div class="hx-scroll"><table class="hx-table ah-sales"><thead><tr><th>#</th><th>Player</th>'
             '<th>Team</th><th class="n">Price</th><th class="n">Reserve</th><th class="n">×</th>'
             f'<th>Set</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')
    intro = para(f"All {plural(len(buys), 'sale')}, dearest first, each beside the reserve price the BCCI listed.")
    return section("Every sale", intro + table)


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
            'trades. Nothing on this page rates a player.</p>\n')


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
    body = (hero(sales, unsold, len(withdrawn)) + verdicts.hub_section() + top_section(teams, reserve, who)
            + squads_section(teams, who) + sales_section(teams, reserve, sets, who)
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
