"""The 2027 mini auction's starting point: projected 2027 cards, the retained squads, what
each team has left, and the list of players going under the hammer.

Pure: everything here is a function of the deck and the override files' rows, so the
snapshot tool can freeze it and a test can build it from hand-made rows.

**The 2027 card [A296/A297].** No season 2027 exists to rate, so a card is a PROJECTION,
and the projection was backtested before it was chosen (2,533 player-seasons, each
predicted from earlier seasons only): the last season alone predicts a season's card WORSE
than the league mean (MSE 36.2 against 30.6); a volume-weighted mean with each earlier
season worth 0.7 of the next, shrunk by 600 pseudo-balls toward the mean, does best (25.3).
The engine's halves were backtested the same way (decay 0.5-0.85 and ~300 pseudo-balls
best; the prior is 0, since they are season-centred). An honest projection COMPRESSES --
the spread of projected cards is about a third of a real season's -- so the number SHOWN
on the card is stretched back to a real season's spread, rank for rank and gap for gap
(a linear map, A44's argument against percentiles), while the engine plays the projection
itself. Ratified by the user, 2026-11-17.

**Newcomers.** A player with no IPL record has nothing to project. He is carded at the
POOLED level of real IPL debut seasons for his role and passport -- A48's rule (an unrated
player plays at his group's pooled level, never at a fabricated individual one) -- and
nothing about him is invented. Cross-league ratings are a later phase.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date

from etl.batting_roles import MIN_INNINGS_FOR_ROLE, band_totals, dominant_band
from etl.feasibility import BATTING_ROLE_SLOTS, Card, Deck

DECAY_DISPLAY, K_DISPLAY = 0.7, 600      # the backtest's best rule for the card
DECAY_HALF, K_HALF = 0.7, 300            # and for the engine's halves
AUCTION_DAY = date(2026, 12, 16)
SEASON = 2027
DISPLAY_FLOOR, DISPLAY_CAP = 72, 99      # A267's scale
FIRST_SEASON = 2008
SPLIT_MIN = 20                           # pooled debut levels split by passport only above this

STATUSES = ("played", "unsold", "new", "idle")

LIST_ROLE = {"Batter": "batter", "Bowler": "bowler", "All-Rounder": "allrounder",
             "Wicketkeeper": "keeper"}
# [A356] the official list's 'Specialism'
SPECIALISM = {"BATTER": "batter", "BOWLER": "bowler", "ALL-ROUNDER": "allrounder",
              "WICKETKEEPER": "keeper"}
SPIN_WORDS = ("spin", "orthodox", "chinaman", "wrist")


def bowling_style_of(text: str) -> str | None:
    """'RIGHT ARM Off Spin' -> spin, 'LEFT ARM Fast Medium' -> pace, blank -> None (A23)."""
    t = (text or "").lower()
    if any(w in t for w in SPIN_WORDS):
        return "spin"
    if "fast" in t or "medium" in t:
        return "pace"
    return None


def link_id(link: dict) -> str:
    """[A356] A Cricsheet link's id as decided: a hand's `cricsheet_checked` wins (`none`
    removes it), and a `name only` link counts only once a hand has confirmed it -- its one
    key is a name, and a name alone never links a player (CLAUDE.md)."""
    hand = (link.get("cricsheet_checked") or "").strip()
    if hand == "none":
        return ""
    if hand:
        return hand
    return "" if link.get("how") == "name only" else (link.get("cricsheet_id") or "")


def _n(row: dict, key: str) -> int:
    return int(row.get(key) or 0)


def stat_words(row: dict) -> str:
    """[A356] One competition's figures as a fan reads them, with no rating: 'SMAT 2026-27:
    6 matches, 214 runs at a strike rate of 148 (HS 71), 3 wickets at 7.90 an over'."""
    m, balls, bowled = _n(row, "matches"), _n(row, "balls"), _n(row, "balls_bowled")
    parts = [f"{m} match{'es' if m != 1 else ''}"]
    if balls:
        runs = _n(row, "runs")
        bat = f"{runs} run{'s' if runs != 1 else ''} at a strike rate of {100 * runs / balls:.0f}"
        if _n(row, "high") >= 50:
            bat += f" (HS {row['high']}{'*' if row.get('high_not_out') else ''})"
        parts.append(bat)
    if bowled >= 6:
        w = _n(row, "wickets")
        bowl = f"{w} wicket{'s' if w != 1 else ''} at {6 * _n(row, 'conceded') / bowled:.2f} an over"
        if w >= 3 and row.get("best"):
            bowl += f" (best {row['best']})"
        parts.append(bowl)
    label = "T20I career" if row.get("season") == "career" else f"{row['label']} {row['season']}"
    return f"{label}: {', '.join(parts)}."


