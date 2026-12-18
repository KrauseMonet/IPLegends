"""The IPL 2027 auction hub [A324, A326, A391]: the needs model the needs article still reads,
and the page as it stands after the auction.

Band gaps are checked against `game.auction.need` itself -- the rule the mock auction's
computer teams bid on -- rather than against `game.auction_hub`, so the page cannot quietly
describe a market the game does not play. Targets are stated as numbers, never read back
from the code they test (A207's trap).
"""

import json
import pathlib
import re

import pytest
from dataclasses import replace

from etl.feasibility import Card
from game import auction as au
from game import auction_hub as hub
from game.mini2027 import Preset
from tools import build_auction_hub as build
from tools.snapshot_mini import load_preset

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERDICTS = ROOT / "web" / "verdicts"


def card(pid, name, lo, hi, role="batter", overseas=False, keeper=False, bowl=None, style=None, **kw):
    return Card(fs_id=0, person_id=pid, name=name, positions=frozenset(range(lo, hi + 1)),
                role=role, overseas=overseas, keeper_eligible=keeper, bowl=bowl, bowling_style=style, **kw)


def squad_a():
    return [card("a", "Zed Opener", 1, 3), card("b", "Yan Opener", 1, 3, overseas=True),
            card("c", "Xav Keeper", 3, 5, role="keeper", keeper=True),
            card("d", "Wes Quick", 8, 11, role="bowler", bowl=0.1, style="pace"),
            card("e", "Vic Spin", 8, 11, role="bowler", overseas=True, bowl=0.1, style="spin"),
            card("f", "Uli Partime", 1, 3, bowl=0.1, style="spin")]          # a batter who bowls


def tiny_preset():
    pace = [card(f"p{i}", f"Pace {i}", 8, 11, role="bowler", bowl=0.1, style="pace") for i in range(3)]
    return Preset(squads={"CSK": squad_a(), "MI": pace}, purse={"CSK": 1000, "MI": 500},
                  squad_size={"CSK": 25, "MI": 25}, overseas_cap={"CSK": 8, "MI": 8}, lots=[])


def test_targets_are_the_engines_at_25_and_18():
    assert hub.targets(25) == {"top": 6, "middle": 4, "finisher": 6, "tail": 7, "keeper": 3, "bowling": 10}
    assert hub.targets(18) == {"top": 4, "middle": 3, "finisher": 4, "tail": 5, "keeper": 2, "bowling": 7}


def test_a_hand_built_team():
    t = hub.team_view(tiny_preset(), "CSK", "Chennai Super Kings")
    assert (t.size, t.places, t.must_buy, t.overseas, t.overseas_places) == (6, 19, 12, 2, 6)
    assert t.bands == {"top": 3, "middle": 1, "finisher": 0, "tail": 2}
    # a batter who bowls the odd over is a bowling option but not a specialist spinner
    assert (t.keepers, t.bowlers, t.pace, t.spin) == (1, 3, 1, 1)
    assert t.per_place == pytest.approx(1000 / 19)
    assert [c.name for c in t.squad][:3] == ["Uli Partime", "Yan Opener", "Zed Opener"]


def test_style_wants_are_the_league_median_rounded_up():
    class V:
        def __init__(self, pace, spin):
            self.pace, self.spin = pace, spin
    assert hub.style_wants([V(p, s) for p, s in [(5, 2), (6, 3), (7, 4), (8, 4)]]) == {"pace": 7, "spin": 4}


def test_meters_are_the_six_needs_in_order():
    views = {v.short: v for v in hub.teams(tiny_preset())}
    csk, mi = views["CSK"], views["MI"]
    assert [m.what for m in csk.meters] == ["top", "middle", "finisher", "keeper", "pace", "spin"]
    # league medians over the two squads: pace (1, 3) -> 2, spin (1, 0) -> ceil(0.5) = 1
    assert [(m.have, m.want) for m in csk.meters] == [(3, 6), (1, 4), (0, 6), (1, 3), (1, 2), (1, 1)]
    assert csk.short_of == {"top", "middle", "finisher", "keeper", "pace"}
    assert "spin" in mi.short_of and "pace" not in mi.short_of
    assert [v.short for v in hub.teams(tiny_preset())] == ["CSK", "MI"]      # most money first


