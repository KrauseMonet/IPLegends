"""Daily puzzle numbers: "Bingo #22", counted from each game's first daily [A339].

A daily puzzle is a pure function of its date (its seed is the date's ordinal), so its number
is just how many days after the game's first daily it falls, plus one. Nothing is stored; a
number cannot drift from the puzzle it names because both come from the same date.

`FIRST` is the day each game's daily first appeared on the site, read from when each game's
routes were first committed and shipped (Common Ground replaced Teammate Chain, A188, so its
count starts at its own first day). Declared, not measured: there is nothing in the archive
that could say it.

Past days are playable from /past-puzzles. A past puzzle is rebuilt from today's puzzle
facts, so a day played before a data refresh may not be exactly the one played then; the
archive page says so.
"""

from __future__ import annotations

import dataclasses
import datetime


@dataclasses.dataclass(frozen=True)
class DailyGame:
    key: str              # as the puzzle tables and boards name it
    name: str
    path: str
    first: datetime.date


GAMES = (
    DailyGame("bingo", "Bingo", "/bingo", datetime.date(2026, 10, 9)),
    DailyGame("guess", "Guess the Player", "/guess", datetime.date(2026, 10, 9)),
    DailyGame("common", "Common Ground", "/common", datetime.date(2026, 10, 10)),
    DailyGame("xi", "Name the XI", "/xi", datetime.date(2026, 10, 9)),
    DailyGame("trio", "Three to Make", "/trio", datetime.date(2026, 10, 13)),
)
FIRST = {g.key: g.first for g in GAMES}


def number(game: str, day: datetime.date) -> int | None:
    """The day's number in this game, or None for a day before its first daily."""
    n = (day - FIRST[game]).days + 1
    return n if n >= 1 else None


def date_words(day: datetime.date) -> str:
    return f"{day.day} {day.strftime('%b %Y')}"


def daily_label(game: str, day: datetime.date) -> str:
    """"#22 · 9 Oct 2026", or just the date for a day before the game began."""
    n = number(game, day)
    return f"#{n} · {date_words(day)}" if n else date_words(day)