def figure_order(rows: list[dict]) -> list[dict]:
    """[A359] IPL 2026 first, then SMAT, then the leagues latest first, then the T20I career."""
    ipl = [r for r in rows if r["comp"] == "ipl"]
    smat = [r for r in rows if r["comp"] == "sma"]
    leagues = sorted((r for r in rows if r["comp"] not in ("ipl", "sma", "t20i")),
                     key=lambda r: r.get("last", ""), reverse=True)
    t20i = [r for r in rows if r["comp"] == "t20i"]
    return ipl + smat + leagues + t20i


def stats_lines(rows: list[dict]) -> list[str]:
    """SMAT first, then the leagues latest first, then the T20I career. An IPL 2026 row is
    never written into a note: a player who played that season is shown it on his card."""
    return [stat_words(r) for r in figure_order(rows) if r["comp"] != "ipl"]


def figure_row(row: dict) -> dict:
    """[A359] One competition's figures as numbers, for the lot card's table: counts only,
    no rate and no rating -- the page works out strike rate and economy from them."""
    best = row.get("best") or ""
    return {"comp": row["comp"], "label": row["label"], "season": row["season"],
            "team": row.get("team", ""), "m": _n(row, "matches"), "inn": _n(row, "innings"),
            "runs": _n(row, "runs"), "balls": _n(row, "balls"), "outs": _n(row, "outs"),
            "hs": _n(row, "high"), "hs_no": bool(row.get("high_not_out")),
            "fifties": _n(row, "fifties"), "hundreds": _n(row, "hundreds"),
            "wkts": _n(row, "wickets"), "bowled": _n(row, "balls_bowled"),
            "conceded": _n(row, "conceded"), "best": best}


def profile_of(row: dict) -> dict:
    """[A359] What the official list says of a player, for the lot card: nothing derived."""
    def caps(key):
        v = (row.get(key) or "").strip()
        return int(v) if v.isdigit() else 0
    return {"country": row["country"], "state": row.get("state", ""),
            "batting": row.get("batting", ""), "bowling": row.get("bowling", ""),
            "specialism": row.get("specialism", ""), "team_2026": row.get("team_2026", ""),
            "test": caps("test_caps"), "odi": caps("odi_caps"), "t20i": caps("t20i_caps"),
            "ipl": caps("ipl_caps"), "capped": row.get("status", "")}


def history(deck: Deck) -> dict[str, dict[int, Card]]:
    """person -> year -> his card; the larger-volume card where a season has two."""
    out: dict[str, dict[int, Card]] = defaultdict(dict)
    for fs in sorted(deck.cards_by_fs):
        for c in deck.cards_by_fs[fs]:
            old = out[c.person_id].get(c.season_year)
            if old is None or _volume(c) > _volume(old):
                out[c.person_id][c.season_year] = c
    return out


def _volume(c: Card) -> int:
    return (c.bat_balls or 0) + (c.bowl_balls or 0)


def deck_mean(deck: Deck) -> float:
    shown = [c.display for cs in deck.cards_by_fs.values() for c in cs if c.display is not None]
    return sum(shown) / len(shown)


def project_display(hist: dict[int, Card], mean: float) -> float:
    num = den = 0.0
    for y, c in hist.items():
        if c.display is None:
            continue
        w = DECAY_DISPLAY ** (SEASON - 1 - y) * (_volume(c) + 1)
        num += w * c.display
        den += w
    return (num + K_DISPLAY * mean) / (den + K_DISPLAY)