@pytest.fixture(scope="module")
def preset():
    p = load_preset()
    if p is None:
        pytest.skip("no mini preset")
    return p


def test_each_real_band_gap_is_one_the_mock_auction_bids_for(preset):
    """A band gap iff `need` raises a plain card of that band for that team."""
    teams = {t.short: t for t in au.make_mini_teams(preset, seed=1)}
    for v in hub.teams(preset):
        team = teams[v.short]
        short = {g.what for g in v.gaps}
        for b, (lo, hi) in zip(hub.BANDS, ((1, 3), (3, 5), (5, 8), (8, 11))):
            plain = card("x", "Plain", lo, hi)
            assert (au.need(team, plain) > 1) == (b in short), (v.short, b)
        for m in v.meters:
            if m.what in hub.BANDS:
                assert (m.have < m.want) == (m.what in short), (v.short, m.what)


def test_every_real_team_is_counted(preset):
    views = hub.teams(preset)
    assert len(views) == 10
    # the broadcast's 66 places and 25 overseas places, plus the place and overseas place
    # Marco Jansen's retirement gave back to Punjab [A347], and Mitchell Marsh's withdrawal to
    # Lucknow [A381]
    assert sum(v.places for v in views) == 68 and sum(v.overseas_places for v in views) == 27
    assert [v.purse for v in views] == sorted((v.purse for v in views), reverse=True)


# ---------------------------------------------------------------- [A391] after the auction

def sold_preset():
    """Two teams with a retained squad each, and three lots on the list."""
    lots = [(card("L1", "Lot Opener", 1, 3), 200, True),
            (card("L2", "Lot Quick", 8, 11, role="bowler", overseas=True, bowl=0.1, style="pace"), 100, True),
            (card("L3", "Lot Unsold", 3, 5), 30, False)]
    return Preset(squads={"CSK": squad_a(), "MI": [card("m1", "Mo Bat", 1, 3)]},
                  purse={"CSK": 1000, "MI": 500}, squad_size={"CSK": 25, "MI": 25},
                  overseas_cap={"CSK": 8, "MI": 8}, lots=lots, salary={"b": 600})


def test_a_final_squad_is_the_retained_less_leavers_plus_buys():
    sales = [hub.Sale("Lot Opener", "CSK", 400, "L1"), hub.Sale("Lot Quick", "CSK", 900, "L2"),
             hub.Sale("Late Man", "MI", 150, None)]
    leavers = [hub.Leaver("b", "CSK", "Yan Opener retired")]
    teams = {t.short: t for t in hub.final_teams(sold_preset(), sales, leavers, {"Late Man": True})}
    csk, mi = teams["CSK"], teams["MI"]
    # Yan Opener (overseas, salary 600) is gone and his salary is back in the purse
    assert csk.start == 1600 and csk.spent == 1300 and csk.remaining == 300
    assert [c.name for c in csk.left_squad] == ["Yan Opener"]
    assert "Yan Opener" not in {c.name for c in csk.kept} and len(csk.kept) == 5
    assert [s.name for s, _c in csk.bought] == ["Lot Quick", "Lot Opener"]          # dearest first
    assert csk.size == 7
    # Vic Spin is the one overseas player left of the two retained; Lot Quick is overseas
    assert csk.overseas == 2
    assert (mi.start, mi.spent, mi.remaining, mi.size, mi.overseas) == (500, 150, 350, 2, 1)
    assert mi.bought[0][1] is None                                                  # no card


def test_a_buy_must_be_on_the_list_or_have_a_passport_given():
    with pytest.raises(ValueError, match="not on the auction list"):
        hub.final_teams(sold_preset(), [hub.Sale("Ghost", "CSK", 30, "nobody")], [])
    with pytest.raises(ValueError, match="no passport"):
        hub.final_teams(sold_preset(), [hub.Sale("Late Man", "MI", 150, None)], [])
    with pytest.raises(ValueError, match="not in its squad"):
        hub.final_teams(sold_preset(), [], [hub.Leaver("m1", "CSK", "wrong team")])


