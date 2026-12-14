"""Predict the Auction, the database half [A379]. Rules live in `game/predict.py`.

Scores are never stored: the board is worked out from the cards and the loaded results
each time it is read, so correcting a result re-scores every card (A19).
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from functools import lru_cache

from game import auction as au
from game import predict as pr
from web import admin as admin_lib
from web import crests


@dataclass(frozen=True)
class Contest:
    lock_at: datetime.datetime
    now: datetime.datetime
    results: pr.Results | None
    results_at: datetime.datetime | None

    @property
    def locked(self) -> bool:
        return self.now >= self.lock_at


class PredictUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _field() -> tuple[dict[str, pr.Choice], list[dict], list[dict], int]:
    """The official list's players, the ten teams and the places open, from the committed
    2027 preset (A355) -- no database. Cached: the preset never changes inside a process."""
    from tools.snapshot_mini import load_preset
    preset = load_preset()
    if preset is None:
        raise PredictUnavailable("the 2027 auction list is not available here")
    choices: dict[str, pr.Choice] = {}
    rows: list[dict] = []
    for card, base, _capped in preset.lots:
        prof = preset.profiles.get(card.person_id, {})
        choices[card.person_id] = pr.Choice(card.person_id, card.name, base,
                                            card.overseas is True)
        rows.append({"id": card.person_id, "name": card.name, "reserve": base,
                     "overseas": card.overseas is True,
                     "country": prof.get("country", ""),
                     "role": (prof.get("specialism") or "").replace("_", " ").title(),
                     "team_2026": prof.get("team_2026", ""),
                     "set": preset.sets.get(card.person_id, "")})
    names = dict(au.FRANCHISES)
    teams = []
    for t in pr.TEAMS:
        squad = preset.squads.get(t, [])
        overseas = sum(c.overseas is True for c in squad)
        teams.append({"short": t, "name": names[t], "purse": preset.purse[t],
                      "crest": crests.franchise_crest(names[t]),
                      "places": preset.squad_size[t] - len(squad),
                      "overseas_places": preset.overseas_cap[t] - overseas})
    places = sum(t["places"] for t in teams)
    return choices, rows, teams, places


def field():
    return _field()


def contest(conn, contest_id: str = pr.CONTEST) -> Contest:
    r = conn.execute("select lock_at, now(), results, results_at from predict_contests "
                     "where contest_id = %s", (contest_id,)).fetchone()
    if r is None:
        raise PredictUnavailable("no such contest")
    return Contest(r[0], r[1], pr.Results.from_doc(r[2]) if r[2] is not None else None, r[3])


def save(conn, account_id: int, card: dict, contest_id: str = pr.CONTEST) -> bool:
    """Write the account's card, replacing any earlier one. False once the contest has
    locked -- tested against the database's clock in the same statement that writes."""
    from psycopg.types.json import Jsonb
    r = conn.execute(
        "insert into predictions (contest_id, account_id, answers) "
        "select contest_id, %s, %s from predict_contests "
        "where contest_id = %s and now() < lock_at "
        "on conflict (contest_id, account_id) do update "
        "set answers = excluded.answers, updated_at = now() "
        "returning account_id", (account_id, Jsonb(card), contest_id)).fetchone()
    return r is not None


def card_of(conn, account_id: int | None, contest_id: str = pr.CONTEST) -> dict | None:
    if account_id is None:
        return None
    r = conn.execute("select answers from predictions where contest_id = %s "
                     "and account_id = %s", (contest_id, account_id)).fetchone()
    return r[0] if r else None


def entries(conn, contest_id: str = pr.CONTEST) -> list[pr.Entry]:
    """Every card, with who may win: admins never, and a player who already holds a
    Founder Pass has nothing to win (the prize passes on)."""
    rows = conn.execute(
        "select p.account_id, a.username, p.answers, extract(epoch from p.updated_at), "
        "  exists (select 1 from premium_passes f where f.account_id = p.account_id "
        "          and f.kind = 'founder' and f.status = 'approved') "
        "from predictions p join accounts a using (account_id) "
        "where p.contest_id = %s", (contest_id,)).fetchall()
    return [pr.Entry(r[0], r[1], r[2], float(r[3]), admin=admin_lib.is_admin(r[0]),
                     founder=bool(r[4])) for r in rows]


def entry_ids(conn, contest_id: str = pr.CONTEST) -> list[int]:
    return [r[0] for r in conn.execute(
        "select account_id from predictions where contest_id = %s", (contest_id,))]


def counted(conn, contest_id: str = pr.CONTEST) -> int:
    """Entries toward the prize's minimum: everybody but admins."""
    return sum(not admin_lib.is_admin(a) for a in entry_ids(conn, contest_id))


def crowd(conn, contest_id: str = pr.CONTEST) -> dict:
    """The most popular picks, for after the lock: per team, the record and the unsold
    star, each as (player, share of cards)."""
    cards = [r[0] for r in conn.execute(
        "select answers from predictions where contest_id = %s", (contest_id,))]
    n = len(cards)

    def top(values):
        counts: dict = {}
        for v in values:
            counts[v] = counts.get(v, 0) + 1
        if not counts:
            return None
        v, c = max(counts.items(), key=lambda kv: (kv[1], str(kv[0])))
        return {"pick": v, "share": round(100 * c / n)}

    return {"cards": n,
            "biggest": {t: top(c["biggest"][t] for c in cards) for t in pr.TEAMS},
            "record": top(c["record"] for c in cards),
            "band": top(c["band"] for c in cards),
            "unsold": top(c["unsold"] for c in cards),
            "sold": round(sum(c["sold"] for c in cards) / n) if n else None}


def set_lock(conn, at: datetime.datetime, contest_id: str = pr.CONTEST) -> None:
    conn.execute("update predict_contests set lock_at = %s where contest_id = %s",
                 (at, contest_id))


def set_results(conn, res: pr.Results | None, contest_id: str = pr.CONTEST) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("update predict_contests set results = %s, "
                 "results_at = case when %s::jsonb is null then null else now() end "
                 "where contest_id = %s",
                 (Jsonb(res.to_doc()) if res else None,
                  Jsonb(res.to_doc()) if res else None, contest_id))