def project_half(hist: dict[int, Card], value: str, balls: str, log: bool = False) -> float | None:
    """A volume-weighted, decayed mean of one engine half, shrunk toward 0 (season-centred)
    -- or toward a multiplier of 1 on the log scale. None if he never had the discipline."""
    num = den = 0.0
    for y, c in hist.items():
        v = getattr(c, value)
        if v is None or not getattr(c, balls):
            continue
        w = DECAY_HALF ** (SEASON - 1 - y) * getattr(c, balls)
        num += w * (math.log(v) if log else v)
        den += w
    if den == 0:
        return None
    mean = num / (den + K_HALF)
    return math.exp(mean) if log else mean


def stretch(raw: dict[str, float], ref_mean: float, ref_sd: float,
            extra: dict[str, float] | None = None) -> dict[str, int]:
    """The projected cards mapped linearly onto a real season's mean and spread, kept to the
    72-99 scale. Rank and every gap survive in proportion.

    [A346] `extra` players go through the SAME line, fitted on `raw` alone, so adding the
    released players a room may re-sign moves no existing card."""
    vals = list(raw.values())
    mu, sd = statistics.fmean(vals), statistics.pstdev(vals) or 1.0
    return {k: max(DISPLAY_FLOOR, min(DISPLAY_CAP, round(ref_mean + (v - mu) * ref_sd / sd)))
            for k, v in {**(extra or {}), **raw}.items()}


def projected_card(hist: dict[int, Card], display: int, franchise: str | None) -> Card:
    """His latest card, carrying the projected engine halves and the stretched display. Where
    he bats, his role, passport, keeping and style come from the latest season."""
    last = hist[max(hist)]
    halves = dict(
        bat_scoring=project_half(hist, "bat_scoring", "bat_balls"),
        bat_dismissal=project_half(hist, "bat_dismissal", "bat_balls", log=True),
        bowl_scoring=project_half(hist, "bowl_scoring", "bowl_balls"),
        bowl_dismissal=project_half(hist, "bowl_dismissal", "bowl_balls", log=True),
        bat=project_half(hist, "bat", "bat_balls"),
        bowl=project_half(hist, "bowl", "bowl_balls"),
    )
    # A discipline he had last season stays; one he never had stays None.
    for half in ("bat", "bowl"):
        if getattr(last, half) is None:
            halves[half] = None
            halves[f"{half}_scoring"] = halves[f"{half}_dismissal"] = None
    # The box score (runs, balls, wickets) stays his last real season's, which is what the
    # card shows beside the projection; nothing is made up for 2027.
    return replace(last, display=display, season_year=SEASON, franchise=franchise, **halves)


# ---------------------------------------------------------------- newcomers

@dataclass(frozen=True)
class Pooled:
    display: int
    positions: frozenset[int]
    bat: float | None
    bowl: float | None
    bat_scoring: float | None
    bat_dismissal: float | None
    bowl_scoring: float | None
    bowl_dismissal: float | None
    bat_balls: int | None
    bowl_balls: int | None
    n: int