def test_results_read_void_as_a_sale_and_refuse_an_unknown_status():
    rows = [{"name": "A", "team": "RR", "price_lakh": "1500", "status": "void", "person_id": ""},
            {"name": "B", "team": "MI", "price_lakh": "30", "status": "sold", "person_id": "x"},
            {"name": "C", "team": "", "price_lakh": "", "status": "withdrawn", "person_id": "y"}]
    sales, withdrawn = build.read_results(rows)
    assert sales == [hub.Sale("A", "RR", 1500, None), hub.Sale("B", "MI", 30, "x")]
    assert [r["name"] for r in withdrawn] == ["C"]
    with pytest.raises(SystemExit):
        build.read_results([dict(rows[1], status="unsold")])


@pytest.mark.parametrize("lakh,reserve,words", [(2800, 200, "14× reserve"), (1975, 30, "66× reserve"), (520, 200, "2.6× reserve"),
                                                 (30, 30, "at his reserve"), (1500, None, "added to the auction late")])
def test_times_reserve(lakh, reserve, words):
    sale = hub.Sale("P", "MI", lakh, "p" if reserve else None)
    assert build.times_reserve(sale, {"p": reserve} if reserve else {}) == words


@pytest.fixture(scope="module")
def finals(preset):
    sales, _w = build.read_results()
    extra = {n: c != "India" for n, (c, _r) in build.ADDED_LATE.items()}
    return {t.short: t for t in hub.final_teams(preset, sales, build.LEAVERS, extra)}


def test_the_sales_add_up_to_what_was_reported(finals):
    """68 players for ₹223.25 cr, Nahid Rana included [A390: void for Predict scoring only]."""
    buys = [s for t in finals.values() for s, _c in t.bought]
    assert len(buys) == 68 and sum(s.lakh for s in buys) == 22325
    top = max(buys, key=lambda s: s.lakh)
    assert (top.name, top.team, top.lakh) == ("Matheesha Pathirana", "MI", 2800)


CR = r"₹([\d.]+) (cr|lakh)"
WORDS = {"three": 3, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}


def lakh(num: str, unit: str) -> int:
    return round(float(num) * (100 if unit == "cr" else 1))


def test_every_team_agrees_with_its_verdict_pages_money_line(finals):
    """An external check: each verdict's money line was written by hand from outside reports,
    so a sale missing from the results file, or a refund not given back, shows here."""
    seen = 0
    for md in sorted(VERDICTS.glob("*.md")):
        line = next((l for l in md.read_text().splitlines() if l.startswith("**Grade")), None)
        if line is None:
            continue
        m = re.search(rf"Spent {CR} of {CR} on (\w+) players.*· {CR} left", line)
        assert m, md.name
        t = finals[md.stem.upper()]
        assert t.spent == lakh(m[1], m[2]), md.name
        assert t.start == lakh(m[3], m[4]), md.name
        assert len(t.bought) == WORDS[m[5]], md.name
        assert t.remaining == lakh(m[6], m[7]), md.name
        seen += 1
    assert seen == 10


def test_no_squad_breaks_the_squad_rules(finals, preset):
    for t in finals.values():
        assert 18 <= t.size <= preset.squad_size[t.short], t.short
        assert t.overseas <= preset.overseas_cap[t.short], t.short
        assert t.remaining >= 0, t.short


def test_livingstone_left_chennai_and_his_salary_went_back(finals, preset):
    csk = finals["CSK"]
    assert "Liam Livingstone" in {c.name for c in csk.left_squad}
    assert "Liam Livingstone" not in {c.name for c in csk.kept}
    assert csk.start == preset.purse["CSK"] + 600


@pytest.fixture(scope="module")
def built(preset):
    """The page as the builder writes it now: content tests read this rather than the committed
    file, so a broken rule fails them and not only the staleness test below."""
    return build.build()


def test_the_committed_page_is_current(preset):
    assert build.OUT.read_text() == build.build(), "run uv run python -m tools.build_auction_hub"


def test_the_page_names_every_sale_and_every_unsold_player(preset, finals, built):
    text = built
    sold = {c.person_id for t in finals.values() for _s, c in t.bought if c}
    _sales, withdrawn = build.read_results()
    out = {r["person_id"] for r in withdrawn}
    for t in finals.values():
        for s, c in t.bought:
            assert build.esc(c.name if c else s.name) in text, s.name
    unsold = [c for c, _b, _cap in preset.lots if c.person_id not in sold | out]
    for c in unsold:
        assert build.esc(c.name) in text, c.name
    assert len(unsold) + len(sold) + len(out) == len(preset.lots) == 280
    assert f"{len(unsold)} players on the list of 3 December found no buyer" in text
    for r in withdrawn:                    # listed once, as withdrawn, never also as unsold
        assert text.count(f">{build.esc(r['name'])}<") == 1, r["name"]
    assert text.count('<tr class="ah-sale">') == 68          # the every-sale table [A392: folded]
    assert text.count('class="ah-buy ') == build.TOP_BUYS
    assert text.count('class="ah-team ') == 10


