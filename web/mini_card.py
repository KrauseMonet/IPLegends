"""The 2027 mini auction's lot card: who the player is and what he has done [A359].

The mini auction shows no ratings (A298), so the card is built from facts: what the BCCI's
official list says of him (country, hands, caps, his 2026 club) and his figures as counts
(`game.mini2027.figure_row`). Nothing here judges a player.

**The card wears his 2026 IPL club's colours when he had one, and his country's otherwise**
(the user's choice, 2026-12-04). Club colours are A333's hand-picked `web.crests.COLOURS`;
country colours below are picked by hand too, and both go through the same
`colours_for_team`, so a club card's colours are exactly the ones its crest class serves.
"""
from __future__ import annotations

from web.colours import colours_for_team, hex_rgb
from web.crests import COLOURS, _files

# Picked by hand for each team's kit, then nudged apart where two would read alike. Every
# one clears 3:1 against the page's navy (tests/test_mini_card.py).
COUNTRY_COLOURS: dict[str, str] = {
    "India": "#2f7fe0",          # Team India blue
    "Australia": "#f2c230",      # gold
    "England": "#e8455a",        # red
    "South Africa": "#22a85f",   # green
    "West Indies": "#c4416a",    # maroon, lifted to read on navy
    "New Zealand": "#cfd6e0",    # silver fern
    "Afghanistan": "#5aa0ff",    # sky blue
    "Sri Lanka": "#f39a2b",      # the lion's saffron
    "Bangladesh": "#2fbf8f",     # bottle green, lifted
    "USA": "#6f8cf2",            # star blue
    "Ireland": "#3fc46a",        # shamrock
    "Netherlands": "#ff8a1f",    # orange
    "Zimbabwe": "#e0b32e",       # gold
    "Scotland": "#7aa6e8",       # saltire blue
    "UAE": "#3bb58a",            # green
    "Nepal": "#e2524f",          # crimson
}
NEUTRAL = "#8a95a8"              # a country with no colour of its own yet

COUNTRY_CODES: dict[str, str] = {
    "India": "IND", "Australia": "AUS", "England": "ENG", "South Africa": "SA",
    "West Indies": "WI", "New Zealand": "NZ", "Afghanistan": "AFG", "Sri Lanka": "SL",
    "Bangladesh": "BAN", "USA": "USA", "Ireland": "IRE", "Netherlands": "NED",
    "Zimbabwe": "ZIM", "Scotland": "SCO", "UAE": "UAE", "Nepal": "NEP",
}


def tint(profile: dict) -> dict[str, str]:
    """team / deep / ink for the card: the 2026 club's colour, else the country's."""
    club = profile.get("team_2026") or ""
    colour = COLOURS.get(club) or COUNTRY_COLOURS.get(profile.get("country", ""), NEUTRAL)
    return colours_for_team(hex_rgb(colour))


def club_crest(short: str) -> str | None:
    """The 2026 club's crest, by its short code (which is its crest key)."""
    file = _files().get(short) if short else None
    return f"/static/crests/{file}" if file else None


def lot_profile(preset, person_id: str) -> dict | None:
    """Everything the lot card shows of one player, or None for a player not on the
    official list (a released player brought in by a Pro room's pre-auction move)."""
    p = preset.profiles.get(person_id)
    if p is None:
        return None
    club = p.get("team_2026") or ""
    return {**p, "code": COUNTRY_CODES.get(p["country"], p["country"][:3].upper()),
            "age": preset.ages.get(person_id), "status": preset.status.get(person_id),
            "set": preset.sets.get(person_id), "crest": club_crest(club),
            "colours": tint(p), "figures": preset.figures.get(person_id, [])}