def pooled_debuts(deck: Deck, weaker_half: bool = False) -> dict[tuple[str, bool | None], Pooled]:
    """The pooled level of real IPL debut seasons, by role and -- where each side has at
    least SPLIT_MIN debuts -- by passport (key overseas True/False), else pooled (None).

    `weaker_half` pools only the lower half of each group by card. Real debut seasons are
    players a team WANTED and played; last year's unsold players with no IPL record are
    the ones nobody did, so they are carded at the weaker half -- a declared rule, since
    the archive cannot say how good a player who never played is."""
    groups: dict[tuple[str, bool | None], list[Card]] = defaultdict(list)
    for hist in history(deck).values():
        first = hist[min(hist)]
        if first.season_year == FIRST_SEASON:
            continue          # the founding season's "debuts" were established players
        groups[(first.role, first.overseas)].append(first)
        groups[(first.role, None)].append(first)
    out = {}
    for key, cards in groups.items():
        if weaker_half:
            cards = sorted(cards, key=lambda c: (c.display, c.person_id))[:max(1, len(cards) // 2)]
        out[key] = _pool(cards)
    return out


def _pool(cards: list[Card]) -> Pooled:
    def wmean(value, balls, log=False):
        pairs = [(getattr(c, value), getattr(c, balls)) for c in cards
                 if getattr(c, value) is not None and getattr(c, balls)]
        if len(pairs) * 2 < len(cards):        # most of the group never had it
            return None
        tot = sum(b for _, b in pairs)
        m = sum((math.log(v) if log else v) * b for v, b in pairs) / tot
        return math.exp(m) if log else m

    positions = Counter(c.positions for c in cards).most_common(1)[0][0]
    bat = wmean("bat", "bat_balls")
    bowl = wmean("bowl", "bowl_balls")
    return Pooled(
        display=round(statistics.fmean(c.display for c in cards)), positions=positions,
        bat=bat, bowl=bowl,
        bat_scoring=wmean("bat_scoring", "bat_balls") if bat is not None else None,
        bat_dismissal=wmean("bat_dismissal", "bat_balls", log=True) if bat is not None else None,
        bowl_scoring=wmean("bowl_scoring", "bowl_balls") if bowl is not None else None,
        bowl_dismissal=wmean("bowl_dismissal", "bowl_balls", log=True) if bowl is not None else None,
        bat_balls=round(statistics.median(c.bat_balls or 0 for c in cards)) if bat is not None else None,
        bowl_balls=round(statistics.median(c.bowl_balls or 0 for c in cards)) if bowl is not None else None,
        n=len(cards))


def pooled_for(pools: dict, role: str, overseas: bool) -> Pooled:
    split = pools.get((role, overseas))
    return split if split is not None and split.n >= SPLIT_MIN else pools[(role, None)]


def newcomer_card(person_id: str, name: str, role: str, overseas: bool, pools: dict,
                  franchise: str | None = None) -> Card:
    p = pooled_for(pools, role, overseas)
    return Card(fs_id=-1, person_id=person_id, name=name, bat=p.bat, bowl=p.bowl,
                role=role, keeper_eligible=role == "keeper", season_year=SEASON,
                franchise=franchise, overseas=overseas, bowling_style=None, display=p.display,
                positions=p.positions,
                bat_scoring=p.bat_scoring, bat_dismissal=p.bat_dismissal,
                bowl_scoring=p.bowl_scoring, bowl_dismissal=p.bowl_dismissal)


# ---------------------------------------------------------------- the preset

@dataclass
class Preset:
    squads: dict[str, list[Card]]          # retained, per team short code
    purse: dict[str, int]                  # lakh left
    squad_size: dict[str, int]             # retained + places left (25 at most)
    overseas_cap: dict[str, int]           # retained overseas + overseas places left (8 at most)
    lots: list[tuple[Card, int, bool]]     # (card, base price in lakh, capped) in list order
    ages: dict[str, float] = field(default_factory=dict)   # person -> age on auction day
    debutants: frozenset[str] = frozenset()                # no IPL record
    notes: dict[str, str] = field(default_factory=dict)    # person -> a line about him, no rating
    # person -> where he stands going in, shown in place of a rating [A298]: 'played' (an
    # IPL season in 2026, whose figures are shown), 'unsold' (unsold at the 2026 auction),
    # 'new' (added to this year's list) or 'idle' (in a 2026 squad without playing)
    status: dict[str, str] = field(default_factory=dict)
    # [A346] person -> salary in lakh, for every retained player: what releasing him would
    # put back in his team's purse
    salary: dict[str, int] = field(default_factory=dict)
    # [A346] team -> the players it released after 2026, each with his 2026 salary: who a
    # person in a Pro mini room may re-sign before the auction
    released: dict[str, list[tuple[Card, int]]] = field(default_factory=dict)
    # [A348] retained players who are capped: where a released one goes in the catalogue
    capped: frozenset[str] = frozenset()
    # [A356] person -> the official set he is called in (BA1, UAL3 ...): the catalogue keeps
    # the BCCI's sets and order. Empty for a list of our own, which cuts its own sets.
    sets: dict[str, str] = field(default_factory=dict)
    # [A359] person -> what the official list says of him (country, hands, caps, 2026 club),
    # and his figures as numbers, IPL 2026 first: the lot card's facts. Official lots only.
    profiles: dict[str, dict] = field(default_factory=dict)
    figures: dict[str, list[dict]] = field(default_factory=dict)


def on_list(row: dict) -> bool:
    """[A381] Whether a row of the OFFICIAL list still goes under the hammer: not if the
    player has withdrawn since the list came out (its hand `withdrawn` column, which says
    when and why). The row stays in the file, so the list still agrees with the release."""
    return not (row.get("withdrawn") or "").strip()


def listed(row: dict) -> bool:
    """[A299] Whether a list row goes under the hammer: a hand `include` decides (y or n),
    and otherwise the demand balance's generated cut does (`etl.list2027.balance`)."""
    inc = (row.get("include") or "").strip().lower()
    if inc in ("n", "y"):
        return inc == "y"
    return row.get("balance", "") != "out"


def form_words(evidence: str) -> str:
    """[A299] What a list row's evidence can show a player: this season's league or SMAT
    figures. Anything else (an IPL player's 'last card N') is a rating and shows nothing."""
    if evidence.startswith("SMAT") or re.match(r"\d+ m \(", evidence):
        return season_words(evidence)
    return ""


def season_words(evidence: str) -> str:
    """A newcomer's evidence column as a fan reads it [A298]. Its runs-above-par figure is
    dropped: it is a rating by another name, and the mini auction shows none."""
    if not evidence:
        return ""
    if evidence.startswith("a ") and "Mushtaq Ali" in evidence:
        return "Among the leading players of the 2025-26 Syed Mushtaq Ali Trophy."
    parts = [x.strip() for x in evidence.split(";") if "above par" not in x]
    text = "; ".join(parts)
    text = re.sub(r"^(\d+) m \(", lambda m: f"{m.group(1)} match{'es' if m.group(1) != '1' else ''} (", text)
    return f"This season: {text}." if text else ""


def _name_key(name: str) -> str:
    """A name compared on its letters alone, accents dropped."""
    import unicodedata
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "".join(ch for ch in plain if ch.isalpha())


def age_on(birth: str) -> float:
    y, m, d = map(int, birth.split("-"))
    return (AUCTION_DAY - date(y, m, d)).days / 365.25


def newcomer_id(name: str, cricsheet: str = "") -> str:
    """A newcomer's person id: his Cricsheet registry id where known (the same id space as
    every IPL player's), else a name key that cannot collide with a registry id."""
    if cricsheet:
        return cricsheet
    return "new:" + "".join(ch for ch in name.lower() if ch.isalpha())


def parse_positions(text: str) -> dict[int, int]:
    """'1:12 3:4' -> {1: 12, 3: 4}: a player's innings at each batting position."""
    out = {}
    for part in (text or "").split():
        pos, n = part.split(":")
        out[int(pos)] = int(n)
    return out


def band_positions(counts: dict[int, int]) -> frozenset[int] | None:
    """[A302] The batting positions a 2027 card may take, from innings outside the IPL: the
    band A76's rule reads from them (`etl.batting_roles.dominant_band`), at least
    MIN_INNINGS_FOR_ROLE innings or nothing."""
    if sum(counts.values()) < MIN_INNINGS_FOR_ROLE:
        return None
    return BATTING_ROLE_SLOTS[dominant_band(counts)]


# [A303] For the mini auction only: an IPL 2026 season of this many innings or more, short
# of MIN_INNINGS_FOR_ROLE, decides the 2027 band when more than half of them fall in one
# band. A76 sends such a season to the career; this does not, because a 2027 card is
# about last season.
THIN_MIN_INNINGS = 3


def thin_season_positions(counts: dict[int, int]) -> frozenset[int] | None:
    """[A303] The positions a thin IPL 2026 season decides on its own: THIN_MIN_INNINGS up to
    (not including) MIN_INNINGS_FOR_ROLE innings, more than half in one band (positions 3
    and 5 resolved as `band_totals` resolves them). None otherwise."""
    n = sum(counts.values())
    if not THIN_MIN_INNINGS <= n < MIN_INNINGS_FOR_ROLE:
        return None
    band = dominant_band(counts)
    return BATTING_ROLE_SLOTS[band] if 2 * band_totals(counts)[band] > n else None


def build_preset(deck: Deck, retained_rows: list[dict], list_rows: list[dict],
                 purse_rows: list[dict], birth_rows: list[dict], base_price,
                 position_rows: list[dict] = (), released_rows: list[dict] = (), *,
                 link_rows: list[dict] = (), stats_rows: list[dict] = (),
                 unsold_rows: list[dict] = ()) -> Preset:
    """`base_price(card)` is the auction's own tier rule, for a player with no real base.

    [A356] When `list_rows` is the OFFICIAL list (`etl.auction2027`, rows carry `sr`), the
    lots are its 282 players in its own order, each in its official set, at his real reserve
    price, capped as the BCCI lists him; a player with no IPL record takes his role and pace
    or spin from the list and is carded at the FULL debut level (every player on it was
    shortlisted by a franchise, so A297's weaker half for last year's unsold is dropped). A
    player with no IPL 2026 season to show is described by his domestic, league and T20I
    figures (`stats_rows`, `etl.stats2027`), linked through `link_rows`. `unsold_rows` are
    last year's unsold players (our provisional list's 'unsold' rows), for his status.

    [A302] A card's batting band is where the player batted LAST SEASON, IPL 2026, when he
    played it -- his projected card keeps that season's positions, and [A303] a season of
    3-4 innings, more than half in one band, decides it too rather than his career. Otherwise it is where he
    has MOSTLY batted in the other T20 cricket Cricsheet holds (`position_rows`, written by
    `etl.list2027 --positions`), when that is five innings or more; and only failing both,
    his last IPL season's, or a newcomer's pooled role default."""
    elsewhere = {r["key"]: band_positions(parse_positions(r.get("positions", "")))
                 for r in position_rows}
    thin_2026 = {r["key"]: thin_season_positions(parse_positions(r.get("ipl2026", "")))
                 for r in position_rows}
    hist = history(deck)
    mean = deck_mean(deck)
    ref = [c.display for cs in deck.cards_by_fs.values() for c in cs if c.season_year == SEASON - 1]
    ref_mean, ref_sd = statistics.fmean(ref), statistics.pstdev(ref)
    pools = pooled_debuts(deck)
    weaker = pooled_debuts(deck, weaker_half=True)

    def pid_of(row: dict) -> str:
        p = (row.get("person_id_checked") or row.get("person_id") or "").strip()
        return "" if p == "debutant" else p

    with_record = {pid_of(r) for r in retained_rows + list_rows if pid_of(r) in hist}
    also = {pid_of(r) for r in released_rows if pid_of(r) in hist} - with_record
    shown = stretch({p: project_display(hist[p], mean) for p in sorted(with_record)}, ref_mean, ref_sd,
                    {p: project_display(hist[p], mean) for p in sorted(also)})

    notes: dict[str, str] = {}
    status: dict[str, str] = {}

    def card_for(row: dict, franchise: str | None) -> Card:
        """[A298] Nothing written here may carry a rating: the mini auction shows none, so a
        player is described by what he did last season, or why he has nothing to show."""
        pid = pid_of(row)
        source = row.get("source", "")
        if pid in hist:
            h = hist[pid]
            last = h[max(h)]
            card = projected_card(h, shown[pid], franchise)
            where = f"{last.season_year} with {last.franchise}" if last.franchise else str(last.season_year)
            if last.season_year != SEASON - 1 and elsewhere.get(pid):
                card = replace(card, positions=elsewhere[pid])
            if thin_2026.get(pid):                  # only a 2026 player has 2026 innings
                card = replace(card, positions=thin_2026[pid])
            if last.season_year == SEASON - 1:
                status[pid] = "played"
                notes[pid] = f"IPL {where}."
            elif source == "newcomer":         # [A299] back on the list on this season's form
                status[pid] = "new"
                notes[pid] = (f"New to the list this year. Last IPL season: {where}. "
                              + season_words(row.get("evidence", ""))).strip()
            else:
                status[pid] = "unsold" if source == "unsold" else "idle"
                lead = (f"Unsold at the {SEASON - 1} auction." if source == "unsold"
                        else f"In a {SEASON - 1} squad without playing a match.")
                notes[pid] = f"{lead} Last IPL season: {where}. {form_words(row.get('evidence', ''))}".strip()
            return card
        role = LIST_ROLE[(row.get("role_checked") or row.get("role") or "").strip()]
        # chosen for this season's form, or retained by a franchise: the full debut level;
        # last year's unsold with no record: the weaker half
        level = weaker if source == "unsold" else pools
        card = newcomer_card(newcomer_id(row["name"], row.get("cricsheet_id", "")), row["name"], role,
                             row["overseas"] == "yes", level, franchise)
        pid = card.person_id
        if elsewhere.get(pid):
            card = replace(card, positions=elsewhere[pid])
        if source == "newcomer":
            status[pid] = "new"
            notes[pid] = "New to the list this year. " + form_words(row.get("evidence", ""))
        elif source == "unsold":
            status[pid] = "unsold"
            notes[pid] = (f"Unsold at the {SEASON - 1} auction. Yet to play in the IPL. "
                          + form_words(row.get("evidence", ""))).strip()
        else:
            status[pid] = "idle"
            notes[pid] = f"In a {SEASON - 1} squad without playing a match. Yet to play in the IPL."
        return card

    links = {r["sr"]: r for r in link_rows}
    stats_by_sr: dict[str, list[dict]] = defaultdict(list)
    for s in stats_rows:
        stats_by_sr[s["sr"]].append(s)
    unsold_ids = {pid_of(r) for r in unsold_rows if r.get("source") == "unsold"} - {""}
    unsold_names = {_name_key(r["name"]) for r in unsold_rows if r.get("source") == "unsold"}
    profiles: dict[str, dict] = {}
    numbers: dict[str, list[dict]] = {}

    def official_card(row: dict) -> Card:
        """[A356] A player on the official list: his card, status and note."""
        pid = pid_of(row)
        link = links.get(row["sr"], {})
        cs = link_id(link)
        mine = [s for s in stats_by_sr.get(row["sr"], ()) if s["cricsheet_id"] == cs]
        figures = stats_lines(mine)
        other = band_positions(parse_positions(link.get("positions", ""))) if cs else None
        was_unsold = (pid and pid in unsold_ids) or _name_key(row["name"]) in unsold_names
        team = row.get("team_2026", "")
        if pid in hist:
            h = hist[pid]
            last = h[max(h)]
            card = projected_card(h, shown[pid], None)
            where = f"{last.season_year} with {last.franchise}" if last.franchise else str(last.season_year)
            if last.season_year != SEASON - 1 and other:
                card = replace(card, positions=other)
            thin = thin_season_positions(parse_positions(link.get("ipl2026", "")))
            if thin:
                card = replace(card, positions=thin)
            if last.season_year == SEASON - 1:
                status[pid], lead = "played", f"IPL {where}."
                figures = []                        # his 2026 IPL figures are shown instead
            elif team:
                status[pid], lead = "idle", (f"With {team} in {SEASON - 1} without playing a "
                                             f"match. Last IPL season: {where}.")
            elif was_unsold:
                status[pid], lead = "unsold", f"Unsold at the {SEASON - 1} auction. Last IPL season: {where}."
            else:
                status[pid], lead = "new", f"Back in the auction. Last IPL season: {where}."
            if status[pid] != "played" and not figures:
                figures = ["No recent T20 figures outside the IPL."]
        else:
            role = SPECIALISM[row["specialism"]]
            card = replace(newcomer_card(newcomer_id(row["name"], cs), row["name"], role,
                                         row["country"] != "India", pools, None),
                           bowling_style=bowling_style_of(row.get("bowling", "")))
            if other:
                card = replace(card, positions=other)
            pid = card.person_id
            games = _n(row, "ipl_2026")
            if team and games:                      # named in an XI, never batted or bowled (A27)
                status[pid], lead = "idle", (f"Played {games} match{'es' if games != 1 else ''} "
                                             f"for {team} in {SEASON - 1} without batting or bowling.")
            elif team:
                status[pid], lead = "idle", f"With {team} in {SEASON - 1} without playing a match."
            elif was_unsold:
                status[pid], lead = "unsold", f"Unsold at the {SEASON - 1} auction. Yet to play in the IPL."
            else:
                status[pid], lead = "new", "Yet to play in the IPL."
            if not figures:
                figures = (["T20 record elsewhere not yet confirmed."]
                           if link.get("how") == "name only" and not cs
                           else ["No senior T20 figures in the Cricsheet records we hold."])
        notes[pid] = "\n".join([lead, *figures])
        profiles[pid] = profile_of(row)
        numbers[pid] = [figure_row(r) for r in figure_order(mine)]
        return card

    squads: dict[str, list[Card]] = defaultdict(list)
    salary: dict[str, int] = {}
    capped_ids: set[str] = set()
    for r in retained_rows:
        card = card_for(r, r["team"])
        squads[r["short"]].append(card)
        pay = (r.get("salary_checked") or r.get("salary_lakh") or "").strip()
        if pay:
            salary[card.person_id] = int(float(pay))
        if (r.get("capped_checked") or r.get("capped") or "").strip() == "yes":
            capped_ids.add(card.person_id)
    purse, size, cap = {}, {}, {}
    for r in purse_rows:
        s = r["short"]
        purse[s] = int(r["purse_left_lakh"])
        size[s] = len(squads[s]) + int(r["slots"])
        cap[s] = sum(c.overseas is True for c in squads[s]) + int(r["overseas_slots"])
    taken = {c.person_id for cs in squads.values() for c in cs}
    lots = []
    sets: dict[str, str] = {}
    pdf_births: dict[str, str] = {}
    official = bool(list_rows) and "sr" in list_rows[0]
    for r in (sorted(list_rows, key=lambda x: int(x["sr"])) if official else list_rows):
        if official:
            if not on_list(r):
                continue
            card = official_card(r)
            if card.person_id in taken:
                raise ValueError(f"{r['name']} is both retained and on the official list")
            taken.add(card.person_id)
            lots.append((card, int(r["reserve_lakh"]), r["status"] == "Capped"))
            sets[card.person_id] = r["set"]
            pdf_births[card.person_id] = r["birth_date"]
            continue
        if not listed(r):
            continue
        card = card_for(r, None)
        if card.person_id in taken:
            continue
        taken.add(card.person_id)
        base = int(r["base_2026_lakh"]) if r.get("base_2026_lakh") else base_price(card)
        capped = r.get("capped") == "yes"
        lots.append((card, base, capped))
    released = resignable(released_rows, list_rows, taken - {c.person_id for c, _, _ in lots})
    rel_cards: dict[str, list[tuple[Card, int]]] = defaultdict(list)
    for r in released:
        # a player also on the auction list keeps the list's description of him
        before_status, before_notes = dict(status), dict(notes)
        card = card_for(r, r["team"])
        if card.person_id in before_status:
            status[card.person_id] = before_status[card.person_id]
            notes[card.person_id] = before_notes[card.person_id]
        rel_cards[r["short"]].append((card, int(float(r["salary"]))))
    everyone = taken | {c.person_id for cs in rel_cards.values() for c, _ in cs}
    births = {b["person_id"]: b["birth_date"] for b in birth_rows if b.get("birth_date")}
    births.update(pdf_births)                 # [A356] the official list's own date of birth
    ages = {p: round(age_on(births[p]), 2) for p in everyone if p in births}
    debutants = frozenset(p for p in everyone if p not in hist)
    return Preset(dict(squads), purse, size, cap, lots, ages, debutants,
                  {p: t for p, t in notes.items() if p in everyone},
                  {p: t for p, t in status.items() if p in everyone},
                  salary, dict(rel_cards), frozenset(capped_ids), sets, profiles, numbers)


def resignable(released_rows: list[dict], list_rows: list[dict], retained: set[str]) -> list[dict]:
    """[A346] The released players a person may re-sign, as rows `card_for` can read: each
    with his salary, and his role and passport where a hand has checked them. Left out:
    a row a hand marked `include = n` (Aman Rao, who is Aman Rao Perla and was kept), a
    player whose auction-list row a hand took off (Head and Starc opted out of 2027, A325),
    anyone in a 2027 squad after all, and a row with no salary -- never guessed (A23)."""
    off_list = {(r.get("person_id_checked") or r.get("person_id") or "").strip()
                for r in list_rows if (r.get("include") or "").strip().lower() == "n"} - {""}
    out = []
    for r in released_rows:
        pid = (r.get("person_id_checked") or r.get("person_id") or "").strip()
        pay = (r.get("salary_checked") or r.get("salary_lakh") or "").strip()
        if (r.get("include") or "").strip().lower() == "n" or not pay:
            continue
        if pid and (pid in off_list or pid in retained):
            continue
        out.append(dict(r, person_id=pid, salary=pay, source="released",
                        role=(r.get("role_checked") or r.get("role") or "").strip(),
                        overseas=(r.get("overseas_checked") or r.get("overseas") or "").strip()))
    return out