def test_nothing_from_before_the_auction_is_left(built):
    text = built
    for gone in ("data-day=", "ah-meters", "Released, and where they fit", "auction_hub.js",
                 "ah-reg-row", "Entries close", "what-each-team-needs#", "Trades so far",
                 "/ipl-auction-2027/predict", "ah-date"):          # [A392] the dead button, the date box
        assert gone not in text, gone
    assert not (ROOT / "web" / "static" / "auction_hub.js").exists()


def test_every_squad_links_its_own_verdict(built):
    text = built
    links = re.findall(r'class="ah-analysis" href="/ipl-auction-2027/([a-z]+)"', text)
    assert sorted(links) == sorted(s.lower() for s, _n in au.FRANCHISES)
    for slug in links:
        assert (ROOT / "web" / "static" / "ipl-auction-2027" / f"{slug}.html").exists(), slug


def test_the_page_rates_nobody(built):
    text = built
    article = text[text.index("<article"):text.rindex("</article>")].lower()
    note = "nothing on this page rates a player"
    assert note in article
    article = article[:article.index(note)]
    assert not re.search(r"\brat(ing|ings|ed)\b", article)     # "accelerated" is not a rating


@pytest.mark.parametrize("lakh_,words", [(4745, "₹47.45 cr"), (875, "₹8.75 cr"), (3950, "₹39.5 cr"),
                                         (2000, "₹20 cr"), (75, "₹75 lakh"), (30, "₹30 lakh")])
def test_money(lakh_, words):
    assert build.money(lakh_) == words


def test_the_hub_is_routed_linked_and_in_the_sitemap():
    vercel = json.loads((ROOT / "vercel.json").read_text())
    assert any(r.get("src") == "/ipl-auction-2027" and r["dest"] == "/web/static/ipl-auction-2027.html"
               for r in vercel["routes"])
    from web.app import app
    assert "/ipl-auction-2027" in {getattr(r, "path", None) for r in app.routes}
    assert "https://fineleg.app/ipl-auction-2027<" in (ROOT / "web" / "static" / "sitemap.xml").read_text()
    for page in ("index.html", "auction.html"):
        assert 'href="/ipl-auction-2027"' in (ROOT / "web" / "static" / page).read_text()


# ---------------------------------------------------------------- [A392] the facelift

def hist(year, name, price, currency="inr_lakh", checked=""):
    return {"year": str(year), "name": name, "team": "T", "price": str(price),
            "currency": currency, "price_checked": checked}


def test_past_minis_read_the_corrected_price_and_strip_wikipedias_titles():
    rows = [hist(2024, "A (cricketer)", 100), hist(2024, "B (cricketer, born 1990)", 50, checked="300"), hist(2023, "C", 10)]
    (p,) = hub.past_minis(rows, years=(2024,))
    assert (p.sold, p.lakh, p.top_name, p.top_lakh) == (2, 400, "B", 300)
    with pytest.raises(ValueError, match="no sales"):
        hub.past_minis(rows, years=(2019,))
    with pytest.raises(ValueError, match="lakh"):
        hub.past_minis([hist(2019, "D", 5, currency="usd")], years=(2019,))


def test_the_real_mini_auctions_match_the_ipls_own_totals():
    """Stated by hand from the IPL's reported totals, never read back from the file (A207)."""
    rows = build.read_override(build.HISTORY)
    got = {p.year: (p.sold, p.lakh, p.top_name, p.top_lakh) for p in hub.past_minis(rows)}
    assert got[2026] == (77, 21545, "Cameron Green", 2520)
    assert got[2024] == (72, 23045, "Mitchell Starc", 2475)
    assert got[2023] == (80, 16700, "Sam Curran", 1850)
    assert got[2021] == (57, 14530, "Chris Morris", 1625)
    assert set(got) == {2019, 2020, 2021, 2023, 2024, 2026}       # no mega auction


def test_the_record_line_needs_both_eras_beaten():
    rows = [hist(2025, "Old Mark", 2700), hist(2011, "Dollar Man", 2400, currency="usd_thousand")]
    assert "highest price ever" in build.record_line(hub.Sale("New", "MI", 2800, "x"), rows)
    assert "Old Mark" in build.record_line(hub.Sale("New", "MI", 2800, "x"), rows)
    assert build.record_line(hub.Sale("New", "MI", 2700, "x"), rows) == ""        # a tie is no record
    # $2.4m is ₹24 cr at a generous ₹100 to the dollar, so ₹23 cr cannot claim a record either
    assert build.record_line(hub.Sale("New", "MI", 2300, "x"), [hist(2015, "R", 100), hist(2011, "Dollar Man", 2400, "usd_thousand")]) == ""


def test_the_real_record_is_pathiranas_over_pants(built):
    assert "Matheesha Pathirana went to Mumbai Indians for ₹28 cr, the highest price ever paid" in built
    assert "Rishabh Pant's ₹27 cr to Lucknow Super Giants in 2025" in built


def test_new_to_the_ipl_agrees_with_the_bccis_own_ipl_caps(finals, preset):
    """An external check: the builder reads the archive (compare.json); the BCCI's list
    carries each player's IPL caps. A buy is new to the IPL in one iff in the other."""
    who = build.Who()
    n = 0
    for t in finals.values():
        for s, c in t.bought:
            caps = preset.profiles.get(c.person_id, {}).get("ipl") if c else 0
            assert build.new_to_ipl(s, c, who) == (not caps), s.name
            n += build.new_to_ipl(s, c, who)
    assert n == 39


def test_where_the_money_went_adds_up(finals, built):
    buys = [(t, s) for t in finals.values() for s, _c in t.bought]
    os_l = sum(s.lakh for t, s in buys if s.name in t.overseas_sales)
    assert sum(len(t.overseas_sales) for t in finals.values()) == sum(t.overseas_bought for t in finals.values()) == 21
    assert os_l == 13355
    assert "60%</b><span>to 21 overseas players · ₹133.55 cr" in built
    assert "56%</b><span>to 39 players new to the IPL · ₹125.85 cr" in built
    assert "Siddharth Joon: price over reserve" in built


def test_a_squad_card_shows_three_buys_and_folds_the_rest(built):
    for card in re.findall(r'<article class="ah-team .*?</article>', built):
        shown = card.split('<details', 1)[0].count("<li>")
        bought = int(re.search(r"Bought · (\d+)", card)[1])
        assert shown == min(bought, build.CARD_BUYS)
        if bought > build.CARD_BUYS:
            assert f"{bought - build.CARD_BUYS} more buy" in card
        else:
            assert "more buy" not in card


def test_the_sales_table_is_folded_and_the_jump_bar_reaches_every_squad(built):
    assert '<details class="ah-set ah-all-sales">' in built
    sales = built[built.index('<details class="ah-set ah-all-sales">'):]
    assert sales.count('<tr class="ah-sale">') == 68
    jump = built[built.index('class="ah-jump"'):built.index('class="ah-teams"')]
    assert sorted(re.findall(r'href="#([a-z]+)"', jump)) == sorted(s.lower() for s, _n in au.FRANCHISES)


@pytest.mark.parametrize("role,want", [("bowler", "3 wkts, econ 6.00"), ("batter", "40 runs, SR 160"),
                                       ("allrounder", "40 runs, SR 160; 3 wkts, econ 6.00")])
def test_a_newcomers_line_is_in_his_own_discipline(role, want):
    row = {"label": "SMAT", "season": "2026-27", "runs": 40, "balls": 25, "wkts": 3, "bowled": 24, "conceded": 24}
    c = card("z", "Z", 1, 3, role=role)
    assert build.line_of(c, {"z": [row]}) == f"SMAT 2026-27: {want}"
    assert build.line_of(c, {}) == ""
    # a bowler who never bowled in that competition still shows the batting he did
    assert build.line_of(card("y", "Y", 8, 11, role="bowler"), {"y": [dict(row, bowled=0)]}) == "SMAT 2026-27: 40 runs, SR 160"
