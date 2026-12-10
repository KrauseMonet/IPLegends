# IPL Draft Game — Phase 1 (Data Pipeline)

**This file is the single source of truth. It must not drift behind the code.**

Amendments ratified 2026-07-29 are folded in and marked **[A1]**–**[A12]**. Where an
amendment supersedes the original brief, only the amended text remains.

---

## 0. Working agreement

- Read the whole brief before writing code. Plan first, get approval, then build.
- Small, committed steps. One logical unit per commit.
- **Never fabricate a data value.** If a field cannot be derived from source, leave it
  NULL, log it, and say so. A wrong statistic is worse than a missing one here.
- Write the validation script before declaring a stage done.
- **Do not scrape** ESPNcricinfo, Transfermarkt, Howstat or similar. Terms prohibit it.
- **No LLM or AI API call anywhere in this codebase.** The system is deterministic.
- Ask before making a schema decision not specified here.

---

## 1. What we are building (context, not this phase's scope)

A browser game modelled on 7a0.com.br, rebuilt for the IPL.

The player is dealt **one** random franchise-season at a time (e.g. Deccan Chargers 2009).
They pick a single player from that squad, or spend a reroll. Repeat until they have a
15-man squad against a fixed slot template. They then choose a playing XI respecting the
four-overseas limit, nominate an Impact Player, and simulate a seven-match run (five
league games, qualifier, final). The goal is an unbeaten title.

The simulator is a ball-by-ball model fitted from historical delivery data. No auction,
no purse, no budget. Slots are the only draft constraint.

### 1.1 Draft rules

**Rerolls.** A reroll discards the current squad and deals another.

| Mode | Rerolls |
|---|---|
| Classic (ratings visible) | 3 |
| Memory board (ratings hidden) | 1 |
| Room game | host chooses 1–5 |

Budget is for the whole draft, not per pick.

**Two reroll types.** Random (any franchise-season), or same franchise / different year.
The second must be disabled with a visible reason when the franchise has no other
eligible season.

**[A11] Reroll availability is queried from the data at deal time, never hardcoded.**
The reconnaissance quantifies it from the confirmed mapping:

| Franchise | Seasons | Alternative seasons available |
|---|---|---|
| Kochi Tuskers Kerala | 1 | **0 — reroll type permanently unavailable** |
| Gujarat Lions | 2 | 1 |
| Rising Pune Supergiant | 2 | 1 |
| Pune Warriors | 3 | 2 |

A hardcoded list would rot the moment a season is added. Query it, and grey out the
option with the reason shown.

**[A10] Deck weighting is uniform over franchise-seasons, and is an explicit named
constant in the dealer — not an accident of the query.**

Uniform sampling over the 166 franchise-seasons means Mumbai appears 19 times and Kochi
Tuskers Kerala once, so a player can complete a draft without ever seeing Kochi. **This
is intended: rarity should feel like an event.** But it must be a tunable weight so
playtesting can revisit it.

**Do not weight by franchise.** That would flatten the deck and destroy exactly the
scarcity the design wants.

**Deal-time guarantee.** Only deal a franchise-season containing at least one undrafted
player eligible for a slot the drafter has not filled. Check before serving, re-draw
silently otherwise. With one squad on offer instead of three, a stranded drafter is
likely rather than rare, especially at picks 13–15. Add a free pass that does not consume
a reroll as a safety net.

**Dedupe.** A person may appear in the deck many times at different ratings — Kohli RCB
2016 and Kohli RCB 2022 are distinct entries. A drafted squad may contain any person only
once. Dedupe on `person_id`, not on the franchise-season entry.

**Slot template. [A6 — supersedes the original template. SUPERSEDED IN TURN by A72/A73,
2026-08-02 — see §1.1a below. Kept here, not deleted, because the measurement history
below (A40, A61) is real and the reasoning it establishes — read the guarantee-off number,
not the guarantee-on one; a net that fires constantly is a beam — is still exactly how
§1.1a's own draft-feasibility numbers are read.]**

| Slot | Count |
|---|---|
| Wicketkeeper | 1 |
| Opener (1–2) | 2 |
| Top order (3–4) | 2 |
| **Middle or finisher (5–8)** | **3** |
| Pace bowler | 3 |
| Spin bowler | 2 |
| Open (any) | 2 |

**[A40, closed 2026-07-30] `middle` (5–6) x2 and `finisher` (7–8) x1 were separate slots
and are now one band of three.** The old split is named here so the change is auditable.

Keeper is a **role, orthogonal to batting band** — the keeper slot is filled by any keeper
regardless of where they bat. Batting-band slots apply to specialist batters. Bowlers fill
bowling slots regardless of their batting band, which is why `tail` gets no slot.

Bands are the §6.4 canonical bands. All-rounders may fill either a batting or a bowling
slot, decided by the drafter at pick time.

**[A40, ratified and CLOSED 2026-07-30] The template was provisional pending feasibility;
it is now measured, repaired and settled.** It had been written before coverage was known,
in the same way `k` was chosen before normalisation existed. `uv run python -m
etl.feasibility` plays the draft out; check 12 asserts it.

*What the simulation found, and why the completion rate was the wrong headline.* With the
deal-time guarantee on — which is the game — the draft completed **100% of the time under
every drafter policy**, which reads as "feasible" and is not. Removing the guarantee is the
honest measure, because it asks whether the template stands on its own rather than whether
the net can rescue it. Guarantee-off, the template as written failed **1.7% of rational
drafts and 55.5% of naive ones**, stranding on `finisher` and then `keeper`. **SPEC called
the guarantee a safety net and it was a load-bearing beam.** A guarantee that fires
constantly is also silently collapsing the variety uniform sampling exists to create.

*The repair, ratified: two changes.*

- **`finisher` accepts `middle` too — one `middle-or-finisher` band of three covering
  positions 5–8.** `finisher` alone was servable from **43 of 166 franchise-seasons and 29
  distinct people in nineteen years**; a mandatory slot drawn from 29 people has a nearly
  predetermined pick. Cricket backs the merge — the 5-to-8 order is a continuum, not two
  jobs.
- **`keeper` is treated as resolved by the hand-filled `keepers_by_season.csv`**, not by a
  template change. It is servable from **126 of 166 with 35 people** *while the CSV is
  unfilled*; filling it is the fix. Check 19 remains the gate on that.

*Measured on the real merged template (2,000 drafts per policy, seed 7), not on a simulated
variant:*

| | pre-merge | post-merge |
|---|---|---|
| slot supply | `middle` 150 fs / 102 people + `finisher` 43 / 29 | **`middle_or_finisher` 154 fs / 117 people** |
| rational, guarantee off | 1.7% | **0.0% — 0 of 2,000** |
| naive, guarantee off | 55.5% | 10.7% |
| random, guarantee off | 54.4% | 16.2% |
| guarantee fires, rational | — | **0.0% of drafts, 0.00% of picks** |

**The bottleneck did not move up one position, and that was checked rather than assumed.**
Widening the 5–8 band draws from the `middle` pool, so the concern was that `middle`'s
upstream neighbours would become the new constraint. `opener` (**166 of 166 fs, 108
people**) and `top_order` (**165 of 166, 134**) are numerically *identical* pre- and
post-merge — the merge added supply to the band and took none from anywhere else. The
thinnest slot is now `keeper` at 126 of 166, which is the CSV, not the template.

*The guarantee stays, as the net it was meant to be, under two conditions:*

1. **It must log every time it fires.** A net that silently becomes a beam again is the
   exact failure this exercise found, and the only way to notice is a firing count. The
   feasibility report prints drafts-where-it-fired, picks-where-it-fired and worst-single-
   pick for this reason.
2. **The free-pass fallback stays.** Rerolls 1–3 plus a free pass are unchanged.

*Filed, not closed:* the `finisher` list was dominated by all-rounders (Warne, Ashwin,
Cummins and Jadeja sat in it alongside Dhoni, Karthik, Russell and Bravo). **When A26's
role thresholds are revisited against the §7.7 lists, ask whether retuning the all-rounder
threshold changes 5–8 coverage.** The merge makes this non-urgent; it does not answer it.

**[A8] Interim bowling slots.** Until `etl/overrides/bowling_style.csv` is filled, collapse
the pace (3) and spin (2) slots into a single generic **bowler slot of 5**, so the draft
loop is testable end to end. `bowling_style.csv` ships immediately after the full archive
load, not at the end of the derivation stage.

**Memory board mode.** Hides the rating only. Name, role, nationality and franchise-season
stay visible.

**Room determinism.** Derive each dealt squad from `hash(room_seed, pick_index,
reroll_index)`, not by drawing sequentially from a stream. Identical choices then produce
identical squads, divergence after a reroll is legitimate, and any completed run is
reproducible from the seed alone for leaderboard disputes.

**Phase 1 builds none of that.** This phase is the data pipeline only.

### 1.1a Position eligibility and the final twelve, as actually built [A72/A73, A76]

The slot template above (A6/A40) was built, played, and replaced with something
skill-driven: no slot categories at all. The drafter picks a playing **twelve directly**
— eleven who bat, one Impact Player — one slot at a time, rather than fifteen candidates
followed by a separate arranging phase.

**Eligibility, as of A76, is a single career-based ROLE, not a per-exact-position set.**
A72/A73's mechanism (below, kept for the history) is retired. Every player is exactly one
of `top` (slots 1-3), `middle` (3-5), `finisher` (5-8 since A323, which shares 8 with the
tail; 5-7 before), or `tail` (8-11), decided by
`etl.batting_roles.batting_role` against a four-tier cascade: that SEASON's own position
evidence if it clears `MIN_INNINGS_FOR_ROLE = 5`; else the player's CAREER evidence if
that clears it; else, if `squad_members.role != 'bowler'`, whatever thin evidence exists
at all (a short-career domestic batter is not the same population as a bowler who never
bats, and must not be defaulted the same way — see A76); else `tail`. Within each grain,
the dominant band is the one with the largest AGGREGATE innings total, positions 3 and 5
each allocated to whichever neighbouring band has more unambiguous evidence — not "the
single most-frequent exact position," which is measurably wrong (Rohit Sharma's most
common individual position is 4, yet his top-order innings, split across positions 1 and
2, outweigh it in aggregate). New table, migration 021:
`person_season_batting_positions`, the per-season twin of A72's `person_batting_positions`
below. Samson now reads `top` in his opener seasons and `middle` in his others; Rinku
reads `finisher` every season; Suryavanshi reads `top`; Narine swings between `top` and
`tail` season to season, matching how he actually batted.

**A72/A73's mechanism, superseded but kept for the history.** A position was real
evidence about a player only if he had batted there in at least
`MIN_INNINGS_AT_POSITION = 5` separate career innings, counted career-wide in
`person_batting_positions` (migration 017, derived by `etl.career_positions`, which A76
still uses for its own career-grain evidence). The naive alternative — a career
`MIN`/`MAX` envelope, already stored on `squad_members` — was tried first and measured
wrong: one outlier innings widens an envelope forever (SV Samson came out 1–8, Rinku
Singh 3–8). A player with no qualifying position anywhere, or whose qualifying positions
were *all* already in the lower order, widened to the full `LOWER_ORDER_BAND = (7, 11)`.
Both `MIN_INNINGS_AT_POSITION` and `LOWER_ORDER_BAND` are deleted from the code; A76's
own floor and default tier answer the same two questions differently, as above.

**The final twelve is drafted directly, not arranged afterward.** Every pick names both a
candidate and the slot he occupies (a batting position, or Impact) in one move, **final the
instant it lands** — no bench, no unplace, no rearranging. Squad size and slot count are
therefore the same number, twelve, and the deal-time guarantee's forward check
(`could_still_complete`) reduces to two integer inequalities rather than a bipartite-
matching search: with exactly as many future picks as future open slots, a maximally-
flexible hypothetical future pick can always be matched to *some* remaining slot (Hall's
theorem), so only the keeper and bowling-depth counts can still be unreachable.

**[Amended — the "no rearranging" above is no longer literal, in two places.]** Already-placed
picks may swap or move to an open slot while the draft is in progress (a `Reposition` move,
still bounded by each player's eligibility). And the **daily challenge alone** keeps a
FINISHED twelve rearrangeable until it is played (A157): swaps only, since every slot is
full, kept as one `Arrange` segment that holds the whole order, so rearranging never grows
the state. The solo draft and rooms are unchanged: there, a complete twelve is final.

**Requirements on the final twelve**, unchanged in spirit from the old template: at least
one wicketkeeper, at least five with a bowling rating, at most four known-overseas (A61).
There is no keeper "slot," no pace/spin split, no "open" band — a keeper bats wherever his
own career says he bats, exactly like anyone else.

---

## 2. Stack

- **ETL:** Python 3.11 (pinned via `uv`; do not install Homebrew). `polars`,
  `psycopg[binary]`, `pydantic`. No heavyweight framework.
- **Database:** Neon Postgres. No extension unavailable on managed Postgres.
- **Two endpoints, and the distinction matters.** `DATABASE_URL` is Neon's **pooled**
  endpoint, for the application later. `DIRECT_URL` is **unpooled**, and migrations and
  every bulk load must use it — the pooled endpoint runs PgBouncer in transaction mode,
  which interferes with session-level operations and makes DDL and `COPY FROM STDIN`
  unreliable. `etl.db.direct_url()` rejects a URL containing `-pooler` outright.
- **Bulk loading:** `COPY FROM STDIN`, never row-by-row inserts. This is what makes a
  remote database viable for the delivery table.
- **Migrations:** plain numbered `.sql` files in `migrations/`, applied by `etl/migrate.py`.
  No ORM, no Alembic. Applied migrations are checksummed; editing an applied file is an
  error, write a new one.

```
/migrations        numbered SQL migrations
/etl               ingestion and transform scripts
/etl/overrides     hand-maintained CSVs for data the source lacks
/validation        checks that must pass before a stage is "done"
/data              gitignored, downloaded archives land here
.env.example
SPEC.md
CLAUDE.md          working notes, maintained as we go
CREDITS.md         ODbL attribution
```

---

## 3. Data sources

### 3.1 Cricsheet

Ball-by-ball data for every IPL match, under the Open Database License (ODbL).

**Do not hardcode download URLs from memory.** Fetch `https://cricsheet.org/downloads/`
first, resolve the current links, and log exactly what was resolved. Filenames have
changed before.

We need:
- The IPL ball-by-ball JSON archive (one JSON file per match)
- The people register CSV
- **[A3]** The men's **Test, ODI and T20I** archives, for nationality derivation

ODbL requires attribution — see `CREDITS.md`. Share-alike attaches if we ever publish the
derived database.

**[A9] Scope is 2008–2026, 19 seasons, 1,243 matches, 166 franchise-seasons.**

2026 is complete (74 matches, consistent with the current format) and is in scope.
Excluding it would date the game immediately. Two conditions attached, and **both are now
discharged — A9 is CLOSED (2026-07-30).**

1. **Cricsheet is contributor-driven and recent matches get revised after the fact.**
   The archive SHA256 is recorded in `data/manifest.json`, and the 2026 files had to be
   **re-verified against a fresh download before ratings were finalised**. *Discharged:*
   `ipl_json.zip` was re-fetched from cricsheet.org on 2026-07-30 and is bit-identical to
   the archive every figure in this spec was measured from — SHA256 `841b9829…6ea2a79`,
   5,180,977 bytes. **Verified by re-downloading, not by re-reading the recorded hash**,
   which would only have confirmed the file on disk had not changed locally.
2. If any 2026 playing condition materially changed scoring, within-season normalisation
   (§7.4) absorbs it — but **flag it** if that season's baseline sits far off trend
   rather than letting it pass silently. *Discharged:* 2026's batting baseline is
   **+0.2567** runs/ball against 2025's **+0.2149** and 2024's **+0.1869** — the last step
   in a monotone climb, the same size as the two before it. On trend, so there is nothing
   to flag, and §7.4's centring removes the level either way.

**Closing A9 does not make the archive permanent.** A future re-download that differs is a
reload and a refit, not a discrepancy to reconcile; the hash is what tells the two apart.

### 3.2 Match JSON shape

Parse defensively; older matches carry less detail.

```json
{
  "meta": { "data_version": "1.1.0", "revision": 1 },
  "info": {
    "balls_per_over": 6, "city": "Bangalore", "dates": ["2008-04-18"],
    "event": { "name": "Indian Premier League", "match_number": 1 },
    "match_type": "T20",
    "outcome": { "winner": "Kolkata Knight Riders", "by": { "runs": 140 } },
    "overs": 20, "player_of_match": ["BB McCullum"],
    "players": { "<team name>": ["<player name>", "..."] },
    "registry": { "people": { "<player name>": "<person_id>" } },
    "season": "2007/08", "teams": ["...", "..."],
    "toss": { "winner": "...", "decision": "field" },
    "venue": "M Chinnaswamy Stadium"
  },
  "innings": [{
    "team": "Kolkata Knight Riders",
    "powerplays": [{ "from": 0.1, "to": 5.6, "type": "mandatory" }],
    "overs": [{ "over": 0, "deliveries": [{
      "batter": "SC Ganguly", "bowler": "P Kumar", "non_striker": "BB McCullum",
      "runs": { "batter": 0, "extras": 1, "total": 1 },
      "extras": { "legbyes": 1 },
      "wickets": [{ "player_out": "SC Ganguly", "kind": "caught",
                    "fielders": [{ "name": "..." }] }]
    }]}]
  }]
}
```

---

## 4. Known data traps

Address each explicitly and prove it in validation.

**4.1 Identity.** Never key on name strings. Resolve every name via
`info.registry.people` to a stable person identifier and key everything on that.
Spellings vary across seasons and there are genuine collisions.

**4.2 Season labels.** `info.season` is inconsistent. **Derive `season_year` from match
dates.** Store the raw label for reference only.

**[A12] Three anomalies observed in the archive, all confirmed:**

| Season played | `info.season` says |
|---|---|
| 2008 | `2007/08` |
| **2010** | **`2009/10`** |
| 2020 | `2020/21` |

The 2010 case was not in the original brief and is the reason the field is untrusted
rather than merely special-cased. Note the asymmetry that makes it dangerous: 2009 — the
season actually played in South Africa, where a split label would be forgivable — is
labelled plainly `2009`, while 2010 is not. There is no pattern to exploit.

**4.3 Franchise renames.** `franchise_id` is stable across renames; `display_name` is
era-correct per season.

**Mapping confirmed 2026-07-29 against the archive. 19 team-name strings → 15
franchises → 166 franchise-seasons.** Every merge required was one already authorised;
nothing had to be guessed. Authoritative file: `etl/overrides/franchises.csv`.

| Names over time | Treatment |
|---|---|
| Royal Challengers Bangalore → Royal Challengers Bengaluru | Same franchise |
| Delhi Daredevils → Delhi Capitals | Same franchise |
| Kings XI Punjab → Punjab Kings | Same franchise |
| Rising Pune Supergiants → Rising Pune Supergiant | Same franchise (dropped "s") |
| Deccan Chargers, Sunrisers Hyderabad | **Separate** franchises |
| Gujarat Lions, Gujarat Titans | **Separate** franchises |

Chennai Super Kings and Rajasthan Royals each carry a 2016–17 gap (the suspension), with
Rising Pune Supergiant and Gujarat Lions occupying exactly that window. The data confirms
this independently — it is not a special case in code.

A team-name string absent from the override file is a **hard error**, so a new or renamed
side surfaces immediately rather than being silently split into its own franchise.

**4.4 Super overs.** Appear as additional innings. Exclude from all player statistics.
Flag the match.

**[A18]** 16 matches went to a super over and one of those — Mumbai v Kings XI, 2020 —
went to a **second** one, so it holds six innings. Innings numbering is the position in
the array, which gives that match super-over innings 3, 4, 5 and 6.

Both super overs of that match are flagged by the same `is_super_over` mechanism as any
other — there is no special case for the second one. `innings_no` is the position in the
array, so the match occupies 1 through 6 and the `smallint` column accommodates it.

Ties and super overs coincide exactly: all 16 ties carry an `outcome.eliminator` and
nothing else does. A tie carries **no `winner` key at all**. It is stored as
`result_type = 'tie'` with `winner_fs_id` set to the eliminator and `result_margin` null.
The side that won the match is recorded because it did win; the match is still recorded as
tied. Neither fact is lost and neither is invented.

**`matches.decided_by`** makes that row self-describing, because `result_type = 'tie'` with
a populated `winner_fs_id` otherwise reads as a contradiction. One of `runs`, `wickets`,
`eliminator`, `dls`, or null for a no-result match. No downstream aggregate has to infer
intent.

**D/L is the case that would otherwise hide completely.** `outcome.method` is present on
**23 matches and is always `'D/L'`** — there is no other method in the archive. Those 23
carry an ordinary margin, **13 by runs and 10 by wickets**, so a D/L result is
indistinguishable from a normal win by `result_type` alone. All 23 fall inside the 34
reduced matches, so D/L is a strict subset of reduction and not an independent exclusion
criterion — but it was recorded nowhere before this column existed.

`decided_by` therefore takes **`dls` in preference to the margin type**: the margin type is
already in `result_type`, and this is the only place the D/L involvement survives. Observed
distribution across all 1,243 matches:

| `result_type` | `decided_by` | Matches |
|---|---|---|
| wickets | wickets | 650 |
| runs | runs | 545 |
| tie | eliminator | 16 |
| runs | dls | 13 |
| wickets | dls | 10 |
| no result | *null* | 9 |

Two check constraints hold this shape: a tie must be `decided_by = 'eliminator'`, and a
no-result match must have `decided_by` null.

**4.5 Rain-reduced matches. [A13 — supersedes the original text]**

**`info.overs` is `20` in all 1,243 matches. It is a constant and carries no
information.** The original premise, that it drops for rain-reduced games, is false for
this archive. Do not read scheduled length from it.

A chasing innings states its own length in **`innings.target.overs`**, always — all 1,237
second innings carry one, and 34 carry a value below 20. The **first innings never states
it** and has to be read off what was bowled.

**[A17 — corrects the innings-1 breakdown given in A13]** A13 originally recorded the 34
reduced matches as 15 with innings 1 equal to `target.overs` and 19 with a full first
innings. That is wrong. The true split is **15 equal to target, 12 full at 120, and 7
neither** — innings 1 was itself curtailed at some third length, and that length is
written down nowhere in the file.

An innings stops short of twenty overs for one of three reasons and only two of them say
anything about the schedule. The rule, in order:

| Condition | Scheduled balls |
|---|---|
| Twenty overs bowled | 120 |
| No second innings at all | **null** — abandoned during innings 1, nothing attests to the intent |
| Chase scheduled for a full twenty | 120 — so was this innings; it ended on wickets |
| Shortened match, side all out | **null** — the innings ended on wickets, not on the clock |
| Shortened match, final over incomplete | **null** — rain stopped play mid-over |
| Shortened match, final over complete | 6 × overs bowled |

This resolves to null for exactly **6 innings** in the archive, each logged by name. It is
never guessed. The "chase scheduled for a full twenty" row is what keeps ordinary all-out
innings at 120 rather than mistaking a collapse for a rain curtailment — without it, 44
innings go null instead of 6.

**The 6 are not all inside the 34 reduced matches.** Three are — `1136566`, `1136592`,
`980989`, shortened matches abandoned mid-over. The other three — `1473495`, `1527685`,
`501265` — were abandoned during the first innings with no second innings, so there is no
`target.overs` to mark them reduced and `was_reduced` is **false**. Excluding them from
rating therefore cannot rely on the reduced flag; see the §7.1 fitting filter, which tests
for a known 120 so that a null fails the test by construction.

Note the interaction with §4.5b: the two innings that bowled 119 legal balls are the
5-ball miscounted overs, not curtailments. Counting **overs rather than legal balls** is
what keeps them at 120, so A14 is load-bearing here and not merely cosmetic.

**Scheduled length is stored in BALLS, not overs.** `target.overs` is not always an
integer — one match carries `9.2`, meaning nine overs and two balls. No overs column can
represent that. `deliveries.innings_scheduled_balls` holds 56 for that case.

**4.5b Miscounted overs. [A14]** Cricsheet flags eight overs across the archive where the
umpire miscounted and 5 or 7 legal balls were actually bowled, via `innings
.miscounted_overs`. Take this **from the source flag, never infer it**. Validation
check 3 whitelists them, and §7.1 drops them from the state-model fit — eight overs is
nothing, and it costs less to drop them than to reason about what a 7-ball over does to
the ball-index dimension.

**4.6 Abandoned and no-result matches.** May contain zero or partial innings. Must not
break the parser or skew per-match averages.

**[A12] Matches abandoned without a ball bowled are absent from the archive entirely** —
Cricsheet publishes ball-by-ball data, so no deliveries means no file. Ten interior gaps
across seven seasons: 2008 #47; 2009 #7, #13; 2011 #20; 2012 #32, #34; 2015 #25;
2017 #29; 2024 #63, #66.

Only *interior* gaps are detectable — a match missing from the tail of a schedule is
invisible, since the highest observable number is the highest one present. 2024 is short
three league matches but only two are detectable. Do not close this with a hardcoded
expected-schedule table; it would rot, and a zero-ball match contributes no rows anyway.

This was proved by the contrast case rather than assumed: 2011 match #68 *is* present and
carries `"result": "no result"`, because play did occur before abandonment. So absence
means zero balls, not missing data.

**Missing match numbers per season are recorded in `data/manifest.json`**, keyed to the
archive checksum they were computed from, so a future gap can be attributed to a revised
archive rather than mistaken for a failed download.

**4.7 Delivery numbering.** Wides and no-balls produce extra deliveries within an over.
Preserve the true sequence in `ball_no` and store a `legal_ball` flag so overs bowled
computes correctly.

**[A22] `legal_ball` is NOT the predicate for balls faced.** A no-ball *is* a ball faced —
the batter can and does score off it — but it is not a legal ball. A wide is neither. So:

| quantity | predicate |
|---|---|
| Balls faced, batting strike rate | `extra_wides = 0` |
| Overs bowled, bowling economy denominator | `legal_ball` |
| Runs conceded (A1) | `runs_batter + extra_wides + extra_noballs` |

**[Corrected 2026-07-30 — the earlier figure of 637 was wrong.]** This was found by
check 7, by hand, and nothing else in the suite could have found it. Gayle's 175* came out
at 65 balls against a published 66; the same one-ball gap appeared on Dilshan in the same
innings. Confirmed against three published 2016 season aggregates, where the two predicates
differ unmistakably: Kohli **973 off 640** (not 637), Warner **848 off 560** (not 558),
de Villiers **687 off 407** (not 405). Pinned by validation check 17.

Per A19 this adds no column — `extra_wides = 0` is already derivable from the extras split.
But the `legal_ball` column comment in migration `003` asserts the wrong rule and that
migration is applied, so it is immutable; the comment is corrected in `005` instead.

**[A19] Every delivery carries `actual_delivery`**, the scorecard ball reference such as
`"5.3"`. It is the *legal-ball* index, so it repeats on the re-bowl after a wide — 11,075
duplicates archive-wide — while `ball_no` counts physical deliveries.

It is **not stored**, because it is exactly derivable: verified equal to
`over.(legal balls so far, +1 if this one is illegal)` on all **295,732** deliveries, zero
mismatches. That makes it something better than a column — an independent check on the
wide and no-ball classification, from the source itself rather than from our own reading
of `extras`. Validation check 15.

Watch the trap: **powerplay bounds are positional, not legal-ball.** `powerplays[].to`
reaches `5.9` in the archive, which no legal-ball index can produce. Compare powerplay
membership against `ball_no`, never against `actual_delivery`.

**4.8 Phase definition. [A5]** Two distinct mechanisms, do not conflate them:

- *Display splits* (`deliveries.phase`): powerplay comes from the innings `powerplays`
  block when present. **Death = the final 25% of that innings' scheduled overs** (overs
  16–20 in a full match), derived per innings. Middle is the remainder.
- *State model* (§7.1): does **not** use these three buckets. See §7.1.

---

## 5. Schema

See `migrations/`. Notes on decisions that differ from a naive reading:

**[A1] Extras are five smallint columns**, not one `extra_type` text column:
`extra_wides, extra_noballs, extra_byes, extra_legbyes, extra_penalty`.

Two independent reasons. A delivery can be both a no-ball and concede byes, so one column
forces data loss. And more fundamentally, **wides and no-balls are charged to the bowler's
analysis while byes and legbyes are not** — a single column makes economy rate wrong.

**[A7 note] `appearances` carries two flags.** `named_in_squad` stores what Cricsheet
asserts in `info.players`, as-is. From 2023 the Impact Player rule means this can list 12
per side including players who never took the field. `participated` is derived separately
from actual batting, bowling or fielding involvement.

**[A16, counts corrected]** Deliveries carry a `replacements` field in two kinds.
**`match`** — the Impact Player — appears on **524 deliveries** carrying **563 entries**,
some deliveries recording two at once; the earlier figure of 523 conflated the two counts.
**`role`** — a substitute taking over a fielding or bowling role — appears on **61**.

Both feed the A4 batting-position rule, and both feed `participated`: **a substitute who
bowled is participation; a named-but-unused Impact Player is not.**

A `match` entry always names its `team`; a `role` entry never does and never needs to,
since taking over a bowling or fielding role places the player on the fielding side. The
team is therefore read, not inferred.

A player who takes the field only as a substitute fielder or an Impact Player gets an
`appearances` row with **`named_in_squad = false` and `participated = true`**, which is
the case the two flags exist to separate.

**[A13] `deliveries.innings_scheduled_balls`** — carried on every delivery so the
per-innings death boundary (§4.8) and the §7.1 full-length fitting filter are both
computable without re-deriving from the match. In balls, not overs, for the reason given
in §4.5.

Index `deliveries` on `(batter_id)`, `(bowler_id)`, `(match_id, innings_no)` and
`(phase)`. This table is the hot path.

Derived stat tables land at the end of the phase: `player_season_stats` and
`player_career_stats`, split by phase and overall.

- Batting: innings, runs, balls faced, dismissals, average, strike rate, boundary %,
  dot %, balls per dismissal
- Bowling: innings, balls bowled, runs conceded, wickets, economy, strike rate, dot %
- Splits against pace and against spin, once §6.3 lands

---

## 6. The three fields Cricsheet does not give us

Do not invent any of them.

**[A30] The override CSVs hold two kinds of column and they get opposite treatment.**
Exactly one column per file is the **decision** — `nationality`, `is_keeper`, `kept`,
`bowling_style` — and it is the only copy of work that cannot be recomputed. It is
carried across every regeneration untouched and is never written over, not even with an
identical value. Every other column is **evidence** we derived, and it is refreshed on
each run; otherwise a newly added signal could only ever reach rows that did not exist
yet, which defeats the point of adding one. `merge_override` takes the decision column
by name so the distinction is enforced rather than remembered. A row that stops being
derived is kept at the end of the file rather than dropped: it may hold a decision, and a
generator that can silently delete one eventually will.

Every row in all four files carries a **`cricinfo_id`**, joined from the Cricsheet people
register we already download. It fills nothing in. The slow part of answering these
questions is not the judgement but identifying the player — initials-only names are
ambiguous and several are shared outright — and the register resolves that for all 1,627
rows needing a human, with no gaps.

**6.1 Nationality and overseas status. [A3]** Build a person → national-team map from the
men's **Test, ODI and T20I** archives combined. T20I alone misses anyone whose caps
predate the format or came only in longer forms.

**[A23 — corrects A3, 2026-07-30] Anyone not found is NULL. There is no default.**

This section previously said an unobserved player defaults to Indian, on the reasoning
that uncapped IPL players are overwhelmingly domestic. **The reasoning was sound and the
rule was still wrong**, because it assumed the archive contains every cricketing nation.
It does not contain Afghanistan at all — not one match across Tests, ODIs and T20Is — and
the default turned that single gap into eight confidently false records: Mohammad Nabi,
Rashid Khan, Mujeeb Ur Rahman, Rahmanullah Gurbaz, Noor Ahmad, Naveen-ul-Haq, Fazalhaq
Farooqi and Karim Janat, each stored as Indian **and** as `is_overseas = false`. That
second column is the damaging one: it would have let a legal XI field five overseas
players while the four-overseas check reported compliance.

So: `nationality`, `nationality_source` and `is_overseas` all stay **NULL** until a human
fills in `etl/overrides/nationality.csv`. `nationality_source = 'default'` is never
written. `is_overseas` is a claim, and a claim may not be derived from a value that was
never observed.

> **General rule, and the reason this is written down.** **Never default an unobserved
> value to the majority class where a gap in the source can masquerade as a real value.**
> The majority default is exactly the shape of error that internal checks cannot catch:
> it is plausible, it is usually right, and it fails silently and in a body wherever the
> source is blind. If a field can be unobserved, it must be able to be NULL. This applies
> to every derived field in this document, not only nationality.

**Composite sides are not nationalities.** ICC World XI, World XI, Africa XI and Asia XI
are excluded before the most-frequent-team vote. Rashid Khan resolved to `ICC World XI`
on a single cap, which is how the missing nation surfaced at all: with Afghanistan gone,
that was his only appearance in any of the three archives.

**Coverage audit, run 2026-07-30.** The archives hold 110 team names. Of the twelve ICC
full members, **Afghanistan is the only one absent** — the other eleven appear in all
three formats. Netherlands, UAE, USA, Nepal, Scotland and Ireland are all present, so the
associate nations that actually supply IPL players are covered. Re-run this audit against
a fresh download before the deck is final; a second missing nation would be invisible
otherwise. `etl.derive_people --nationality` prints it.

**[A30] The Afghanistan gap is deliberate and permanent, so no download will close it.**
It reads like a truncated archive and is not one. The T20I zip's own `README.txt` says:
*"A further 158 matches have been withheld due to either featuring the Afghanistan men's
team or being played in the Afghanistan Premier League, due to the Cricsheet policy to no
longer feature matches involving Afghanistan men"* (`cricsheet.org/withheld-matches`).
The standing instruction to re-verify against a fresh download therefore does **not**
apply here — it will report the same absence forever, and `nationality.csv` must carry
every Afghan player by hand permanently. This is worth stating because the failure mode
is a future reader "fixing" the gap by re-downloading and concluding the audit is broken.

**There is no second source on Cricsheet.** All 1,115 published JSON archives were
scanned for a competition whose team membership is nationality-restricted — a Ranji,
Mushtaq Ali, County Championship or Sheffield Shield archive would prove an Indian or
English or Australian by positive observation. **None exists.** Cricsheet publishes
internationals and franchise T20 leagues, and a franchise league proves nothing: its
squads are deliberately mixed. Tests + ODIs + T20Is is the whole of the derivable
signal and it is already fully exploited. The residual 314 cannot be narrowed further by
any means available in this project; they can only be filled.

Measured 2026-07-30: 502 resolved from international caps, **314 unknown**. By IPL
footprint — matches actually participated in — the unknown ones are 13 with 50+, 61 with
20–49, 126 with 5–19, 112 with 1–4, and 2 who never took the field. **The 74 at 20
matches or more are the priority tier** for the override; Rashid Khan alone is 153
matches over 10 seasons and is overseas. The list needs **full review, not a spot check**, printed **sorted by matches
played descending** so the ones that matter surface first.

`etl/overrides/nationality.csv` is authoritative over the derivation.

**[A51] The 314 were filled by hand on 2026-07-31, and checking them found that the
*derived* half answers a different question from the one the draft asks.** Every figure
above stands as measured; what follows is what filling them exposed.

The override file is now complete — **816 people: 489 international, 327 override, 0
unknown** — and the game reports no uncertainty at all: over 400 drafted XIs, **313 legal,
0 uncertain, 87 with no legal XI**, against **127 / 179 / 94** when the file was empty.
The 87 are §1.1's missing nationality constraint (§10.4), not a gap in this section.

Three of the 314 were checked and rejected before loading, and the check that rejected them
is now **validation check 21**: the IPL has capped a playing XI at four overseas players in
every season since 2008, so replaying our nationality data against **2,486 real team
sheets** tests it against a rule the archive never states. `VS Malik` and `Shoaib Ahmed`
were entered as Pakistan but played in 2009 and later, and no Pakistani has played the IPL
since 2008; `AG Murtaza` was entered as Afghanistan but played 2010–2013, and the first
Afghan in the league was 2017. A fourth, `WA Mota`, was entered as Australia and sits in
**10 of his 12 XIs** as an illegal fifth overseas player. All four are recorded as India.

**The derived half has a systematic flaw of the same family as A23, running the other way.**
The archive vote resolves *which nation a player has ever represented*; the draft needs
*which nation he held that season*. They come apart for a player who emigrated after his
IPL career — `S Sohal` opened for Punjab from 2008 and later played T20Is for the United
States, so the vote marks him overseas for seasons in which he was domestic. A23 stopped an
unknown defaulting to domestic; this marks a genuine Indian overseas, which wrongly
constrains an XI rather than illegally permitting one. Safer direction, still wrong.

**RATIFIED: nationality is the one held DURING the IPL career, not the career vote.** A
player who was uncapped-domestic in an IPL season stays domestic for that season however
many caps he wins for another country afterwards. All 13 affected players were checked
against the public record and filled: eight resolve to India (Sohal, Akshdeep Nath, Sachin
Rana, Harpreet Singh Bhatia, Jaskaran Singh, Milind Kumar, Harmeet Singh (2), Tanmay
Mishra), three to South Africa (van der Merwe, Wiese, Theron — all capped by South Africa
while they played, and mislabelled by a later move), and two stand as genuine overseas
slots (ten Doeschate, Lamichhane).

Two are worth keeping for the reasoning rather than the answer. **Tanmay Mishra was a
capped Kenya international and still domestic**: Deccan signed him as a local player on his
Indian passport, so the question the draft asks is not "has he a cap" but "did he occupy an
overseas slot". **Sachin Rana was never a Seychelles player at all** — the vote had matched
a different Rana, so that one was a registry collision rather than an emigration.

**Check 21 also had a bug of its own, and it was inflating the alarm by a third.** It
counted everyone who *participated*, which includes a fielding substitute who took a catch
— someone never in the XI and never against the cap. On the named-XI basis the same data
read 63 illegal XIs, not 99. The Impact Player is still counted deliberately: from 2023 a
team names twelve, and four overseas in the XI obliges an Indian Impact Player, so four
across the twelve remains the right bound.

**Check 21 now PASSES: 0 illegal XIs of 2,486.** Nationality is complete and internally
consistent with the IPL's own rule — 816 people, 489 international, 327 override, 0 unknown.
Falsified rather than assumed: marking Kohli as Australian implicates 82 players, so the
zero is a measurement and not a check that stopped looking.

The generator emits **evidence and never a verdict** (A30), and the evidence has two
strengths that must not be confused. Sitting in an illegal XI is a *suspicion*: five
overseas players means one of the five is wrong and does not say which, so every genuine
overseas player in that XI is named alongside the culprit — 158 players over 99 XIs, mostly
Sangakkara and de Villiers. Four *other* players being overseas is a *proof*: the cap
leaves no room, so this player is domestic whatever any archive says. The proof is drawn
only from full-member labels and only from XIs already consistent, and both restrictions
are load-bearing — reading it inside a contradicted XI proves every player in that XI
domestic, Warner and Pollard included, which is how the first version was caught.

**6.2 Wicketkeepers.** Mine `wicket_kind = 'stumped'` for positive signals. That misses
keepers who never stumped anyone. Produce the derived list, then complete
`etl/overrides/keepers.csv` by hand (~50–70 players, tractable).

The keeper is the **fielder** on a stumping, not the bowler, and fielders are not stored
(A19), so this reads the archive. 388 stumpings prove **49** keepers.

**[A24] A career keeper flag cannot answer 6.6's "kept for that squad".**
`people.is_keeper` is a career fact; using it alone made a keeper of every squad the
player ever appeared in, including seasons they played purely as a batter, and gave
exactly one keeper to only **41 of 166** franchise-seasons. Attributing each stumping to
the franchise-season it happened in gives **116 with exactly one, 24 with two** (real —
squads do rotate keepers) and **26 with none**, those being squads that took no stumping
all season. The per-squad answer lives in `etl/overrides/keepers_by_season.csv`, keyed on
`(franchise_season_id, person_id)`, pre-filled `y` where a stumping proves it and blank
where it does not. **Blank is undecided, and undecided is not a yes** — an unproved squad
gets no keeper rather than a guessed one.

**[A52] The 26 were CLOSED on 2026-07-31, and the diagnosis is worth more than the fix: a
stumping is PROOF of a keeper, not the DEFINITION of one.** Every one of the 26 had the
same cause — **zero stumpings all season**. With 388 stumpings over 166 franchise-seasons,
about 2.3 each, a season with none is ordinary luck rather than missing data, so the rule
was working exactly as designed and simply had nothing to work with. The squads had keepers
throughout: 2008 Chennai had Dhoni, 2022 Mumbai had Ishan Kishan, 2024 Kolkata had Phil
Salt. They were resolved from the public record, which is **the only place the answer
exists** — Cricsheet carries no keeper flag (A30 below) and no internal signal can close
it. 29 rows across 26 squads, three of which genuinely shared the gloves (2008 Chennai
Dhoni and Parthiv Patel, 2009 Kolkata van Wyk and Saha, 2025 Hyderabad Klaasen and Kishan),
which A24 already permits. **Check 19 now passes at 166 of 166** — 139 squads with one
keeper, 27 with two — and check 12's thinnest slot moves from 126 to 150 of 166.

**[A30] Catches rank the candidates. They may not pick one.** The 26 unproved squads
were the case for mining catches behind the stumps, filed earlier as the better keeper
signal. It was tested before it was trusted, against the 140 squad-seasons a stumping
already settles, and it does not survive the test:

| Signal | Measured against 140 proven squad-seasons |
|---|---|
| Top catch-taker who bowled no ball that season | **72/140 — 51%**, a coin flip |
| One of the **top three** such catch-takers | 121/140 — 86% |
| Career keeper in the squad, proved in another season, leave-one-season-out | names a **unique** candidate for only 39, and is **wrong for 5 of those 39** |

The last row disqualifies the tempting rule. Its errors are the A23 shape exactly — it
picks de Villiers over KS Bharat for 2021 RCB, Bairstow over Rickelton for 2025 MI, KL
Rahul over Stubbs for 2025 DC. **A famous keeper playing a season as a pure batter is
indistinguishable from the man who actually kept**, and the wrong answer is the plausible
one. A 13% error rate on the cases it is confident about is worse than 26 honest blanks.

The archive cannot break the tie either: Cricsheet's `fielders[]` carries only `name` and
`substitute`. There is **no keeper flag**, so a catch behind the stumps is not
distinguishable from one at slip. The signal was never as strong as it was filed as.

So `keepers_by_season.csv` carries the evidence and withholds the verdict. Each squad
lists everyone a stumping proved, plus every career keeper in it, plus its top **3**
non-bowling catch-takers, ordered most-likely first, with `matches`, `catches`,
`catch_rank`, `balls_bowled` and `keeper_elsewhere` alongside. 2011 Delhi is the worked
example of why the ranking is not the answer: Sehwag ranks first on catches and Ojha,
who kept, is second — visible only because `keeper_elsewhere` is on his row too.

**Neither is this a schema question.** The fallback assumed storing fielder ids, a
migration and a full reload. It needed none: keeper derivation already reads the archive
directly (A19), so catches were measured for free and A19 stands unchanged.

**6.3 Pace versus spin.** Not derivable from the data at all. Generate
`etl/overrides/bowling_style.csv` pre-populated with every person who has bowled ≥30 legal
deliveries, style column blank. **The CSV is the only source of truth.** Until filled,
`bowling_style` stays NULL and pace/spin splits return NULL, never a guess.

**[A112] FILLED 2026-08-17 — 479 of 479, 313 pace and 166 spin, nothing blank.** Method:
ESPNcricinfo 403s automated fetch, so `cricinfo_id` was used as a *join key* via Wikidata
P2697 onto the Wikipedia infobox rather than as a URL, keeping identity anchored on the id
and never on the name string. A `source` column beside the decision records how each row
was decided (`web` 459, `web-search` 17, `user` 3). **The "returns NULL, never a guess"
rule above is unchanged and still live**, but it no longer fires for any bowler in the CSV;
`people.bowling_style` is NULL only for the **337** people who never reached the 30-ball
threshold and so were never asked about. That is a permanent scope boundary rather than a
gap awaiting a human, so a consumer must still handle NULL — for a different reason.

**[A30]** This is the one of the four files that no derivation can narrow even partly.
Cricsheet records no bowling action anywhere, and nothing in the ball-by-ball data
implies one — economy and phase usage correlate with pace or spin without ever
determining it, and a correlation is not a value. It is also the least urgent: per A8
pace and spin slots collapse to a generic bowler slot of 5, so unlike the keeper file
this one does not gate a legal draft.

**6.4 Batting position.** Derivable. Within each innings, the two batters on the first
delivery occupy positions 1 and 2. Every subsequent batter takes their position from the
order in which they first appear at the crease.

**[A4]** Scan **both** the `batter` and `non_striker` fields — a batter arriving after a
last-ball-of-the-over dismissal appears as non-striker first. Players who leave and return
(**retired hurt, retired out, concussion substitutes, and Impact Player entrants**) keep
their original position and do not take a new one.

Take each player's **modal** position per franchise-season, and store the spread.

**Canonical bands:**

| Band | Positions |
|---|---|
| `opener` | 1–2 |
| `top_order` | 3–4 |
| `middle` | 5–6 |
| `finisher` | 7–8 |
| `tail` | 9–11 |

**6.5 Bowling usage phase.** Derive from where a bowler's legal deliveries actually came:
`powerplay`, `middle`, `death`, or `mixed` when no phase dominates. Store per
franchise-season. Dominance is **≥ 50%** of that bowler's classifiable legal deliveries.

**[A25] Two phases level on the same count is `mixed`, whatever the threshold says.**
With three phases a tie for the lead can only be 50/50, which passes a ≥ 50% test — so
the naive rule names a phase, and which one it names is decided by whatever the tie-break
happens to be. That is a coin toss dressed up as a finding. A tie means the bowler split
their work, and `mixed` is what that is called.

A delivery with a NULL phase is unknown and is left out of the denominator rather than
counted anywhere. A bowler with no classifiable delivery gets NULL, never `mixed`:
`mixed` is a finding about a bowler, not a place to put missing data. One bowler in the
archive is in this position.

**6.6 Roles.** Derive per franchise-season, not per career:

- `keeper` if flagged as a keeper and they kept for that squad (A24)
- `bowler` if they bowled a meaningful share of team overs and faced few balls
- `batter` if they faced a meaningful share of balls and bowled little
- `allrounder` if both

Thresholds are named constants at the top of the file. Show the resulting distribution.
Something like 40% all-rounders means the thresholds are wrong. The slot template depends
on this being sane.

**[A26] The thresholds are asymmetric, and calibrated rather than chosen.** A team faces
about 120 balls over eleven batters and bowls 120 over five or six bowlers, so the median
squad member faces ~6 balls a match and bowls ~12. One symmetric cutoff either calls half
the deck all-rounders or almost none: 12 balls/match both ways gave 2.9% all-rounders, 6
gave 12.6% *plus* a 5.9% bucket that was neither. `BAT_MIN = 9.0` balls faced per match
(A22 predicate: excludes wides only) and `BOWL_MIN = 6.0` legal balls bowled per match —
one over a match — are the values that classify all twelve players in `etl/roles.py`'s
calibration table correctly. The window is narrow enough to be falsifiable: `BAT_MIN`
must be ≤ 10.5 to keep Jadeja an all-rounder and > 5.4 to keep Narine a bowler;
`BOWL_MIN` must be ≤ 7.8 to keep Pollard an all-rounder and > 0.9 to keep Kohli a batter.

Below **both** thresholds but not idle, the larger workload *relative to its own
threshold* wins, so the asymmetry is not quietly reintroduced by comparing raw counts.

**[A27] A player who neither batted nor bowled gets no row.** `squad_members.role` is
`NOT NULL` and fielding a dismissal says nothing about whether someone is a batter or a
bowler, so there is no honest role to assign. **47** of 3,384 (franchise-season, person)
pairs are in this position and are excluded, leaving **3,337** rows.

Measured 2026-07-30: bowler 49.8%, batter 36.8%, all-rounder 8.5%, keeper 4.9%. 483 rows
(14.5%) had a tied modal position, broken towards the lower number; 352 never batted.

**[A75, 2026-08-03] The API's card `kind` (the icon a drafter sees) now reads this `role`
directly, and did not always.** It used to be re-derived in `web/app._kind` from whether
each discipline carried any rating at all — which stopped tracking real workload the
moment A65 (§7.9) removed the volume floor everywhere, and tagged Bumrah/Hazlewood/
Cummins-type seasons `allrounder` off a token ball faced. See CLAUDE.md's A75 for the
measurement (1,816 wrongly tagged down to the correct 284). No schema change: this table
was always right, only a display-layer copy of the question had drifted from it.

---

## 7. The rating model

A rating attaches to a **franchise-season**, not a person. It reflects that IPL season
only — not career, not international form, not other T20 leagues. Kohli RCB 2016 and Kohli
RCB 2022 are separate entries carrying very different numbers, and that contrast is the
point of the game.

**7.1 Build the state model first.** Ratings are not computed from averages or strike
rates. Both are unusable across batting positions: a number 5 faces fewer balls, bats
mostly at the death where dismissal is cheap and scoring is forced, and accumulates
not-outs that corrupt their average.

**[A5] State definition:** exact `over_no` crossed with **wickets bucketed 0–1, 2–3, 4–5,
6+**. Not the three display phases.

**[A15] Fitting set: first innings only, reduced matches excluded, miscounted overs
excluded.**

Over numbers are not comparable across innings of different lengths, so reduced innings
cannot enter the fit. But the stronger reason is that **second innings are not the same
scheduling context as first innings even when both are 20 overs:**

- A chase **truncates on success**, which correlates with the batting side doing well.
  Expected runs remaining is therefore biased downward.
- Behaviour at a given over and wicket state depends on the **required rate**, which has
  no first-innings equivalent. A batter blocking out a won chase and a batter slogging a
  lost one both look bad against a neutral baseline.

**[A17] The fitting filter is a positive test, not the absence of a reduction:**

```sql
innings_no = 1 and not is_super_over and not over_miscounted
  and innings_scheduled_balls = 120        -- not: and not was_reduced
```

`was_reduced` alone leaks. Three matches — `1473495`, `1527685`, `501265` — were abandoned
during the first innings with no second innings at all, so no `target.overs` exists to mark
them reduced, and their scheduled length is unknown. `was_reduced` is false for all three
and 148 deliveries of unknown-length innings would have entered the fit.

Testing for a known 120 closes it by construction. **A null can never satisfy an equality,
so unknown scheduled length falls out of the fitting set automatically** rather than
depending on anyone remembering to exclude it.

**[A28, ratified 2026-07-30] `= 120` is the whole filter. `not was_reduced` is gone.**
Carrying both was the cautious reading, and it excluded 12 first innings that were
themselves scheduled for and played to a full twenty overs — the reduction in those
matches fell on the chase only, after the first innings was complete. A full-length
innings is a full-length scheduling context whatever else happened later in the match,
and what happens after an innings ends cannot change the run environment it was played
in. Excluding them discarded real observations to no purpose.

That takes the fitting set from 149,697 to **151,175 deliveries** (+1,478 from those 12
matches) across 20 overs × 4 wicket buckets — about **1,890 per cell**. The earlier
~145,000 was an estimate; both later figures are counted.

**Scoring, as distinct from fitting:**

| | Fitted on | Scored against it | In display stats |
|---|---|---|---|
| First innings, full-length | yes | yes | yes |
| Second innings, full-length | **no** | yes | yes |
| Any reduced-match delivery | no | **no** | **yes** |
| Miscounted overs | no | yes | yes |
| **[A17] Unknown scheduled length** | **no** | **no** | **yes** |

**[A17] The 6 innings of unknown scheduled length reach display statistics and nothing
else.** A player's card shows the runs they really scored in an abandoned game; no rating,
no state-model cell and no aggregate ever treats the unknown length as twenty overs. The
`= 120` filter above is what enforces it, and validation check 16 asserts the count is
still exactly 6.

**Reduced-match deliveries are excluded from rating computation entirely but still count
in display statistics.** A player's card shows their real runs and wickets; the rating
model does not need the 2.7%, and mis-pricing a 9-over game is worse than dropping it.

**Do not pre-emptively build a second-innings state table.** Validation check 14 is the
trigger — build it only if the diagnostic fires.

For each state compute:
- Expected runs off the bat per ball
- Dismissal probability per ball
- Expected runs remaining in the innings, at that state and at that state with one more
  wicket down.

**[A160, corrected 2026-10-02] The cost of a wicket is the drop in the ENGINE'S expected
REMAINING runs, worked backwards ball by ball over the state model -- not the A31 rule
below.** A31 was right that differencing runs remaining measures selection; its own fix
measured selection too, in the opposite direction. A side one wicket further down has, on
average, already scored **6.6 fewer runs** -- of a weighted mean cost of **11.5** -- and
those runs are already in the batters' runs half, so A31 charged most dismissals twice.
The rule now:

```
V(t, w) = E[runs | t, w] + P[out | t, w] · V(t+1, w+1) + (1 − P) · V(t+1, w)
cost(over, w) = mean over the over's six balls of  V(t+1, w) − V(t+1, w+1)
```

with V = 0 at ball 120 and at ten down. A chain cannot see how a state was reached, so it
carries no selection; and it is, by construction, exactly what a wicket is worth inside the
engine. Weighted by where wickets fall it averages **5.8 runs**; the full engine measured
**6.2** at the margin (dismissal odds ±3%, paired seeds), the gap being extras the chain
omits. An earlier figure of **7.8** came from a ±15% change, which compounds into extra
collapses and overstates the marginal -- named here because it was briefly the figure a
decision was about to rest on. `etl.impact.Costs` implements it; `wicket_cost` below is a
printed diagnostic only. **[A162]** The chain the CARD prices from runs over each (over, EXACT
wickets) state's own measured rates, shrunk toward its pair by 200 pseudo-balls, because the
pair-grained grid made a wicket inside a pair (the 1st, 3rd, 5th, 7th) nearly free. The paragraph that follows is A31's, kept as the record.

**[A31, corrected 2026-07-30] The cost of a wicket is the drop in expected FINAL total, not
the difference in expected runs remaining.** This paragraph previously read "the difference
is the cost of a wicket there", pointing at runs remaining. That is wrong, and wrong in a
direction no internal check would catch, so the old claim is named here rather than quietly
replaced.

*The rule, stated positively.* Wicket cost at (over, wickets) is

```
E[final total | over, wickets]  -  E[final total | over, wickets + 1]
```

where expected final total is runs already scored plus expected runs remaining. Measured
this way it is **strictly monotone in wickets at every over, with no inversions**:

| over | 0 down | 1 down | 2 down | 3 down | 4 down |
|---|---|---|---|---|---|
| 4 | 182.0 | 170.2 | 156.9 | 142.3 | 118.6 |
| 8 | 190.6 | 182.3 | 169.3 | 156.5 | 139.1 |
| 12 | 199.4 | 194.4 | 180.2 | 169.1 | 156.5 |
| 16 | 215.1 | 204.1 | 192.0 | 183.9 | 170.9 |

*Why differencing runs remaining fails.* A team 4 down in over 12 is not a team that was 3
down and lost one. It is disproportionately a team being bowled at well, or one taking risks
because it has to, so the two states are not comparable and the difference between them
measures that selection as much as it measures the wicket. The confounding is strong enough
to flip the sign: over 12 at 0 down prices a wicket at **−2.0 runs**, over 18 at 2 down at
−0.0, and three cells came out indistinguishable from zero at two standard errors.
`etl.state_model` still prints that column, labelled as confounded, because the printout is
how the problem was found and the fastest way to see it again.

**Known limitation, deliberately accepted for phase 1.** The monotone version is still a
descriptive conditional expectation, not a causal one — the same selection sits inside it,
just not strongly enough to invert anything. That is acceptable because the rating is a
comparative yardstick and every player is priced against the same one. **If a rating later
looks wrong for a player who batted mostly in collapse situations, look here first,** before
suspecting shrinkage or the cohort offsets.

A batter's contribution on a delivery is the actual outcome minus the expected outcome for
that exact state, with dismissals priced by the wicket cost above. Sum across a season,
divide by balls faced for a per-ball impact figure. Same for bowlers with signs reversed.

**[A36, ratified 2026-07-30] Batting is charged only the striker's own dismissal.** The
state model's `dismissals` column counts *any* wicket, so its rate is P(a wicket falls) —
which prices 319 non-striker run outs (4.28% of fitting-set dismissals) to the player who
did not cause them. Migration 009 therefore stores a **striker-only** grid,
`player_out_id = batter_id`, and ratings consume that. The any-wicket reading stays fitted
and printed **as a diagnostic only, clearly labelled, consumed by nothing.** In aggregate
the choice is worth 0.001 runs per ball, which is the argument for not caring; per player it
reaches **0.193** and moves top-20 membership by two player-seasons, which is the argument
for caring, and in a game where players read individual ratings closely the
defensible-per-player version beats the convenient-in-aggregate one. Bowling is charged on
`credited_to_bowler` — bowled, caught, lbw, stumped, hit wicket, caught and bowled — which
excludes run outs on the same principle.

**[A37, ratified 2026-07-30] One state-resolution rule, both halves of the impact.** A
ball's impact has a runs half and a wicket half, and each needs a reference state. Where the
exact state is too thin to trust (12 of the 75 observed cells sit under 100 balls, and 5
have never happened), **both halves fall back the same way: to the nearest state in the same
over along the wicket axis.** `Grid` walks it at bucketed-wicket grain and `Costs` at
exact-wicket grain — the A31 split — but it is the same walk. This is not tidiness. Two
halves resolving differently would price one ball against two different reference states.

*The bug this fixes.* Wicket cost already fell back; the runs baseline did not, and simply
**dropped** any ball in a thin cell — 867 balls, 0.31%. That is not a rounding issue and not
neutral: thin cells are early collapses and death overs, so the drop biased against exactly
the players who batted in them. It surfaced as Kohli's 2016 reading **838 off 583** against
a real **860 off 590**. Under A37 nothing is dropped, every scoring-set ball is priced,
0.31% of batting balls and 0.33% of bowling balls resolve to a neighbour, and all 19 of
Kohli's seasons reconcile exactly against the scoring set. `etl.impact --reconcile` is that
check and it is the only place a silent drop would ever show.

**A37 has no schema representation and never will.** It is a property of a walk, not of a
column, so no CHECK can hold it and a reader of the migrations would not know it exists.
It is pinned instead by `tests/test_impact.py`, which asserts the walk stays inside the
over, picks the nearest trustworthy bucket, counts every fallback, refuses to resolve a
healthy cell, and exits rather than dropping an unpriceable ball. Each of those was
verified to fail with the corresponding line broken.

**What was actually fitted, measured 2026-07-30.** 151,175 deliveries = **146,159 balls
faced** (A22: `extra_wides = 0`) + 5,016 wides, reconciling exactly with A28. 196,068 runs
off the bat and 7,458 dismissals.

- **Coverage is 63 of 80 states.** 75 observed, 12 under 100 balls, and **5 that have never
  happened** — 4 down in over 0 and its neighbours. All 17 weak states sit in one corner,
  early-over collapses, plus `ov19 0-1`, the innings that loses almost nobody. Their
  thinness reflects how rarely cricket reaches them, not a sampling failure.
- **[A31] Thin states are stored raw with their `n` and shrunk by the consumer, never
  smoothed at rest.** How to handle a state with n = 40 is a simulator decision, to be made
  with the simulator in front of us. The table must not pre-empt it.
- **The archive produced the powerplay unprompted.** Scoring climbs 0.915 → 1.480 runs/ball
  across overs 0–5, **drops to 1.166 at over 6** as fielding restrictions lift, then climbs
  to 2.157 by over 18. Dismissal probability runs 0.029 (over 0) to 0.156 (over 19, 6+
  down). Nothing in the fit knows about over 6; the discontinuity is the data agreeing with
  the laws of the game, which is the closest thing to an external check available here.
- **Seven outcomes cover 100% of the fit**: 0,1,2,3,4,5,6 off the bat. 5s happen (32, off
  overthrows), 7s do not. That is a measurement of this archive, not a law, so it is guarded
  twice — see A31.

**[A22] The two denominators are different predicates and must not be shared.** Balls faced
is `extra_wides = 0`; legal balls bowled is `legal_ball`. A no-ball sits in the first and
not the second. Reusing `legal_ball` for the batting denominator inflates every batting
rating by roughly the no-ball rate.

This prices context automatically. A dot in the 19th over with four down is barely a
failure; a dot in the 8th with one down is worse. Thirty off 12 at the death is worth far
more than thirty off 30 in the middle. The finisher stops being punished for the situation
they were handed.

**7.2 Shrinkage is mandatory.** A season is ~14 matches; some players face 300 balls, some
face 11. Naively computed, the top-rated batters will be fringe players who hit two sixes
in one cameo. Apply empirical Bayes shrinkage toward a prior in proportion to sample size:

- Prior is the player's own career mean where they have meaningful career volume,
  **[A7] computed leave-one-season-out.** A season shrinking toward a mean containing
  itself would weaken shrinkage by exactly the amount that matters most for high-volume
  players.
- Prior falls back to the league-season mean **for their position band or bowling usage
  phase**, never the undifferentiated mean. Shrinking a number 6 toward the all-batters
  average drags every finisher toward top-order norms and underrates the whole class.
- Weight by balls faced (batting) or legal balls bowled (bowling).

The shrinkage constant is a named tunable, calibrated against the leaderboards it produces.

**[A32, ratified 2026-07-30] Shrinkage cannot carry the low-volume problem, and this
paragraph used to imply it could.** The sentence above — "the top-rated batters will be
fringe players who hit two sixes in one cameo" — named shrinkage as the fix. It is not one.
Shrinkage pulls a season toward a prior in proportion to sample size, and for a thin season
the own-career prior *is mostly that same thin season*, so no value of the constant helps:
raising it makes the season climb. Measured, with no career-volume floor, BA Bhatt's 5-ball
2011 rises from +2.003 at k = 50 to +2.206 at k = 800, because his prior is the other 2
balls of his career. **Shrinkage protects against a thin career. It never protects against a
thin season.** The clause "where they have meaningful career volume" above is what makes the
first half true and it is load-bearing; `CAREER_FLOOR` is 300 balls.

*The rule: two gates, not one.* §7.3's match gate stays, and a **balls floor** joins it.

**7.3 Draftability gates. [A33, ratified 2026-07-30]** Two, applied together. Both stored as
named constants.

| Gate | Value | Why this value |
|---|---|---|
| Matches played | **4** | SPEC's original, provisional and unratified |
| Balls faced (batting) | **100** | where the raw batting list stops moving — measured |
| Legal balls bowled (bowling) | **150** | where the raw bowling list stops moving — measured |

**Both floors are empirically derived from where each raw list stabilises. Neither is a round
number chosen for tidiness**, and the fact that they *look* round is a coincidence of the
sweep grid, not a reason to trust them less or to round the next one. The sweep below is the
evidence; if it is ever re-run on a revised archive and the stabilisation point moves, the
constants move with it.

**[Superseded 2026-08-01 by A65/A71 — this section originally said a player below a floor
was "not rated at all" and "not draftable from that franchise-season." That was true through
migration 012 and is no longer true.]** Below a floor a player-season is not *precisely*
estimable — there is not enough signal for its own per-ball figure to mean much — but A65
removed the consequence rather than the measurement: the gate still records
`not_rateable_reason` (this section's arithmetic is exactly how that column is filled), but a
thin season is now rated from its prior/reputation instead of being dropped from the view. Of
3,337 squad members, only 4 have literally zero balls in either discipline; A71 rates even
those, from the player's own career or (with no career anywhere) a shared scale floor. Every
squad member is draftable today. See CLAUDE.md's decisions log, A65–A71, for the full
correction — it is not repeated section by section here.

**The floors are measured, not assumed, and they are not the same number.** Reading the top
5 of the raw list at each candidate cut, batting settles at 100 and bowling does not:

| floor | batting top | bowling top |
|---|---|---|
| none | 1–2 ball seasons at +3.34 | 1–4 ball seasons at +7.28 |
| 30 | 73b **+1.36** | 30b **+1.48** |
| 50 | 73b **+1.36** | 96b **+1.11** |
| **100** | 141b **+0.99** | 126b **+0.87** |
| **150** | 313b +0.97 | 360b **+0.76** |
| 200 | 313b +0.97 | 360b +0.76 |

Batting's top stops moving between 100 and 150 (+0.99 → +0.97). Bowling's is still falling
13% over the same step (+0.87 → +0.76) and only stops at 150. **Do not transfer one floor
across disciplines**: a bowler is capped at 24 legal balls per match, so 100 balls is four
matches of a frontline bowler but a whole season of a part-timer, and at a 100-ball bowling
floor the top twelve contains RG Sharma's 138-ball 2009 — a batter who bowled a bit. 150
removes it. The bowling floor implies roughly seven matches, which makes the four-match gate
**non-binding for bowling**; it still binds for batting.

Effect: **1,027 of 2,954** batting player-seasons and **787 of 2,195** bowling player-seasons
are rateable; 123 in both. 1,642 player-seasons are rateable in neither, 802 of those past
the match gate.

**Both gates count the same matches: the scoring set.** The match gate could read either
`squad_members.matches_played` (every match the player appeared in) or the number of distinct
matches that contributed balls to the impact total (the §7.1 fitting-set filter — first
innings, full-length, not miscounted). They disagree on **890 of 3,333** player-seasons, by
up to **7** matches, and that gap flips **61** seasons across the four-match gate. The
scoring-set count is the correct denominator and not merely the convenient one: a gate that
answers "is there enough evidence to rate this season?" must count the evidence the rating
was actually computed from. Counting matches that contributed zero balls to the number lets a
season claim support it does not have. This was found by the standing reconciliation check —
the rule and the CHECK that enforces it were being written in the same pass, which is
precisely when the check gets skipped.

*Confirmed after the load:* all 61 newly-gated seasons are genuinely marginal — at most 63
balls faced and at most 72 balls bowled — and **0 of 61 would have cleared a balls floor
anyway**. The tightening is right in principle and inert in effect, which is the outcome to
want: it closes a hole without moving a single rating.

**[A34] Known residual, accepted and flagged.** The floors remove the pathology in the form
that motivated them — a thin season outranking the same player's own thick one, and a
47-ball season reaching the top eight — but not entirely. Under the ratified k,
Suryavanshi's 122-ball 2025 (raw +0.574) shrinks **up** to +0.754 and outranks Sehwag's
240-ball 2011 (raw +0.615, shrunk +0.429), because its leave-one-season-out prior is his own
outstanding 2026. Across all rateable batting seasons **4.56% of within-band pairs are
strictly-dominated inversions** — fewer balls *and* a lower raw figure, yet a higher rating.
This is empirical Bayes working as designed, but it imports career information into a number
§7 opens by defining as season-only. Dropping the own-career prior for the band-season mean
alone takes it to 3.71% and returns 80% of Kohli's raw spread instead of 68%, at the cost of
A7.

**Explicitly provisional, and deliberately not fixed now.** The obvious repair — drop the
own-career prior — means calibrating a new prior against pre-normalisation numbers, and §7.4
changes exactly the baseline the prior is measured against. Tuning it twice risks landing on
a value that was right for the wrong baseline. **A34 and A35 are the same decision viewed
twice** — how hard to pull a thin season toward a prior, and which prior to pull it toward —
so they are decided together, in one pass, after §7.4, against normalised numbers. Neither
may be ratified alone.

**[A46, RESOLVED 2026-07-30 — A34 and A35 closed together, post-§7.4. The prior is the
cohort-season mean, and `k` stays 100.] This reverses A7.**

Swept both priors across six constants against normalised numbers
(`uv run python -m etl.impact --calibrate`). The cohort-season prior beat leave-one-season-
out on **all three** criteria at **every** k — it is not a trade:

| prior | k | Kohli spread retained | thinnest season in the top 5 | dominated inversions |
|---|---|---|---|---|
| loso | 50 | 65% | 141 | 9.36% |
| loso | **100** | 56% | **122** | 10.97% |
| loso | 200 | 46% | 122 | 15.09% |
| band | 50 | **71%** | **141** | 9.24% |
| band | **100** | **63%** | **249** | **9.87%** |
| band | 200 | 55% | 180 | 11.15% |
| band | 300 | 50% | **104** | 12.55% |

`band` + `k = 100` is the pick: the highest retained spread among the rows that keep every
sub-150-ball season out of the top five, and the lowest inversion rate among those. **`k`
therefore does not move** — normalisation did not buy a lower constant, which was the open
possibility A35 named. k = 50 retains more spread but floats a 141-ball season into the top
five, and k ≥ 300 lets a 104-ball season in.

**Why the own-career prior was the wrong one, stated as a mechanism rather than a
measurement.** Shrinking a player toward their own career mean pulls every one of their
seasons toward **the same point**, which is precisely the within-player contrast §7 opens by
calling the point of the game. Shrinking toward the cohort pulls all players toward a
*common* point instead, so a player's seasons keep their distance from one another. A7
reasoned that a player is their own best comparison — true of the **level**, and exactly
wrong for the **spread**. A7's protection is not lost, only relocated: A33's balls floor is
what stops a thin season being rated at all, and it does that job without touching spread.

*One caveat on the inversion figures.* A34's 4.56%/3.71% were measured pre-normalisation
over a pair set that is not reconstructed here; the table above counts every strictly-
dominating within-cohort pair on normalised numbers, so the **levels are not comparable to
A34's** and only the ordering (band below loso) reproduces. Stated rather than quietly
presented as the same measurement.

*Result.* Suryavanshi's 122-ball 2025 leaves the top five entirely; the thinnest of the top
five is Russell 2019 at **249 balls**. Kohli runs **2016: 75** (his best) down to **2022: 30**
and **2008: 30** on the display scale, a 45.7-point spread — the contrast the deck is built
on, intact.

**[A35, ratified 2026-07-30] The shrinkage constant is `k = 100` balls, provisionally.**
`k >= 400` is ruled out on design grounds before any statistics: §7 opens by saying the
season-to-season contrast "is the point of the game", and k = 400 retains 38% of Kohli's
best-to-worst spread while k = 800 retains 23% and turns his genuinely poor 2008 *positive*.

| | raw | k=50 | k=100 | k=200 | k=400 | k=800 |
|---|---|---|---|---|---|---|
| Kohli 2016 | +0.332 | +0.315 | **+0.300** | +0.275 | +0.241 | +0.203 |
| Kohli 2022 | −0.259 | −0.200 | **−0.157** | −0.096 | −0.027 | +0.036 |
| Kohli 2008 | −0.377 | −0.252 | **−0.175** | −0.087 | −0.006 | **+0.054** |
| spread retained | 0.897 | 81% | **68%** | 53% | 38% | 23% |

k = 50 and k = 100 both pass the within-player ordering test; k = 100 pulls harder on the
noise and that is the trade taken. **Not settled.** It must be re-checked after §7.4's
within-season normalisation, against normalised numbers, which may permit a lower value —
**in the same pass that decides A34**, per the note above.

`k` lives in exactly one place: the `player_season_rating` view. It is **not** a stored
column on `player_season_impact`, because a stored shrunk value and a stored `k` are two
copies of one fact and would drift the moment the constant is revisited — which it is
guaranteed to be, post-§7.4. The table stores only the inputs the formula names
(`impact_total` as a **sum**, `balls`, `prior_per_ball`); re-tuning `k` is a view replacement
and no reload. One view, single source, no exceptions.

**[A35, continued] What Kohli can and cannot calibrate right now.** His 2016 reads as his *third* best
season (+0.332) behind 2026 (+0.520) and 2024 (+0.414). That is not the model disagreeing
with the record — the state baseline is fitted pooled across all 19 seasons, and the league
mean impact runs **−0.188 (2009) to +0.205 (2026)**, so recent seasons beat a pooled baseline
by construction. §7.4's within-season normalisation is exactly what removes it. **Absolute
cross-season ordering therefore cannot calibrate the shrinkage constant until §7.4 lands.**
Within-player spread and ordering can, and are what the `k` table above used.

**Storage, migration 009, applied 2026-07-30.** One table at **long grain** —
(`franchise_season_id`, `person_id`, `discipline`) — not one wide row per player-season with
batting and bowling columns side by side. Measured rather than assumed: 5,149 long rows
against 3,333 wide ones, and the wide form would carry a NULL batting or bowling half on
2,132 of them, because most player-seasons are one discipline only. A discipline that does
not exist and a discipline that scored zero are different facts and a NULL column cannot
say which. Long grain also lets the two floors, which are different numbers per A33, sit in
the same column.

**Counts and inputs only, never a rating** (A19). The table stores `impact_total` as a
**sum**, `balls`, `matches` (scoring-set), the prior and its provenance, and both gate
constants as they stood at load time; the rating is the `player_season_rating` view. Storing
the constants beside the result is what makes `not_rateable_reason` checkable — the CHECK
recomputes the reason from `matches`, `balls`, `gate_matches` and `floor_balls`, so a loader
that gates on one rule and writes another is refused by the database rather than believed.
Reasons after the load: `balls` 2,086, NULL 1,812, `both` 1,249, `matches` 2. **The two
where the match gate binds alone are Symonds 2008 (105 balls, 3 matches) and Hussey 2008
(100 balls, 3 matches)** — both verified to have identical all-match and scoring-set counts,
so the gate is catching "many balls, very few matches" on its own merits and is not an
artefact of the denominator choice.

**7.4 Normalise within season and within cohort. [A2]**

*Season:* IPL scoring rates have risen substantially since 2008. An absolute scale makes
recent seasons strictly better and nobody will ever want a 2009 squad, which destroys the
deck's variety.

*Cohort:* score openers against openers, finishers against finishers, death bowlers
against death bowlers. Never against the whole population.

**Method:** normalise within season globally, then apply **cohort offsets estimated pooled
across all seasons** (partial pooling). Do **not** z-score independently within each
(season × cohort) cell — cells like "tail batters, 2011" may hold four players after the
§7.3 gate, and standardising four observations produces noise. Measured: 20 of the 75
batting (season × cohort) cells hold fewer than ten players and the smallest holds one.

**[A41, 2026-07-30] The cohort correction is a small residual, and the reason this section
originally gave for it was wrong.** This paragraph used to read *"a great finisher should
surface at 92 as a finisher, not be compressed to 61 for facing fewer balls than an
opener"* — and that describes **raw strike rates**, where a finisher genuinely does look
worse than an opener. It is not true of this rating. Impact is scored per ball against the
exact (over, wickets) state, so **the state model has already made the situational
correction before cohorts are reached**; by the time §7.4 runs, the thing the cohort offset
was invented to fix is gone. Measured, after within-season centring:

| batting | offset | | bowling | offset |
|---|---|---|---|---|
| opener | −0.016 | | middle | +0.011 |
| top_order | −0.008 | | mixed | −0.011 |
| middle | **+0.033** | | powerplay | −0.004 |
| finisher | **+0.019** | | death | +0.002 |

Finishers score **above** average per ball, not below. The entire cohort spread is 0.049
runs/ball against a within-cohort SD of 0.185, and against a season drift of 0.25 — **five
times the whole cohort effect**. The offsets are kept, because they are cheap and still
move 27 ranks of 1,025, but they are a residual correction applied *after* the expensive
work, not a large correction for facing fewer balls. **The old framing is deleted rather
than softened: a reader acting on it would over-correct by roughly a factor of five.**

**[A42] Centre within season. Do not divide by the season's standard deviation.** The level
drift is real and large — batting runs +0.007 (2008) to +0.257 (2026), bowling mirrors it
from +0.083 to −0.111. The *spread* drift is not real: season SDs range 0.136–0.216, but
only **1 of 19** seasons per discipline sits more than two sampling standard errors from
the pooled SD, so the variation is estimation noise off ~50 observations. Dividing by it
reorders **564 of 1,025** batting seasons by more than ten places on nothing at all. This
is A2's argument against per-cell z-scoring one level up, and it holds at both levels: do
not normalise by a quantity you cannot estimate stably.

The season mean is **unweighted** — one entry per player-season, not per ball. The rating
is a statement about players, so the reference population is players. Ball-weighting would
let a handful of high-volume players define the baseline everyone else is measured against,
tilting the reference toward exactly the players who least need correcting. The two differ
by about 0.03; unweighted is the principled choice and not merely the close one.

**[A43] A cohort below the evidence threshold gets zero, and that is not the same statement
as measuring zero.** `death` holds 8 rateable seasons over 7 at +0.002 ± 0.125 — a coin
flip near zero, and fitting it would be fitting noise. `tail` holds none at all (A39). Both
are **zero-by-insufficient-evidence**, and the distinction is kept legible by expressing it
as a **threshold (≥ 20 observations) rather than a hardcoded list of two cohort names**: a
name list would silently go stale if a revised archive gave `death` forty seasons. The
threshold sits in a wide empty gap — `death` has 8, the next smallest cohort has 45 — so
any value in (8, 45] behaves identically today and it is a rule about evidence, the same
shape as A33's floors, not a tuned constant.

**[A44] The 0–100 display scale is LINEAR on the normalised value, globally anchored.**

Percentile is more legible one number at a time and destroys the only thing that makes the
ratings worth building — **the gaps**. Bumrah 2020 standing clear of the field is real
information and is the whole reason a knowledgeable drafter reaches for him; percentile
flattens that into "near the top, like several others". Worse, under percentile two players
a hair apart and two a chasm apart show the same gap, so **the drafter cannot see which
pick is the real edge**.

One anchor for the whole deck: a single SD across both disciplines, every season and every
cohort. Rescaling per cohort or per season would break the one thing a display number is
for — a 92 has to mean the same thing on every card. Batting's SD is 0.1838 and bowling's
0.1766, a 4% difference, so sharing costs almost nothing and buys the comparison a drafter
actually makes: a batting 92 and a bowling 92 are the same distance in runs per ball.

`rating = 50 + 50 × clip(normalised / (3.5 × SD), −1, +1)`. **S = 3.5, and the clip is a
guard rather than a transform** — it touches **1 of 1,812 rows**. The observed range is
−3.12 to +3.60 SD, near-symmetric with no fat tail, because shrinkage already pulled every
extreme season (all of them 120–360 balls) toward its prior before it could run away.
S = 3.0 would clip seven, and clipping is percentile's sin applied locally: two clipped
seasons both read 100 and the gap between them is gone. Resulting scale: min 6.7, mean
50.0, SD 14.3, p99 85, p95 74.

**7.5 Do not fold volume into the rating.** Opportunity is not quality. Balls faced belongs
in the draft interface as context and in the simulator as batting position, not as a
penalty inside the number.

**7.6 Keep display and simulation separate.** The 0–100 rating is for the UI. The simulator
consumes the underlying per-ball parameters, also season-derived and shrunk. The simulator
must not read the display rating. Store both.

**7.7 Show the output before moving on.** Print the top 20 franchise-season entries by
rating **within each position band and each bowling usage phase**. Lists full of unknowns
mean shrinkage is too weak; lists of only the six most famous names mean it is too strong.

*First read, post-A33 floors:* the lists pass. Purple Cap winners surface in the right
cohorts across the whole span (Tanvir 2008, RP Singh 2009, Malinga 2011, Faulkner 2013,
Bhuvneshwar 2017, Tahir 2019, Harshal Patel 2021) alongside Gayle 2011, Sehwag 2011, de
Villiers four times, Russell 2019, Karthik 2022 and 2024, Tewatia 2020, and Muralitharan,
Kumble and Warne in the spin-era seasons — famous names, but not *only* famous names.

**[A39] But the floors leave whole cohorts unrateable, and that is recorded here rather
than discovered inside §7.4.** Of the 166 franchise-seasons, the number that can field a
*rated* player in each slot:

| batting band | fs covered | | bowling phase | fs covered |
|---|---|---|---|---|
| opener | 166 | | middle | 164 of 166 |
| top_order | 165 | | mixed | 148 of 160 |
| middle | 150 | | powerplay | 137 of 164 |
| **finisher** | **43** | | **death** | **8 of 66** |
| **tail** | **0** | | | |

**`tail` is not thin, it is empty.** Zero of 707 tail player-seasons clear the 100-ball
batting floor, and the largest tail batting season in nineteen years is **95 balls**. This
is the floor being *right* — a number 9 genuinely has no measurable batting season — but
three things follow.

1. **A cohort with zero gate-passing seasons has no offset to estimate, and gets zero
   rather than a fitted one.** `tail` has nothing to estimate an offset FROM, so §7.4 must
   not estimate it; `death`, at 8 seasons and 3 of them DJ Bravo, must be pooled rather than
   fitted. This is exactly the condition A2 gave for refusing per-cell z-scoring, arriving a
   section earlier than expected. **[Corrected 2026-08-01 — this originally continued "...
   and any player whose only rateable discipline falls in it is simply not rated as a
   batter." A65 made that false: a `tail` batter with any balls at all, however few, gets a
   real batting rating today, just with an uncorrected (zero) cohort offset. Only a `tail`
   batter with LITERALLY ZERO batting balls that season — 4 of 3,337 squad members,
   archive-wide, across both disciplines — has no per-ball figure to rate at all, and A71
   covers those from reputation instead.]** A tail batter is still drafted mainly for their
   bowling, and that rating is real, but "not rated as a batter" is no longer the honest
   description of the common case.
2. **Check 12 must be written to FAIL on slot coverage rather than tolerate it.** A deck
   that cannot field a rated finisher from 123 of 166 franchise-seasons is a draft-legality
   problem, not a presentation one.
3. ~~**The deck may nonetheless be fine, and this has not been verified.**~~ **Verified
   2026-07-30, and the template was repaired — see A40, now closed.** `tail` never strands
   anyone: **393 of 730 tail player-seasons are bowling-rateable**, so a number 9 is drafted
   on the rating that is real. What the simulation found instead was that the deal-time
   guarantee had become load-bearing and `finisher` was carrying the risk. Merging `middle`
   and `finisher` into one 5–8 band of three took rational guarantee-off failure from 1.7%
   to **0 of 2,000**. §7.4 may now proceed; the template is settled, not deferred.

Do not resolve any of this by lowering a floor. A33 measured both and they sit where the
lists stop moving; moving them to fill a slot would be fitting the evidence to the deck.

---

### 7.8 The card: runs per match, disciplines added, and a declared reputation term

**Migration 011. A view replacement and nothing else** — no table, no column, no stored
number, exactly as 010 was.

**[A54] Per ball is right for the engine and wrong for a card.** The engine tilts one
delivery at a time, so it needs a per-ball rate. A drafter is buying a player for a match.
Four measurements said the difference was not cosmetic:

- Kohli 2016 (973 runs, the aggregate record) rated **75.4** against Russell 2019's
  **100.0**. Per match they are **+11.35** and **+12.13** runs above par — an 11% gap shown
  as 25 points, because Kohli's value spreads over 36.9 balls a game and Russell's over 19.2.
- Warner 2016 beat Tanvir 2008 on impact per match (**+12.61** to **+9.46**) and lost on the
  card (81.5 to 84.7). The card had the better season second.
- Players with four to six Player-of-the-Match awards in a season — Marsh 2008, Hussey 2013,
  Tendulkar 2010, Rohit 2016 — sat in the **60s**.
- Finishers held **4% of rated seasons and 20% of the top twenty**, because a death-overs
  ball carries **3.93** runs of variance against a powerplay ball's **2.12** and they face
  about half as many. Per-ball rating read that noise as merit.

Multiplying by balls per match fixes all four and needs no new correction: finishers fall to
**0% of the top 20 and 6% of the top 50**, because fewer balls now means less, not more.

**[A55] Batting and bowling ADD.** 010 gave an all-rounder two independent rows and every
consumer took the better one, so Narine 2024 — 488 runs at a strike rate of 181 *and* a 69.7
bowling season — was carded at 69.7 with his batting discarded. Both impacts are already
measured in runs above par, so they need addition, not weighting. **123 of 1,689 player-
seasons score in both disciplines.** Narine 2024 is now **95**.

**[A56] Player of the Match enters the rating.** Cricsheet carries it on **1,234 of 1,243**
matches and migration 002 has stored it since the first load; the ratings ignored it. It is
the one **human** judgement in the pipeline — somebody who watched the game naming who
decided it. Priced at **12 runs per award per match played**, which is a conversion and
therefore a choice, written once in the view. Deliberately too small to carry a season
alone: Marsh's five-award 2008 gains 5.5 runs a match against a merit of 16.8.

**[A57] A REPUTATION term, and it is a game-design decision rather than a measurement.**
This is the only parameter in the project not derived from evidence about the thing it
scores, and it is recorded plainly so nobody later mistakes it for one. The brief is a game
people want to play, and a card rating Bumrah 37 for one poor season reads as broken to
someone who knows he is Bumrah — however well earned that 37 is by 4 wickets in 49 overs at
8.37.

Mechanically it is **A7 reinstated as a second shrinkage stage**: each season is blended
toward the player's other seasons, leave-one-out, at **REPUTATION = 0.45**. A46's removal of
A7 from the *first* stage stands — `player_season_impact` still shrinks toward the band
prior, which is still the right answer for estimating a season. This is a different claim
applied after the estimate is complete: a card is *"Bumrah, as of 2026"*, not *"Bumrah in
2026"*. Result: his range is **78 to 98** across eleven seasons rather than 37.6 to 92.9.

Two guards, both load-bearing:

- The career estimate is itself shrunk toward the league by **CAREER_N = 2** pseudo-seasons.
  Without it a one-season player is blended toward himself, i.e. not blended at all, and
  Tanvir 2008 — a fine season, but eleven matches with no career to appeal to — ranked
  **third of 1,689**, ahead of every Kohli and Gayle season. He now sits at 92.
- **The blend feeds `rated_per_ball` too, not only the display.** If reputation lifted the
  card without lifting what the engine plays, the match would contradict the rating inside
  one over. **Check 22** enforces this and was verified falsifiable: with the blend on the
  card alone, **1,689 of 1,689** player-seasons fail it.

**[A58] The display scale is 70–100, INTEGER, anchored on percentiles.** A44's 0–100 with a
mean of 50 is a statistician's scale; a game scale puts the floor where a weak card is still
a card. It costs nothing in honesty because the map is linear — every gap survives in
proportion, which is the whole of A44's argument against percentile.

Anchored at the **2nd and 99.8th percentiles** [corrected 2026-08-02, A74 — the high anchor
is now the **99th** percentile, not the 99.8th, after counting showed 82% of the deck reading
70-79 under the old anchor; see CLAUDE.md's A74 for the measurement] of blended merit, not at min and max: Gayle
2011 and 2012 sit far clear of the field, and anchoring on them compressed **55%** of all
seasons into a five-point band. On percentiles the spread is **19/40/26/11/3/1%** across the
six bands and four seasons reach 100. Integer rounding was asked for and makes ties common —
about **56 seasons per point** — which is accepted: a drafter sees fifteen cards at a time,
and the ordering underneath survives in `rated_per_ball`.

Top of the resulting list: Gayle 2011 and 2012 (100), de Villiers 2016 and 2015 (100),
Marsh 2008 (99), Russell 2019 (99), Kohli 2016 (98), Warner 2016 (98), Bumrah 2024 (98).

### 7.9 Versatility, and the top of the scale

**Migration 012. A view replacement, as 010 and 011 were.**

**[A59] An all-rounder is worth more than the sum of his two impacts, and the reason is the
DRAFT rather than the cricket.** A55 made batting and bowling add, which was the missing
half; it is still not the whole of what a dual contributor is worth. The template is what a
drafter actually solves — 15 cards into `keeper 1 / opener 2 / top_order 2 /
middle_or_finisher 3 / bowler 5 / open 2` — and a card filling a batting band *and* the
bowler slot relieves two constraints with one pick. Narine 2024 can be slotted at `opener`,
`bowler` or `open`; a pure opener of equal merit can only ever be one of those. None of that
flexibility appears in a sum of per-ball impacts.

Priced at **ALLROUNDER_RUNS = 5.0** runs per match at a full double share, scaled
continuously:

```
share = least(bat_balls_per_match / 18, 1) * least(bowl_balls_per_match / 24, 1)
```

**Continuous, not a threshold, and that is the point.** A cut at "three overs bowled and
batting enough" qualified **38 of the 123** player-seasons rated in both disciplines and put
a cliff through a continuum — Watson 2015 missed by **0.6 balls a match** while Watson 2011
cleared it. A33's floors and A43's cohort threshold are defensible because each sits in a
wide empty gap in the evidence; this quantity has no gap, so a threshold would be an
arbitrary line rather than a rule about evidence.

The two references are the full shares: **18 balls faced** is three overs and is also the
league's mean batting exposure (18.7), and **24 balls bowled** is four overs, the hard
maximum. A player doing both jobs completely scores 1.0; a specialist scores 0. Like A57
this is a declared game-design term and is written down as one.

Effect: Narine 2024 goes 95 to **99** at a full share of 1.00, Watson 2008 to **98** at 0.90,
Russell 2019 holds **99** at 0.58. Five of the top twenty are now dual contributors.

**[A60] The scale tops out at 99, not 100.** 100 reads as a perfect card and nothing in
nineteen seasons is perfect. Purely a display decision: the map stays linear on blended
merit and only the upper anchor moves, so every gap survives in proportion exactly as A58
requires. **Five seasons reach 99** — Gayle 2011 and 2012, Russell 2019, Narine 2024, de
Villiers 2016.

**A structural consequence of A54 worth recording rather than correcting.** A bowler may
bowl at most **24 balls** in a match; a top-order batter faces up to **43.6**. Bowling
exposure is therefore capped at about **55%** of batting's ceiling. That is true of the game
itself, not an artefact, so it is not adjusted for — and A59 partly offsets it for players
who do both.

## 8. Validation

Runnable scripts in `/validation` with clear pass/fail output.

1. Every delivery's `runs_batter + runs_extras` equals the source `runs.total`.
2. **[Replaced 2026-07-30 — the original was tautological.]** It read "every person
   referenced in `deliveries` and `appearances` exists in `people`", which five foreign
   keys already enforce; Postgres refuses the write, so the check could never fail. It is
   replaced by the two things the schema does *not* enforce: every batter, bowler,
   non-striker and dismissed player has an `appearances` row **for that same match**, and
   every `franchise_season_id` on a match's deliveries and appearances is one of that
   match's own two teams. Comparisons use `is distinct from`, not `not in`, because
   `team_a_fs_id` is nullable and `not in` would return null and read as a pass.
3. Legal balls per completed over equals 6, except where the innings ended mid-over and
   except the eight overs the source itself flags under A14. The exemption is only worth
   as much as the set it exempts, so the check also asserts the flagged set in the
   database is exactly the eight whitelisted overs, and that none of them holds six legal
   balls.
4. Every match maps to exactly two distinct franchise-seasons, both belonging to the
   match's season year.
5. No franchise-season contains a player with zero appearances for it.
6. Super over deliveries are excluded from every derived stat table.
7. Reconstruct and print full scorecards for five specific matches spread across 2008,
   2013, 2016, 2020 and 2024, to be checked by hand against public scorecards. **This is
   the check that actually matters — make the output readable.**
8. **Career leaderboards.** `--leaderboards` prints the top 10 run scorers and wicket
    takers for the plausibility read this check was specified for. Printing cannot fail, so
    the automated half asserts the three things a human skimming ten names would not notice:
    **Kohli leads the run scorers** (the only external anchor here — deliberately an
    ordering and not a total, because the margin is over 2,000 runs and no revision to a
    recent season can reorder it, whereas an exact figure goes stale; A22's lesson is that
    the claim must be the thing actually checked); **no name appears twice**, which is where
    a split `person_id` surfaces as one player wearing two rows and no foreign key can see
    it; and **every dismissal kind is classified** as bowler-credited or not, so a kind
    Cricsheet adds later cannot fall between the two sets and vanish from the wicket column.
    Currently Kohli 9,336 runs, Chahal 233 wickets, 10 kinds all classified. Chahal's lead
    is 7 wickets and is **not** asserted, for the same robustness reason.
9. No franchise-season rating uses data from any other season, any other competition, or
   any career aggregate except as a shrinkage prior. **Written 2026-07-31.** The wording
   predates there being TWO shrinkage stages — the band prior (A46) and A57's career blend
   — so the check polices the exception rather than restating it. It recounts `balls` from
   each rating's own franchise-season, and asserts A57's blend lies inside
   `[merit, career_merit]`: a convex combination can pull a season toward a player's other
   seasons and can never carry it past them, which is precisely what makes the career term
   shrinkage rather than leakage. **Falsifiable:** balls from a career aggregate fails
   **1,767 of 1,812** rows; a blend escaping its endpoints fails **1,016**.

**[A2] Checks 10 and 11 replaced.** The originals were tautological: any within-cell or
within-season standardisation forces those means flat *by construction*, so they could
never fail. These two bracket the shrinkage constant from opposite sides.

10. **Under-shrinkage test.** For players with consecutive seasons, does the shrunk
    season-N rating predict season-N+1 per-ball impact **better** than the raw season-N
    figure does? If not, shrinkage is too weak.
11. **Over-shrinkage test.** Measure within-player variance of ratings across a career. If
    a player's ratings have collapsed toward a flat line, shrinkage is too strong and the
    Kohli-2016-vs-2022 contrast the whole design rests on has been destroyed.

12. **[Rewritten 2026-07-30, A40. The original was a per-slot count and asked the wrong
    question.]** It read "every franchise-season has enough draftable players after the
    §7.3 gate to fill every slot type in the template", which cannot answer feasibility: a
    drafter is not served every franchise-season, they are served fifteen of them one at a
    time, and dedupe on `person_id` removes a player from every other card they appear on.
    Feasibility is a property of that sequence. **The check now runs the draft** — 300
    seeded drafts against each of three drafter policies — and fails if any of them
    strands. It reports the guarantee-off failure rate beside the result, because that is
    the number that says whether the guarantee is the safety net SPEC calls it. It reads
    the template from `etl.feasibility` so a retune moves the check with it — which it
    already did once, when A40 merged `middle` and `finisher`. Currently passes on the
    merged template: 100% completion on the guarantee, **0%/13%/20%** without it, thinnest
    slot now **`keeper` at 126 of 166**, which is `keepers_by_season.csv` and check 19's
    business rather than the template's. **Verified falsifiable** — emptying the finisher
    pool or the keeper pool strands 30 of 30 drafts while the unmodified deck completes 30
    of 30. Property-based on purpose: it follows the template rather than pinning today's
    numbers, so the assertion survives a retune and the reported figures move with it.

13. **[A2] Cohort offset era-drift diagnostic.** Check whether the pooled cohort offsets
    drift across eras. Pooling assumes "finisher" means the same thing in 2010 and 2024,
    and the Impact Player rule may have broken that. **If drift is large for a specific
    cohort, split that cohort's offset by era.** **Written 2026-07-31 and PASSES.** Three
    eras, split at 2015 and at 2023 for the Impact Player rule. Not a tautology:
    `centred_per_ball` is centred within *season*, which forces the league flat across
    seasons and does **not** force a cohort flat, so a cohort drifting while its league
    does not is exactly the signal. Fails only when drift is both real (3 sampling SEs) and
    material (0.05 runs/ball, roughly A41's entire cohort spread). Largest observed drift is
    **0.055 runs/ball for batting/middle**, and every cohort sits under 3 SE — closest are
    batting/opener at 0.89 of the bar and batting/middle at 0.78. **The material bar is
    currently inert**, recorded in the code the same way check 6 records its inert clause.

14. **[A15] Innings-skew diagnostic.** Compare mean rating for players whose deliveries
    skew to second innings against those who skew to first. **Systematic separation means
    the single first-innings state table is mispricing chases**, and the response is a
    second state table for innings 2 bucketed by required rate. This diagnostic is the
    trigger for building it. Do not build it in advance.

15. **[A19] `legal_ball` reproduces the source's own `actual_delivery`** for every
    delivery. This is the only check in the list that tests our reading of the source
    against the source's own answer rather than against internal consistency, so a
    mistake in classifying wides and no-balls cannot hide behind agreeing with itself.
    Currently exact on all 295,732 deliveries.

16. **Scheduled length is null only where §4.5/A17 says it must be.** Exactly 6 innings,
    all named in the parser's warnings. A null appearing anywhere else means the
    derivation rule has silently stopped matching the archive.

17. **[A22] Balls faced reproduces published strike rates.** Hand-entered reference
    figures for three 2016 season aggregates — Kohli 973 off 640, Warner 848 off 560,
    de Villiers 687 off 407. The two candidate predicates differ only by the no-balls a
    batter faced, which is small but never zero across a season, so a wrong predicate
    cannot coincidentally satisfy all three. This is the check that caught A22.

18. **[A4/6.4] An innings that lost ten wickets used exactly eleven batters.** The wicket
    count comes from `player_out_id`, a column the batting-position rule never reads, so
    this predicts the size of the order from outside the rule rather than restating it.
    Dropping the `non_striker` scan, or letting an Impact Player entrant take a twelfth
    position, both break it. Currently exact on all 227 all-out innings. Carries a bounds
    assertion on `squad_members` in the same check: no stored position outside 1–11.

19. **[A24] Every franchise-season offers at least one keeper.** *Recorded here 2026-07-30;
    it had been implemented since SPEC 6 and listed nowhere, which is exactly the drift this
    document exists to prevent.* This is a check on the deck rather than on the parse: the
    keeper slot in the XI has to be filled from somewhere, so a squad offering nobody to
    fill it is a card that breaks the game, not a statistic that is slightly off.
    **PASSES at 166 of 166 as of 2026-07-31** (A52). It failed at 140 for as long as
    `keepers_by_season.csv` was unfilled, and that failure was the block being visible
    rather than a defect — the last 26 squads took no stumping all season, so nothing
    inside the archive could ever have settled them.

20. **[A31] The state model covers all 80 states and reconciles with a fresh recount.** Two
    claims. *Legibility:* a state the archive has never seen is stored with `faced = 0`, not
    left out, because an absent row and a zero row mean different things to the simulator —
    "this table does not cover that" against "cricket has never produced that" — and only
    one is true, so the table says which instead of leaving it inferred from a missing key.
    *Freshness:* the fitting set is re-derived straight from `deliveries` and the stored
    totals must match, which is what makes this more than a restatement of the loader. It
    fails if the state model is left stale behind a reload, or refitted through a filter that
    has drifted from A28's `innings_scheduled_balls = 120`. Currently 80 of 80 states, 5 as
    explicit zeroes, 146,159 balls faced, 161 runs-remaining states.

**Check 6 came off SKIP on 2026-07-30**, when migration 007 gave it a derived table to
examine. It had been written to turn into a hard FAIL in exactly that moment rather than a
silent pass, and it did. Its assertion is now that **no delivery is both a super over and
inside the fitting set** — aggregation destroys provenance, so the exclusion has to be
checked where it happens, not on the aggregate. It also reports that `not is_super_over` is
**carrying no weight**: a super over has `innings_no >= 3` and a null
`innings_scheduled_balls`, so `innings_no = 1` and `innings_scheduled_balls = 120` each
exclude all 175 of them unaided. That is A21 working as designed — a positive test for a
known value excludes nulls by construction — and the redundancy is reported rather than
trimmed so nobody mistakes the explicit clause for the thing doing the work.

---

## 9. Out of scope for this phase

**The simulator and the draft loop were the first two entries on this list and were moved
off it on 2026-07-30.** Recorded rather than quietly deleted, because it is a change to the
phasing this document set. The reason is that §7.4's normalisation, A46's prior and A35's
`k` were every one of them settled on internal evidence, and a rating that nothing consumes
cannot be judged: the only external test available is whether the numbers play a match that
looks like cricket. They are specified in §10. Nothing in `etl` imports `game`, so the
dependency runs one way and the pipeline is exactly as testable as it was.

- Any web UI or Next.js app. **The API's session model is now specified — see §11** — but
  nothing is built.
- Authentication, leaderboards, daily challenge. **Deliberately deferred, not rejected**:
  §11's design is chosen partly because all three are additive to it.
- Any AI or LLM integration
- Any franchise logo, crest, kit colour or player photograph. IPL and BCCI marks are
  aggressively enforced and player likeness rights are live litigation territory in India.
  **Text only.**
  **[Overtaken by A145 and A151, recorded rather than deleted.]** A145 added franchise
  crests at the user's decision, on a non-commercial fan-site basis with no licence (see
  CREDITS.md). A151's team kits are a different thing and raise none of this: a name,
  monogram and colour the PLAYER chooses for their own drafted side, never a franchise's
  mark. Player photographs remain out.

## 10. The match engine

`uv run python -m game` drafts two squads off the real deck, picks two XIs and plays twenty
overs a side. It is the consumer §7's ratings were missing. It reads the stored §7.1 grids
and the `player_season_rating` view; it fits nothing and writes nothing.

**[A160] Two numbers per player per discipline, not one.** §10.2's single tilt could only
ever make a good batter score faster AND get out less, in a proportion fixed by the state.
Since A160 a ball is played as:

1. the state's dismissal ODDS times the batter's `bat_dismissal` times the bowler's
   `bowl_dismissal` (the view's `dismissal_multiplier`);
2. the run distribution on surviving balls tilted (§10.2's tilt, over runs alone) so that
   runs per ball faced move by `bat_scoring − bowl_scoring` (the view's `scoring_per_ball`).

Both are the season's own halves, season-centred, **not cohort-adjusted** (the engine
replays real states, so an opener's real dismissal rate is what it must reproduce) and with
**none of the card's extras** -- Player of the Match, the all-rounder term and reputation
stay on the card and no longer move a ball (this reverses A57's second guard; check 22 now
checks each side of the split separately). Measured over 536 batter- and 588 bowler-seasons,
how well the engine reproduces each season's real excess (correlation, before → after):
scoring 0.70 → 0.99, dismissals 0.53 → 0.98, economy 0.66 → 0.99, wickets 0.66 → 0.99.
§10.2 is kept below as the record of the single-number design and because its tilt is still
the instrument.

**[A163] The CARD is a blend, the engine is not.** A card's merit is 70% the season's
headline statistics against that season's peers in the same role (batting: runs per match,
strike rate, average; bowling: wickets per match, season wickets, economy) and 30% the
per-match impact described in §7. The engine plays the two halves above and never reads
the card. Migration 040 holds the weights; CLAUDE.md A163 the reasoning and measurements.

### 10.1 The outcome space

A ball resolves to one of eight things: a dismissal, or 0-6 off the bat. That is the whole
archive — 32 fives off overthrows and no sevens (§7.1's outcome guard) — so the space is
measured, not chosen, and it is the same seven columns `state_ball_outcomes` stores plus
the dismissal the same row counts.

Wides are drawn **before** the delivery and are not balls faced, so they do not advance the
over. Every other extra is a flat per-ball rate charged to the team and not to either
player. Both rates come from the §7.1 fitting set: **0.0343 wides per ball faced at 1.193
runs each**, and **0.0296 non-wide extras per ball faced**. They are league constants
because no rating in §7 is an extras rating — inventing a per-player one would be A23's
error in a new place.

### 10.2 The tilt

The state model gives a distribution per (over × bucketed wickets). A rating is runs per
ball above the league. The engine has to turn "this batter is +0.15 and this bowler is
+0.08" into a distribution, and it does it by **exponential tilting**:

```
q(x) = p(x) · e^(θx) / Z,   θ solved so that   E_q[x] = E_p[x] + bat − bowl
```

This is the minimum-KL distribution with the mean requested, which is the property that
matters: **it adds no information beyond the mean**, so the state's own shape decides how a
rating splits between more runs and fewer dismissals rather than a hand-written rule
deciding it. The dismissal sits in the same distribution at value `−wicket_cost(state)`, so
one θ moves both halves in the proportion the state implies. Solved by bisection on θ, which
needs no starting point because the tilted mean is strictly increasing in θ.

Three consequences worth stating, all pinned by `tests/test_simulator.py`:

- **θ = 0 is the identity.** With every rating at league average the engine reduces exactly
  to the state model, which is what makes §10.5 a real test rather than a tautology.
- **A zero stays zero.** The tilt multiplies, so it cannot invent a five off the bat in a
  state that has never produced one. An additive adjustment would not have this property.
- **An unreachable target saturates** at the nearest extreme instead of diverging.

### 10.3 Four named simplifications

Named because each is a place the engine is knowingly not cricket, and an unnamed
simplification is indistinguishable from a bug:

1. **No partnership, no fatigue, no set batter.** A batter's rating is the same on ball 1
   as on ball 40. §7 rates a season, not an innings, so there is no per-innings shape to
   consume yet.
2. **No captaincy.** `choose_bowler` gives the next over to whoever has bowled least, best
   bowler breaking the tie, and never twice running (a change of bowling when someone is
   being hit is the one reaction it has, §10.4, A239). A real captain saves his best for the
   death. Bowling order is a tactical layer and adding one before the engine underneath it
   has been read would bury the engine's behaviour under a policy's.
3. **No chase pressure.** The second innings uses the same first-innings grids and stops
   at the target. §7.1 fitted first innings only (A15) and there is no second-innings table
   to consume; A15 says one gets built if check 14 fires.
4. **Extras are a league constant** (§10.1).

### 10.4 The XI

Eleven from fifteen: the keeper first, then the five best bowlers, then the best bats.
**Five bowlers is the count rather than a preference** — twenty overs at a maximum of four
each is exactly five. The attack is *capped* at five for the same reason: `choose_bowler`
equalises workload, so an XI holding seven bowlers would give all seven three overs and hand
the best bowler in the side a quarter of his allocation, flattening exactly the rating
differences the draft is about.

**[A239] A sixth bowler, as a change and never in the rotation.** Real attacks use more
than five: over 1,902 full-length real innings only 19.9% used exactly five bowlers (65%
six, 14% seven), and bowlers beyond each innings' five busiest bowled 7.2% of overs. So
`attack()` also returns the next bowler in the same order (A203's: real volume, then
rating) as a **change bowler**. He is never chosen by `choose_bowler`'s rotation; he comes
on only through `change_bowler`, to take an over off a frontline bowler who has bowled at
least one over and is going at `CHANGE_ECONOMY` (11.0 an over, wides counted) or more,
never two overs running, at most `CHANGE_MAX_OVERS` (2) an innings. The over he takes is
the expensive bowler's: a frontline bowler counts an over taken off him as bowled for his
place in the queue (200,000 random rotations with overs taken off never left the frontline
unable to finish, so no further check is needed). No random draw is added, so an attack whose sixth never comes
on plays exactly the innings five would. A50's cap stands for the frontline; the sixth is
what the cap left out. A batter becomes a part-time bowler by being his side's sixth.
`CHANGE_ECONOMY` is **fitted** to the 7.2%, and `--validate` reports it as such: 8.1% of
overs and 20.3% of innings using only five, against the archive's 7.2% and 19.9%.

**What it does not reproduce, recorded rather than tuned.** Real overs beyond the five go
62% to the middle overs, 24% to the powerplay and 14% to the death, at 10.5 an over against
the five's 8.1; simulated, about 90% fall in the middle overs and they cost the same as the
frontline's. The powerplay share is low because the rotation gives every frontline bowler
an over before anyone has an economy to read, the death share because two overs are
usually spent by then; and the engine has no momentum, so a change bowler bowls to batters
priced like any others, where a real captain changes the bowling when the batters are on
top. Real sixth bowlers are also mostly bowlers (55%) and all-rounders (29%); batters bowled
only 16% of those overs, about 1.2% of all overs.

**The four-overseas rule is enforced on the KNOWN count and nowhere else.** A23 left 314
people with a NULL nationality, so the engine enforces a lower bound and reports how far
above it the truth could sit — `legal`, `CANNOT BE CERTIFIED` with the interval, or `NO
LEGAL XI EXISTS`. Both sides of a repair read A23 the same way: an overseas player may only
be swapped out for a **known domestic** one. Swapping in an unknown lowers the count this
code can see without lowering the count that matters.

Measured over 400 drafted XIs *while `nationality.csv` was empty*, known-domestic-only
against unknown-eligible: **legal 127 vs 118, uncertain 179 vs 224, no legal XI 94 vs 58**.
The strict rule certifies *more* XIs, not fewer — the loose one was manufacturing
uncertainty by design. **Since the file was filled (A51) the same 400 XIs read 312 legal, 0
uncertain, 88 with no legal XI**, so the uncertainty branch is now unexercised in practice
and the rule above is what keeps it that way rather than something to delete: the 13
disputed rows are still open and any future archive revision reintroduces unknowns.

**[A61] CLOSED 2026-07-31.** The 88 (94 before the nationality fill) were a real finding and
not an engine bug: **§1.1's draft template carried no nationality constraint at all**, so the
deck could deal a squad that could not be fielded. The draft now caps the **squad** at four
known-overseas players.

Capping the squad is stricter than the rule it enforces — a real franchise carries more
overseas players than it fields — and it is chosen anyway **because it makes legality
structural**: with four or fewer in a squad of fifteen, every eleven drawn from it is legal,
so no XI-selection path has to be trusted to find the legal one. Caps of five and six also
produce zero illegal XIs today, but only by relying on the selector, which is the
sequence-property mistake A40 already made once by counting slots instead of running the
draft.

Measured by running the draft: **400 of 400 XIs legal, 0 uncertain, 0 impossible**, and cap
4 had the highest rational guarantee-off completion of the three candidates — **99.0%**
against 98.4% at five and 97.6% at six. The cost is that the deal-time guarantee is no
longer inert: it fires on about **1.5% of rational drafts** against 0.0% before, worst
single pick one to two re-draws. That is a cap binding occasionally, which is what a cap is
for, and A40's firing table now records it as the one sanctioned increase.

`enforce_overseas` in the engine stays as a second net rather than being deleted. A revised
archive can reintroduce unknown nationalities, and A49's asymmetric repair rule is the only
thing that would keep the count honest if it did.

### 10.5 `--validate`, and what it does not cover

`uv run python -m game --validate` plays league-average innings — every rating zero, so
every θ zero — and compares them against the same 1,218 first innings §7.1 was fitted on.
3,000 innings, seed 7:

| | simulated | archive |
|---|---|---|
| mean total | **169.5** | **169.4** |
| of which extras | 8.5 | 8.5 |
| mean wickets | 6.0 | 6.1 |
| all out | 7.7% | 7.1% |
| **SD of totals** | **27.1** | **33.2** |

The first four are the check passing. **The fifth is the engine failing and it is recorded
rather than tuned away**: simulated innings are ~18% too tightly bunched. The cause is not
mysterious and is the same simplification four times over — every innings is played by
league-average players on a league-average pitch, so the between-team, between-venue and
between-day variation that widens the real distribution is absent by construction. Widening
it with a fudge factor would fit the number while making the engine less honest, and the
real repair is ratings on both sides, which is what the game supplies.

`--validate` is the engine's own arithmetic against the archive. It cannot check the tilt,
because at league average the tilt is the identity: `tests/test_simulator.py` is the other
half and covers what no aggregate can — that the tilt hits the mean it was asked for, that a
better batter both scores more and is dismissed less, and that the XI rules hold.


### 10.6 The first-innings Impact rescue [A323]

A side batting first may send its Impact Player on DURING the innings to rescue a collapse,
as real sides have since 2023 (39 of 293 first innings, 13%). At a fall of wicket a batter
already out goes off and the Impact Player bats next; no bowler is lost, since the man off
never bowled. What the side gives up is an Impact bowler for the second innings, so no
break-time decision follows (A78).

- **May** (`game.season.rescue_for`): the Impact Player is a batter, keeper or all-rounder,
  and the eleven keeps five bowling options with him on (the eleven's own plus his, A50's
  floor -- real sides did it with five). The keeper and anyone who bowls never go off. The
  human's own side in a solo season never rescues: its Impact Player stays the human's
  choice at the break. Everywhere else -- computer sides, rooms, the daily, careers -- it
  is automatic.
- **When** (`game.simulator._rescues`): from the second wicket, no later than the 18th
  over, when the engine's projected total (runs + `expected_remaining`) is under
  `RESCUE_BELOW` = 135, and he bats better than the man due in. 135 is FITTED: it gives
  14.4% of the first innings in which a side could (archive 13.3%), 14% of them at two or
  three down (archive 15%); the real median projection at a rescue was 150, but a real
  side does not swap every time it dips under a line and the engine does.
- Draws nothing, so an innings that never rescues is the innings it always was. The daily
  keeps no rescue before `web.daily.RESCUE_FROM`.

## 11. The session model

**[A62] Sessions are STATELESS and seed-based. Nothing is stored, and no account is needed
to play.** Ratified 2026-07-31, before any web code exists, because it determines the schema
and the API shape and is far cheaper to decide than to retrofit.

### 11.1 What forces the question

`run_draft` is a closed loop today: fifteen picks start to finish, with the drafter supplied
as a function (`rational`, `naive`, `random`). Nothing waits for anything. A website replaces
that function with a person, so the loop has to be broken open across fifteen HTTP requests —
and the partly-drafted squad has to exist somewhere between pick 3 and pick 4. That
"somewhere" is the session model.

### 11.2 The decision, and the property it rests on

The client carries **the seed and the choice indices made so far**. Each request replays the
draft from scratch and serves the next deal. The state string is `7-0.3.14` — seed, then
choices, in the open. **[A73, 2026-08-02] Each choice now carries a slot too**
(`7-3:4.0:12`, index then slot per move), since a pick is final the instant it lands rather
than arranged afterward — the "why unsigned" argument below is unchanged, it is exactly as
true of `index:slot` pairs as it was of bare indices.

**[Corrected 2026-07-31 while building it] The state is NOT signed.** This section first
called for an HMAC. Writing the replay showed there is nothing for a signature to protect:
every choice is an index into options the server itself dealt, so replay either lands on a
legal pick or the index is out of range and the state is refused. There is no privilege to
forge — a player can already ask for any seed, and the score is computed by the server from
the state rather than submitted alongside it. A signature would have protected nothing while
reading as though it protected something, which is worse than leaving it off. **It goes back
on the day a result outlives the request that produced it**, because a leaderboard would let
a client submit a state it never played.

Parsing is strict: an empty segment is malformed, not an omitted choice. `7-1..2` and
`7-1.2` must not be the same session, or two URLs silently mean one game and the first looks
like it lost a pick. Same instinct as A23 — a string we cannot read is not one to guess at.

This rests on the draft being fully deterministic given a seed and a sequence of choices,
which was **verified rather than assumed** before the design was ratified: **200 of 200
drafts replayed exactly** — same squad, same slot assignment, and the same sequence of
franchise-seasons dealt. The match is deterministic from the same seed too, so a whole
session reproduces end to end.

The RNG stream *does* depend on the choices, because a pick changes which cards remain
eligible and therefore how many re-draws the guarantee performs. That is why the choices are
part of the state and the seed alone is not enough.

**The state is a seed and twelve small `index:slot` pairs** (A73 — was fifteen bare
integers). It fits in a URL.

### 11.3 Why this one

- **No storage, no accounts, no migration.** The first playable version needs none of the
  three, and nothing in this section adds a table.
- **A URL is a reproducible game.** `/draft/8f3a2c` deals the same fifteen cards to everyone,
  forever. That is a sharing mechanic for free, and it is the same determinism the test suite
  already depends on.
- **Replay is cheap.** A full fifteen-pick draft replays in **3.3 ms**; a whole fifteen-request
  draft costs roughly **25 ms of CPU in total**. The deck is **1,689 cards over 166
  franchise-seasons** and loads once at boot in **3.8 s**, so it is held in memory and never
  re-queried per request.

### 11.4 The surface

Five routes, in `web/app.py`, and **nothing in them decides anything about cricket**. The
overseas cap, the deal-time guarantee, the five-bowler attack and the four-overseas XI are
all reached by calling `etl.feasibility` and `game`, never by restating them.

| route | |
|---|---|
| `GET /api/health` | deck size, for a load balancer |
| `POST /api/draft?seed=` | start a game; omit the seed for a fresh one |
| `GET /api/draft/{state}` | the current deal, or the finished twelve |
| `POST /api/draft/{state}/pick` | `{"index": n, "slot": s}` — **[A73] index into the deal's options, slot 1-11 or 12 (Impact); one move, final the instant it lands, no separate place route** |
| `GET /api/twelve/{state}` | the arranged twelve, and its overseas status |
| `GET /api/season/{state}` | fourteen league matches, the table, the playoffs |

`web/session.py` does the work, and it **reuses `run_draft` verbatim** rather than
reimplementing the loop: the human is injected as a policy that replays recorded choices and
then raises to pause. A second implementation of the draft would be a second place for A61's
cap and A40's guarantee to drift, which is what A19 refuses for columns and what check 12's
`TEMPLATE` import refuses for the template.

The match continues the session's **live** rng — player's draft, then opponent, then the
innings — which is the order `game.__main__` uses. Re-seeding for the match would have given
the API a different game from the CLI for the same seed with nothing to notice it; a test
pins it by comparing against exactly that mistake.

Measured end to end against the real deck: **1,689 cards over 166 franchise-seasons**, a
first deal of 24 options, a full fifteen-pick draft, a legal XI, and a scoreboard. The same
state returns an identical match on repeated requests, and the same seed deals identical
cards to different players.

### 11.5 What is deferred, and why it stays cheap

**Daily challenge** and **login** are explicitly later stages. Both are additive here rather
than a rewrite: a daily challenge is one shared seed per date instead of a random one, and
accounts only become necessary when a result has to outlive the request that produced it. A
`results` table arrives with the leaderboard and not before.

**[A102] Login CLOSED 2026-08-12.** `accounts` and `game_results`/`game_result_players`
(migrations 026-027) are exactly that `results` table, arriving ahead of a full leaderboard
rather than with one — see A102 in the decisions log for the full shape: email+password,
stdlib-only hashing and cookie signing, no login wall, and a save that is an explicit
client action gated on a unique `(account_id, source, natural_key)` constraint, never a
side effect of a poll or reload (A62 stands for every anonymous route unchanged). The
leaderboard itself, and the daily-challenge question below, remain open.

**The one thing to settle before the leaderboard, not after:** whether a deal is random per
player or shared per day. Random-per-player is played once; shared-per-day is compared and
returned to. It costs nothing now and is awkward to retrofit once URLs are in circulation.

## 12. The season

**[A63] The game is a SEASON, not a match.** One match was never the game: a drafted eleven
that wins once and loses thirteen had a good night, not a good side, and only a league
separates the two. Fourteen league matches, a table, then the playoffs.

### 12.1 The opposition is historical

Nine real franchise-seasons — Mumbai 2018, Kolkata 2024 — each fielding the best legal
eleven that squad could actually put out, drawn uniformly over the 166 exactly as the deck
is (A10). Better than nine synthetic drafts on its own terms, and it is also **the only
opposition this archive can vouch for**: every one of those elevens really took the field.

### 12.2 Fourteen matches on ten sides

Ten teams at fourteen matches each is 70 fixtures, and it needs each side to play five
opponents twice and four once. That makes the "plays twice" relation a **5-regular graph**,
which circular distances 1, 2 and 5 give exactly: two neighbours either side, plus the team
directly opposite. Distance 5 is the antipode and so names one opponent rather than two —
5 = 2 + 2 + 1 — which is the arithmetic a test derives rather than assumes.

It is also what a real fixture list does: near rivals twice, the rest once. Symmetric, so
no side gets an easier draw.

**Rooms play a different 5-regular graph (A176): the IPL's own two-group format.** Seats
0, 2, 4, 6, 8 form one group and the odd seats the other; distances 2 and 4 join every pair
inside a group and 5 joins each side to one team of the other group, so a side plays its
four group-mates twice, one cross-group rival twice and the other four once. Seats are
shuffled from the room's seed rather than taken in join order, and **with fewer than five
people every human side is placed in the same group, so every pair of people meets twice**
— which the circle above cannot do for four (no four seats are all 1, 2 or 5 apart). The
group stage is revealed matchday by matchday, the next fixture always the one whose sides
have been shown the fewest games. A room started before A176 keeps the circle and its old
reveal order, so a tournament in progress never changes; solo seasons are unchanged.

### 12.3 The table

Two points a win, one a tie. **Net run rate charges a side bowled out the FULL twenty
overs**, which is the competition's own rule and not a rounding detail: without it, 60 all
out in 12 overs scores a better rate than 60 for 4 in 20, and a side could improve its net
run rate by collapsing. Pinned by a test from both directions.

The one-point tie is now **reachable only by a match that is still level after five super
overs** (§12.3a). It is kept rather than deleted: the capped case is real, if vanishingly
rare, and the table still has to score it.

### 12.3a The super over

**Every tied match goes to one, in the league and the playoffs alike** — the competition's
own rule since 2019, and the reason it was worth changing: leaving a match drawn is the
departure from the real game, not the safe default.

One over a side, three nominated batters, the innings over on the second wicket, and the
side that batted SECOND in the match bats first. A tied super over is replayed, up to
`MAX_SUPER_OVERS` = 5; a match still level after that stays tied, which is the only way
§12.3's one point can now be earned.

**Super over runs count towards nothing but the result.** Net run rate, the journey card,
the Orange and Purple Caps and Season Analysis all read the match's own two innings, and a
super over's innings live somewhere else entirely (`Result.super_overs`) — so the IPL's own
rule holds here by where the objects are kept rather than by a rule anyone has to remember.
That is a silent property, so it has its own tests.

**Nominated off the batting ORDER, never off a batting rating**, and that distinction was
found by watching a real super over rather than by reading the code. `Card.bat` is
`rated_per_ball`; A65 rates every season that faced a ball and A66 shrinks a per-ball figure
on balls, so a man who scored one run off one ball can hold the highest batting number in a
twelve — a live season sent in P Parameswaran and Mustafizur Rahman ahead of Shikhar Dhawan
and Rinku Singh. The order already answers the question, with a decision the game has
already made (§10.4/A76), and it holds no per-ball quantity to be fooled by. The bowler is
the side's best by `attack()`'s own key, deliberately: a super over is bowled by the man who
would have opened the bowling.

**Priced as the twentieth over of an innings.** A super over's own loop index is always 0,
so an unpinned state would model six all-out slogging balls as a cagey opening over. The
archive's 34 real super over innings say 1.909 runs and 0.1771 wickets per ball against this
state's 2.109 and 0.1134 — but at 165 legal balls that separates almost nothing (the other
candidates in the same over are 4-5 wickets at 2.000 and 6+ at 1.620, 0.6 and well over one
standard error away), so the gap is **recorded rather than tuned**, and `game --validate`
carries a standing row for it. See A135.

### 12.4 The playoffs are the IPL's, not a bracket

Top four. Qualifier 1 (1 v 2), Eliminator (3 v 4), then **Qualifier 1's loser drops into
Qualifier 2 rather than out**, and the winner of that meets Qualifier 1's winner in the
final.

Reproducing that is most of what the league table is *for*. Under a straight semi-final
bracket, finishing first and finishing third are nearly equivalent; under this one, the top
two get a second life and the table is worth playing for.

### 12.5 What the deal shows

**The whole squad, not the takeable part of it.** A franchise-season is about twenty men, so
a list of only the pickable ones misrepresents the squad — Chennai 2010 would read as ten
players, and you could not see that it had Dhoni once your keeper was named. Everyone else is
greyed with the reason: *already drafted*, *overseas quota full*, or *no place open*.

**[Corrected 2026-08-01 — this section originally described a fourth reason, "the numbers,"**
**for an "unrated man," using McCullum's 92-ball 2008 as the example: "unrated... under A33's**
**hundred-ball floor."** A65 made that false — McCullum's 2008 is rated 83 and is a real Card
today, not a greyed-out plain record. A33's floor still exists, but only as an input to
*how* a season is estimated (its own evidence vs. a prior), never to *whether* it gets a
rating at all. **A71 finished the job**: the 4 of 3,337 squad members with literally zero
balls in either discipline — not "below a floor," but no evidence whatsoever — are rated too,
from their own career elsewhere or, lacking one, a shared arbitrary floor. There is no
"unrated man" case left in the archive as it stands today; the fourth greyed-out reason is
dormant rather than deleted, kept for the day a revised archive reintroduces a squad member
with no assignable discipline at all (A27's shape, not A33's).

Every squad member reaching a franchise-season's deal is therefore now a real `Card` — see
CLAUDE.md's decisions log, A65–A71, for the mechanism.

## 13. Season analysis

**[A104, added 2026-08-16.]** The post-tournament chart set, available in a completed solo
season and in a completed **`league` room only**. Read-only, on its own route in both cases.

**It required no schema change and no new storage, and that was verified before anything was
built.** Every number on the screen is aggregated from output the engine already produces:
`Result` carries two `Innings`, and each `Innings` carries an `over_log` of `OverSnapshot`s
— over index, bowler, and that over's own runs and wickets — built for §12's reveal
animation and then discarded. That log is Manhattan data. `game/analysis.py` reads it in
**1.4 ms over 74 fixtures**, against a season replay of ~2.7s that is already paid.

### 13.1 Phases

Exactly SPEC §4.8's own rule, not a definition invented for this screen: death is the final
25% of the innings' scheduled overs, `(scheduled_balls * 3 // 4) // 6`, which is over index
15 in a full twenty. Powerplay is the first six, middle is the rest. A different split here
would put the charts quietly at odds with every rating drawn on them.

### 13.2 The divisor a Manhattan needs

Aggregated across a tournament, an over's bar must be divided by **how many innings reached
it**, not by the fixture count — measured on a real season, only **100 of 148** innings
reach over 20. Without that divisor the last over reads as a collapse when it is really that
a third of the innings had already ended. `OverBar.innings` carries it.

### 13.3 Volume floors on the rate leaderboards

Economy and strike rate need a floor or they are won by whoever bowled two overs. The floor
is **half a league campaign (7 of 14 matches) at §12's own reference exposures** — 18 balls
faced and 24 bowled per match — rather than a round number. An earlier pass used 90/120 and
returned a best strike rate off 94 balls, under seven a match; at the derived floor the same
season returns a 367-ball campaign. Runs and wickets are totals, so they need no floor.

### 13.4 What it cannot show

**Spin against pace has MOVED OUT of this section — [A113] delivered it; see §13.6.**

Recorded here and in the module docstring so nobody looks for it: **dismissal kinds** (§10's outcome space is runs 0-6 plus wicket),
**boundaries and dot balls** (a batting card tallies runs and balls; `over_log` is per over),
and **wagon wheels** (nothing models shot direction).

### 13.5 Why not `final` or `cup`

A `final` is one match and a `cup` is three. A Manhattan over three innings is a scorecard
drawn sideways, and the phase splits would read as a claim about form when they would
actually be a coin toss. The route refuses both formats rather than drawing them.

### 13.6 Spin against pace, per phase [A113]

Economy, wickets and overs for each bowling style in each phase. The style reaches this
screen through a chain, none of which existed before: `people.bowling_style` (§6.3, filled
by A112) -> `Card.bowling_style` (selected in `load_deck`) -> `Player.bowling_style` (via
`to_player`) -> looked up per over from `Innings.bowling`. It is **not** copied onto
`OverSnapshot`: the innings already holds every `Player` who bowled, so a per-over copy
would be a second copy of one fact with nothing keeping the two in step (A19).

**An unknown style is its own bucket in every phase and is never folded into a real one**
(A23). It is not a hypothetical: 97 people bowled in the archive without ever reaching
§6.3's 30-legal-ball threshold, so `people.bowling_style` does not know them and never will
— measured at 109 of 2,826 overs, 3.9%, in a real season. The bucket is reported even at
zero, so "nothing unknown" can never be confused with "the bucket was omitted". Anything
that is not exactly `pace` or `spin` lands in `unknown` by whitelist, so a style string a
future archive invents surfaces to be noticed rather than being coerced into one of the two.

**The per-phase ECONOMIES are meaningful; the per-phase over SHARES are not, and this was
measured rather than assumed.** Real T20 puts pace on the new ball and at the death and
spin through the middle. This engine cannot reproduce that: `choose_bowler` gives the next
over to whoever has bowled least and knows nothing of phase or style — the deliberate
omission §10 already records. Measured over 74 fixtures: pace took **51.0%** of powerplay
overs, **58.5%** of middle and **53.5%** of death, every phase within four points of its
**55.1%** overall share, with individual bowlers appearing evenly in both the powerplay and
the death. So a share here describes the **style mix of the five-man attack**, not a
captain's policy, and the screen says so. Modelling a real bowling order is a separate,
unbuilt tactical layer; if it is ever built, this table is what would show it working.

## 14. Booting without the database

**[A107, added 2026-08-16.]** The application reads the deck and the fitted model from
`data/deck_snapshot.json.gz`, a committed build artefact, rather than querying at startup.

**Why it could not be optimised in place.** The `deliveries` aggregate inside `load_deck`
**executes in 106 ms server-side** and takes **620-1510 ms wall clock**. The cost is
round-trip latency to a remote Neon, not the query, so an index or a materialised aggregate
would buy almost nothing. Cold boot measured **7.51s** (connect 1.7 + deck 4.4 + model 1.4);
from the snapshot it is **0.02s**.

**A consequence, not just a speed-up.** The whole solo path — draft, season, analysis,
twelve, meta, health — now touches no database at all. Only rooms and accounts connect, per
request, as live state requires. §11's stateless design stops being a description of the
session model and becomes a property of the process.

### 14.1 What is frozen

The model is stored as its **query results** and rebuilt through
`game.simulator.build_model`. `Grid` and `Costs` are constructed objects carrying their own
§7.1 fallback caches; freezing those would freeze a derived thing, and a later change to the
A37 walk would be silently ignored by every reader of the file. Cards are stored directly,
being flat and already carrying the final `positions`.

### 14.2 Two ways it goes stale

- **Against the database** — somebody re-runs `etl.impact --write` and forgets the snapshot.
  The dangerous one: the file still loads perfectly and the site serves **old ratings**.
  Guarded by validation **check 26**, and identically by `tools.snapshot_deck --check`;
  both call one shared comparison rather than two that can drift.
- **Against the code** — a `Card` field is added. Guarded by construction: `Card(**fields)`
  raises, and the loader falls back to the database.

### 14.3 The fallback

A missing, corrupt, wrong-version or schema-mismatched snapshot degrades to the database
path. The worst case is therefore slow, never wrong, which is what makes the whole thing
safe to ship. `/api/health` reports `source` so the two are distinguishable from outside —
the fallback is silent by design and would otherwise be invisible.

## 15. The auction [A136]

A second way to build a side. Ten franchises, **₹120 crore** each, **eighteen bought and
twelve played**, the twelve picked once before the season. Phase 1 (this section) is the
engine and its tuning; the page, retentions/Right to Match, and rooms follow as later
phases and will extend this section rather than replace it.

`game/auction.py` is pure: a function of the deck, a seed and what the human decided.
Money is held in **lakh** as integers.

### 15.1 The catalogue

One season of every player is drawn at random per auction (so "which Kohli" varies), then
**192 domestic and 68 overseas** draws are listed (170/90 until A291), **each passport shared
out by batting band** -- top 21.5%, middle 16%, finisher 21.5%, tail 41% (`BAND_SHARES`, so
41/31/41/79 domestic and 15/11/14/28 overseas) -- the strongest of each band, and where a
band runs short the strongest of the rest. [A291] Strongest-first listed ~29 middle-order
batters for 30 places and 132 tail-enders for 50, because finisher and middle-order seasons
rate lower across the archive. The floor and both sets panels show what is still available
in each band and how many of those are rated 85+ (`band_supply`). **The split is by
nationality, not by rating alone**: ranked as one pool the catalogue came out 60% overseas,
every squad filled its six overseas places by mid-auction, and 95 overseas lots went unsold
while two teams had nobody domestic left to buy. Lots run in sets as the real auction does —
a marquee set of twelve, then batters / all-rounders / keepers / pace / spin in turn, twelve a
set, order drawn within a set. Everybody not listed is **the register**, which only the fill
round draws on.

### 15.2 The rules

| | |
|---|---|
| Purse | ₹120 cr (ratified, not tuned) |
| Squad | 18, at most 6 overseas; the twelve at most 4 (`order_errors`) |
| Base price | ₹30L to ₹2 cr by card rating, the real tiers |
| Increments | ₹5L below ₹1 cr, ₹10L to ₹2 cr, ₹20L to ₹3 cr, ₹25L above |
| Rounds | main, then one accelerated pass over the unsold, then the fill round |

**A bid is legal only if afterwards the team can still (1) afford every empty place at ₹30L
and (2) form a legal twelve from its squad plus the best possible future buys**
(`twelve_feasible`). Eighteen-then-twelve brings position MATCHING back — A73 could delete it
because its squad was its twelve, and this one is not — and it stays exact and cheap because
A76 gives every card one of four batting bands: Hall's condition over sixteen band subsets,
inside a small dynamic programme over (bands, overseas, bowlers, keeper). It is checked
against an independent brute-force solver.

**The fill round** gives any team still short a player at ₹30L, fewest-players first, from
the unsold lots and then the register. It records every player it hands out and any team it
cannot finish. It is a net: measured below at 4 auctions in 100 with no human.

### 15.3 Two bidding styles, one number per lot

A computer team's ceiling for a lot is fixed before the lot opens and never depends on what
the human does to that lot; every tie-break inside a lot is a hash of (seed, lot, price,
leader). So raising your limit only EXTENDS the bid log you have already seen, and a human
clicking step by step plays the same game as one who sets a maximum up front — their last bid
IS their maximum. The whole human decision per lot is therefore one integer, and an auction
replays from a seed plus those integers (§11's shape). A test pins the property, and breaking
it (letting a CPU tie-break see the human's ceiling) fails it.

### 15.4 The computer teams

Ceiling = value(rating) × need × money-per-place pressure × personality × loyalty × noise,
capped by the purse reserve and by **25% of a purse (₹30 cr) for any one player**. **The cap binds the computer teams only** (ratified by the user): a human may pay any price the reserve rule allows, and outbids a capped computer team by a single increment.
`value = A × e^(K × (rating − 70))`, **one curve per format** [A142]: open `(120L, 0.08)`,
mega `(80L, 0.13)` — see §15.10. Need rewards a missing keeper, bowlers short of
seven, and thin batting bands; personality is aggressive / balanced / value; a franchise pays
15% more for its own former players. **All declared game-design constants**, set by
`tools.auction_calibration` against measured targets, not by feel.

The cap is load-bearing, and the sweep says why: without it, the only curves that spent the
purses sent stars to ₹65–106 cr, over half a purse on one man, and those teams then limped
through the fill round (up to 79 fills per auction).

### 15.5 Measured (100 auctions per row)

| human | stranded | illegal twelves | fills / auction | spend | top price | median | ρ(rating, price) |
|---|---|---|---|---|---|---|---|
| none | 0/1000 | 0/1000 | 0.04 | 91% | ₹29.9 cr | ₹3.98 cr | 0.86 |
| never bids | 0/1000 | 0/1000 | 18.0 | 83% | ₹29.9 cr | ₹3.95 cr | 0.87 |
| all-in on stars | 0/1000 | 0/1000 | 13.0 | 92% | ₹30.2 cr | ₹4.23 cr | 0.87 |
| careless | 0/1000 | 0/1000 | 0.37 | 91% | ₹29.9 cr | ₹4.00 cr | 0.86 |

About two players per auction reach the ₹30 cr cap. Sales: 5% under ₹1 cr, 27% ₹1–3 cr, 45%
₹3–8 cr, 16% ₹8–15 cr, 7% above. The strongest and weakest computer twelves differ by 2.5
rating points. ~0.35 s per auction.

**Not yet checked against the real auction**, and the comparison is deliberately deferred:
with no retentions every team spends a full ₹120 cr on eighteen, so prices here sit above a
real mega auction's by construction (the real one's purses are cut by retentions first). The
external check belongs with the retentions phase, when the two economies are comparable.

**One known unrealism, recorded rather than tuned:** only 4% of sales are at the base price,
far fewer than a real auction, because every team arrives with a full purse and no
retentions. Also recorded for phase 2: a lot averages **31 bids**, which is fine when a
maximum resolves it instantly and too long to click through one step at a time — the page
must compress computer-only bidding.

### 15.6 The page [A137]

`/auction`, single player. The state is a string and the URL hash carries it, exactly like
the draft (§11): `A{seed}-{SHORT}-{token}.{token}...`, one token per decision in the order
the engine asks — a ceiling in lakh, `0` to pass (runs folded to `zN`), `pSET` / `pall` to
pass a set or everything left, `fN` for a fill-round choice, `t…` for the twelve. Every
request replays the auction from scratch (~0.3 s).

**An open bid is a commitment.** Bidding without closing records `450o`: the human is shown
the bidding that follows and may go on only by RAISING. A bid can never be lowered or
withdrawn, so there is no way to see how far the computer teams would go without having bid
that far oneself — the real auction's rule, and the only thing that stops the preview being
a free look. Letting the lot go closes the open bid where it stands. A bid that would lead
at the end closes itself. The computer teams' ceilings never leave the server.

**Both bidding styles are presentation over one protocol.** Live mode posts the next price
against an 8-second countdown that, on expiry, lets the lot go; limit mode posts a maximum
and closes it in one request. The server cannot tell them apart and does not need to.

**The season plays against the franchises you bid against**, not nine historical sides:
`web.season_session.replay_season` recognises an auction state, builds your twelve and
each computer team's best legal twelve, and hands them to the same league and playoff code.
Its rng is seeded from the auction (`auction-season:{seed}`). The journey card, Season
Analysis and saving all work unchanged; a saved auction season is recorded as `solo`, whose
natural key (the state) already distinguishes it, so no migration was needed.

**Skipping the whole auction is not an exploit**, which was measured rather than assumed
once the fill round turned out to offer good leftovers (Malinga at 86, Smith at 84) for ₹30L:
over 40 auctions a human who never bids averages a twelve of **79.6** against the computer
teams' **84.8** and finishes **last of ten every time**.

### 15.7 Retentions and Right to Match [A138]

A **mega auction** (state prefix `AR`) adds the real 2025 retention phase and Right to Match;
an **open auction** (`A`) keeps §15.1–15.6 exactly, so a state saved before this existed
replays unchanged. New auctions default to mega.

**Retentions.** Before the auction every team may keep up to **five** players from its OWN
franchise's nineteen seasons — one season per person, chosen by the team — at the real
capped slabs in the order kept: **₹18, 14, 11, 18, 14 cr**. The real rules add two
uncapped places at ₹4 cr; the archive carries no international-cap data to say who is
uncapped, and a ₹4 cr place open to anyone would keep a 99-rated season for a sixth of his
price, so that place is left out rather than approximated. The human keeps first, so a
legend two franchises share is theirs if they want him; kept players never reach the
catalogue. Computer teams keep their best seasons rated 90+, up to 5 / 4 / 3 by personality.

**Right to Match.** Unused retention places become cards (retentions + cards = 6, as in
2025). A card belongs to the franchise **the lot's season was played for**, so a Deccan or
Kochi season has nobody to come back for it. After the hammer the holder may play a card;
the winner makes **one** final raise; the holder matches it and takes the player, or the
winner keeps him at the raised price. A card is spent only when it is matched. A computer
holder plays and matches up to 5% above its own ceiling.

**Measured against the real 2025 mega auction** (40 auctions, no human):

| | ours | 2025 |
|---|---|---|
| retained | 37 players, ₹557 cr | 46 players, ₹558.5 cr |
| auction spend | ₹563 cr | ₹639.15 cr (182 sold) |
| mean price | ₹3.94 cr | ₹3.51 cr |
| top price | ₹17.7 cr (max ₹22.8 cr) | ₹27 cr |
| overseas share of sales | 28% | 34% |
| RTM cards used | 11.3 of 22.9 | 8 of 14 |

The 5% Right to Match premium was chosen here: at 25% cards were used ~17 times an auction
and matched 88% of the time. Our top price runs lower because the franchises retain most of
the 99-rated legends before the auction starts, and our squads buy eighteen, not twenty-five.

**The prompt shows the bidding that led to it.** The engine keeps the lot's bids on
`Auction.current_bids` while it decides the lot, so a replay paused at a Right to Match
question can play the exchange before asking — the same bids recorded for the lot once it
is answered, which a test pins.

### 15.8 Auction rooms [A139]

A room can play an **auction** instead of a snake draft (`rooms.game = 'auction'`,
migration 033). It is always the ten-franchise **league**: humans choose franchises in the
lobby, and every franchise nobody chose is a computer team that bids for real — not a
historical squad dropped in, as a draft room's filler is, because in an auction the other
teams are rivals for the same players. Open auction only for now; retentions and Right to
Match in rooms are phase 4b.

**The same room machinery, a different resolve.** One shared move log, rebuilt from scratch
on every request (`web/room_auction.py`, cached per room, seed and move count), with
anything overdue resolved by whichever request arrives next. A lot is a sequence of events
rather than one number, because several people bid against each other:

- `bid` names the price it raises to, and a bid against a price already beaten is refused
  as **outbid** (409) rather than applied to a room it no longer describes;
- after every human event the automatic bidders reply at once — every computer team, from a
  limit fixed when the lot opened, and every human who set a **limit** — so every person in
  the room sees the same exchange;
- `pass`, `pass_set` and `pass_all` take a human out of this lot, this set, or everything.

**A lot closes the moment every human is done with it** — passed, set a limit, leading, or
unable to buy — which the log alone decides, so it needs no recorded move. Only a close
forced by the clock is recorded (`close`), because time is the one input the log lacks.
Without the early close, 260 lots at fifteen seconds each is over an hour. Measured live:
two humans passing on everything resolved the rest of the auction in one ~3 s request.

**The clock, ratified by the user: 15 seconds a lot, and a bid tops it back up to 10.**
[Corrected 2026-10-02, A158 -- this said "plus 5 for every bid", which the user found let a
rapid bidding war push the deadline out to minutes.] A bid sets the deadline to
`max(deadline, now + BID_WINDOW)`: it never adds, so a lot never shows more than 15 s, and
every bid still leaves everyone at least 10 s to answer it. In an auction
room `rooms.turn_started_at` holds the current stage's DEADLINE (epoch seconds), not a start
time. The fill round gives each human 20 s a choice and the twelve 90 s; running out applies
the suggestion (the best remaining player, the strongest legal twelve).

After the auction the room is `complete` and the existing match phase takes over unchanged:
`rooms.room_sides` returns each seat's twelve (a human's chosen one, a computer team's best),
which is all the league, playoffs, squad review and journey card ever read.

Migration 034 widened `rooms_status_check` to allow `'auctioning'`, which 033 missed — see
A139 for how, and `tests/test_room_schema.py` for the guard that now stops it recurring.

### 15.9 Mega auction rooms [A140]

`rooms.game = 'mega'` (migration 035) is an auction room with §15.7's retentions and Right to
Match. The host chooses Mega or Open when creating an auction room; Mega is the default.

**Retentions, everybody at once, SEALED, 90 seconds.** Each human keeps up to five of
their own franchise's seasons at the slabs, without seeing anyone else's picks. A legend two
people both claim goes to **the franchise with his better season** — the higher-rated of
each franchise's own seasons of him, whichever season either side asked to keep; ties to
the higher-rated season claimed, then a hash of the room's seed [A141]. The loser keeps the
rest of their picks in order, so their slabs close up and the lost place becomes a Right to
Match card; they are told who took him. The computer teams keep theirs only after every
human is done, from what is left. (Until A141 the first to submit won, which rewarded speed.) Running out of time keeps **what
a computer team would keep for that franchise** (`cpu_retain`), not nobody: a player who
steps away should still get their legends.

**Right to Match, 15 seconds a decision.** The engine's own `_right_to_match` runs unchanged;
a room only supplies where each human answer comes from (the log), and pauses when one is
missing. Who is asked follows §15.7 exactly: the franchise the lot's season was played for
decides whether to play a card, the winner makes the one final raise, the holder matches or
not. Running out means no card, no raise, no match. Everyone else keeps watching the floor
(`rtm_watch`), with the bidding that led to the hammer and whose decision it is. A human who
skipped to the end is never asked, as single player's `pall` declines every card.

### 15.10 One valuation per format [A142]

The two formats are different economies, so the computer teams value players on different
curves. Both are measured against the real 2025 mega auction (182 sold for ₹639 cr, ₹27 cr
top, 2 sold above ₹25 cr and 3 above ₹20 cr, mean ₹3.51 cr):

| | ₹25 cr+ | ₹20 cr+ | top | mean | spend |
|---|---|---|---|---|---|
| open, before (shared curve) | 6.3 | 10.2 | ₹30 cr | — | 91% |
| **open, now `(120, 0.08)`** | 0.6 | 3.5 | ₹24.5 cr | — | 75% |
| mega, before (shared curve) | 0 | 0.3 | ₹17.9 cr | ₹3.95 cr | 93% |
| **mega, now `(80, 0.13)`** | 1.2 | 2.8 | ₹27.0 cr | ₹3.70 cr | 90% |

**The open format's inflation was structural**: ten teams each holding a full ₹120 cr and no
retained star, twice the money the real 2025 teams brought to the auction. A per-player cap
only piled prices up under the cap (eight at ₹20–22.5 cr), and discounting a second star left
every team's FIRST star expensive. The only change that produced real prices was valuing
players lower, and the honest cost is that open-auction computer teams now leave about a
quarter of a full purse unspent. Mega went the other way: retentions already take the legends
and the money, so its curve is steeper to bring the top back to ₹27 cr.

**Changing the curve changes every replay.** An open-auction state saved before this plays
out differently now (different computer prices behind the same human decisions), and an
auction room in progress could find a recorded bid no longer matches the price. Accepted:
auctions are hours old at most and none is stored beyond its room's 24-hour life.

### 15.11 Sound [A143]

The auction floor has sound, on both the single-player page and a room: a paddle knock for
each bid (higher for your own, throttled so a long war rattles rather than stutters), a
soft tick at 3, 2 and 1 seconds of any countdown, a double gavel knock and a low thump for
SOLD (with a chime when you are the buyer), a dull knock for UNSOLD, and an attention chime
when a Right to Match question is yours. All synthesised with the Web Audio API: nothing to
license or download. An auctioneer's voice announces each sale ("Sold! Rashid Khan, to
Chennai Super Kings, for 29 crore") through the browser's own speech synthesis, preferring
an Indian English voice. Sound and voice are separate switches on the floor, remembered per
browser; browsers allow no sound before the first click, so nothing plays until then.

### 15.12 The trade window [A174]

An auction room may open a **trade window** between the fill round and the twelves. Ratified
by the user:

- **On or off, decided before the auction starts.** The host chooses it when creating the
  room and may change it in the lobby; it locks when the auction starts (`rooms.trades`,
  migration 044). Off by default.
- **People only.** Trades are between the humans in the room, never with a computer
  franchise. A single-player auction therefore has no trade window: there is nobody to
  trade with. A room with fewer than two people skips the window.
- **One player for one player, no money.** Each player keeps the price his old team paid.
  A retained player who is traded stops counting as retained.
- **Two trades per team** (`TRADES_PER_TEAM`), and a player who arrived in a trade cannot
  be traded on.
- **Both squads must still be legal afterwards**: no more than six overseas players, and a
  legal twelve still available (`twelve_feasible(squad, 0)`, the exact test).
- **An offer goes void when either side completes another trade**, because the squads it
  was made against no longer exist. A seat may have at most three offers open at once.
- **The window lasts 120 seconds** (`TRADE_SECONDS`) and closes early when the host closes
  it, when everyone has said they are done, or when no two people can still trade.

Moves, in the room's one shared log: `offer` (names both players by person id, never by a
place in a squad, since squads change), `answer`, `withdraw`, `ready`, `trade_end` (host)
and `trade_close` (the clock). Before sending an offer the page asks the server what the
swap would do (`GET .../auction/trade-check`), which returns the reasons it would be
refused, or the change to both sides' best twelve in rating points per player.

Every completed trade is announced to everyone in the room, with both crests, both players,
a sound and the auctioneer's voice. Trades already completed when a page loads are not
replayed.

**Measured before it was built** (a pilot of 2 auctions per configuration, so indicative):
the best one-for-one trade that leaves the other side's twelve no worse improves a twelve by
about **+0.5 rating points per player**, against a 2.5 (open) to 3.5 (mega) spread between
the strongest and weakest auction twelves; a trade strictly better for both sides averages
about **+0.2**. Many acceptable trades free a star benched by the overseas cap. The fuller
20-auction run was stopped once the user ruled out computer trades, since its remaining
question (how generous a computer team should be) no longer existed.

### 15.13 The fill round's screen [A174]

The fill round shows every option the rules allow (up to 250, was 40), as cards that can be
filtered by role (batters, keepers, all-rounders, bowlers), by where the player bats (A76's
four bands), by overseas, and by "fills a gap" (a keeper or a bowling option the squad still
lacks), and sorted by rating, batting position, role, name or season, grouped under headings
for the last two. The cap was raised because forty best-rated options can hold almost
nothing a squad needs: in one measured room the first forty held **1 keeper and 1 domestic
player**, against **8 and 86** in the full list. The index sent to the server is always the
option's place in the full list, never its place on screen.

### 15.14 The auction told as a story [A232]

Four pieces, all worked out from the auction (and, for the verdict, the season) every time a
page asks -- nothing stored, no random draw, no bid or sale changed. `game/auction_report.py`
is pure; wording is chosen by hashing the auction's seed with the fact. Single player and
auction rooms share every builder.

- **The morning-after paper** (`morning_after`): up to eight clippings in *The Fine Leg
  Gazette* -- the record sale, the longest bidding war (the record lot excluded, so it is not
  told twice; 20+ bids), the steal and the splurge, your headline signing (your dearest win
  under the hammer; a side that won nothing says so), the best player left unsold (and whether
  the fill round picked him up), a Right to Match, and who spent the most and least. Nobody is
  quoted and no player is given a pronoun. Opens by itself the moment the last squad fills
  (`GET /api/auction/{state}/report`, `GET /api/rooms/{code}/auction/report`), and from a
  button on the twelve and waiting screens after that.
- **A price is judged against this auction, not a curve.** `fair_price` is the median paid in
  the same auction for players rated within 2 points (at least five such sales, the fill
  round excluded). A steal is the cheapest player rated 85+ at 0.6x that or less; a splurge
  the dearest at 1.75x or more. Measured first: the computer teams' value curve is no market
  price -- the median sale went for 1.29x it in an open auction and 0.71x in a mega one -- and
  the best steal of an auction sits at a median 0.42x the going rate. Over 30 auctions a
  format the steal appears in 27-28, the splurge in 23-28.
- **Every squad ranked** (`squad_report`) by its best twelve's face value per player, with
  where it is strongest and weakest (its batting and bowling rank of ten) and depth worth
  knowing (one wicketkeeper, no bowler to spare). Ranked, not graded: the ten best twelves of
  one auction sit 1.7-5.4 rating points apart (median 3.4).
- **The board's brief** (`board_brief`, `judge`): three targets from the seed and the
  franchise -- one squad (win back two former players under the hammer, two wicketkeepers,
  three spinners, or in an open auction a 95+ player), one money (finish with ₹5 cr, pay no
  more than ₹15 cr for one player, or in an open auction spend ₹90 cr), one season (reach the
  playoffs, or 1 in 4 finish in the top two). A squad target is set only when the catalogue
  holds enough players to meet it; fill-round buys do not count toward a "win under the
  hammer" target. Shown beside the squad on the floor, judged when the auction ends and again
  after the season. **Story only**: it changes nothing. Squad and money targets can always be
  met by deliberate play; the season target cannot be promised.
- **The season's verdict** (`season_verdict`; `GET /api/season/{state}/verdict`,
  `GET /api/rooms/{code}/auction/verdict`): the league's bargain (of its 30 biggest
  contributors by runs plus twenty a wicket, the cheapest buy -- not a retention, not a
  legend), your best buy (of your better half by contribution, the most done per rupee),
  your most expensive flop (of your three dearest who played, one in your side's bottom half),
  your squad with a Player of the Match tally by the career's own rule, and the brief judged
  against where you finished. Super overs count for nothing here, as everywhere (A135).
- **The floor's whispers** (`whispers`): short lines in the sold feed, each the first time it
  becomes true -- the first three teams to spend half their purse, the first two to fill
  their overseas places, the first two still without a keeper once 40% of the lots are gone,
  a run of three unsold lots (three times at most), a new longest fight after the first ten
  lots, and the accelerated round. About eight an auction.

### 15.15 The IPL 2027 auction hub [A324, A326]

`/ipl-auction-2027`, written as plain HTML by `tools.build_auction_hub` from the mini-auction
preset (`data/mini2027.json.gz`, A297) and the Almanack's compare file. No database and no
network, so its `--check` gate runs anywhere; re-run it after `tools.snapshot_mini`. Shown
rather than written (A326):

- **A stat strip:** the date with a countdown in Indian time, money to spend, places,
  overseas places, released players back in.
- **Ten team cards of identical shape:** purse left, places, overseas places, must buy,
  money per place, six need meters (`game.auction_hub.NEEDS`) and the retained squad.
- **The needs:** top order, middle order, finishers and keepers against `game.auction.need`'s
  own targets at the team's squad limit (at 25: 6, 4, 6, 3), checked against `need` itself by
  a test; pace and spin against the league's median retained count of specialist bowlers
  (bowlers and all-rounders of that style), rounded up -- the engine's own bowling target
  counts part-timers and finds almost nobody short.
- **Released, and where they fit:** the players released after IPL 2026, grouped by the need
  they fill (gloves, then batting band, then bowling style), each with his 2026 line in the
  discipline he is there for and the three teams most short of what he does -- never his old
  team, and never a team with no overseas place for an overseas player.
- **No full list** until the official register (3 December), and **no ratings** (A298).

- **What every team needs** (A327): each team card's "View analysis" opens that team's section of
  `/articles/what-each-team-needs`, an article written by hand whose every number is
  `tools.article_figures`' (via `tools.article_auction`), 2026 ball by ball.

Still to come: Predict the Auction and the real register's import (3 December), and live
sales on 16 December.

### 15.16 Watching an auction room [A345]

Ratified 2026-12-03. In a **Pro** auction room (any of the three auction games; its host holds
a pass, A311) the host may run the auction without playing in it, and anyone with the code may
join to watch at any stage, with a name and no account. Watching is free for the viewer.

- **A watcher is never a seat.** `rooms.spectators` (migration 067) maps a watcher's id to
  their name; watchers are not in `room_players`, so the snake order, the franchises, the
  auction's "every person has passed" rule, team sides and saved results never see one.
  Written only by its own one-column statements, never by the room's full save, and joining
  bumps no `version`.
- **The host without a seat** ("Host without playing", lobby only) gives up their seat, so
  ten people can play; any legend they chose goes with it. They keep every host control:
  start, pause, skip a player, a set or to the end, close the trade window, start and pace the
  matches, Play again, Run it back. They cannot bid, keep players, answer a Right to Match or
  pick a twelve, having no team. Taking the seat back needs a free one. Pro cannot be turned
  off while the host is watching; turning it off ends everyone else's watching. An auction
  cannot start with nobody seated.
- **At most 20 watchers** (`WATCHERS_MAX`), the host not counted. Each polls every 2 seconds
  rather than every second, the same lock-free read a seat makes.
- **What a watcher sees:** the floor (every bid, the price, the leader, the clock, every
  team's purse), any team's squad on demand (`GET /api/rooms/{code}/auction/squad?team=`,
  fetched when the followed team buys, never added to the poll), the sets lists, every match
  animated, the paper and Season Analysis. Not: a bid box, a brief, private trade offers, a
  verdict on buys, a saved result. A mini room shows no ratings to a watcher either (A298).
  Watchers appear to others by name only; a watcher's id is never sent to anyone else.
- **The data is not gated, only the feature.** Anyone with a room code could already read its
  state through the API with no id; that is left open (decided with the user), so the pass
  decides who gets the watch screen, not who can read the raw data.

Watch links are `/rooms?watch=CODE`. Draft rooms cannot be watched.

### 15.17 The accelerated auction by nomination [A370]

A 2027 mini room's host may name the set after which the accelerated auction starts (in the
lobby, or during the auction until that set is reached; "Off" keeps the re-run of every
unsold player). From then on no set is called in turn:

1. **The host's call.** Open a window of names with a time limit (2, 3, 5 or 10 minutes), or
   finish the auction. Untimed for the host, with a fallback after 5 minutes: names open
   by themselves (3 minutes) the first time, the auction finishes after that.
2. **Names.** Each person names up to 15 players not yet in any squad: anyone in a set after
   the cutoff, and anyone who went unsold, in this or an earlier round. Sealed: nobody sees
   another person's names, only how many are done. The whole list is saved on every change,
   and the list saved when time runs out counts; the window closes early once everyone is done.
3. **The computer franchises** name the players they would bid on at all (a ceiling at or
   above the base), most wanted first, at most 15 and at most their open places -- worked
   out when the window opens, so never from what the people named.
4. **Bidding.** Every name once, in the official calling order, on the ordinary clocks.
   Round 1 is labelled `accelerated`, round 2 `accelerated-2`, and a bid or pass names its
   round, so a late move never lands on the same player named again in the next round.
5. **Again or finish.** The host asks for more names (step 2 again) or finishes; the fill
   round then completes any squad under 18.

Moves: `accel_at` (a control move the replay leaves out; the latest counts, accepted only
while every lot played so far sits at or before it), `accel_open {w, secs}`, `nominate {w,
names, done}`, `nom_close {w}` (the clock), `accel_finish`. No migration: the lobby choice is
the room's first move, kept by Play again.

## 16. Team kits [A151]

A drafted twelve is a mix of franchises, so it has no crest. It wears a **kit** instead: a
team name (1-24 characters), a monogram (1-3 letters or digits, drawn in capitals) and one
of twelve palette colours. The kit is drawn wherever a crest would be -- the live
scoreboard's team panel, the league table, results rows, the scorecard, the toss screen and
the journey card -- and the side's colour tints the scoreboard exactly as a franchise's
does.

**Colours.** The palette's twelve base hues are hand-picked (web/kit.py). Each is turned
into the same three shades a crest carries -- `team`, `deep`, `ink` -- by the one
derivation the crest build uses (web/colours.py), so a kit and a crest of the same hue are
indistinguishable in treatment. A badge draws its monogram in `ink` on `deep`, the pairing
guaranteed to clear 4.5:1.

**Where a kit lives.**

| Mode | The side's identity | Stored in | Set from |
|---|---|---|---|
| Solo draft, daily | the player's kit | the browser; the account when signed in (migration 036) | finished draft screen, profile |
| Draft room | each seat's kit, seen by every seat | `room_players.kit_*` (migration 036) | lobby, squad review |
| Auction, solo or room | the franchise | nothing new | -- |

A signed-in account's kit wins over the browser's. An account that has never had one takes
the browser's on sign-in, so a kit chosen before signing up is not lost. **A kit never
enters a draft state**: that string is the replay contract and a saved game's natural key
(§11, A102), so putting cosmetics in it would make one season saveable twice.

**Rooms.** A seat that never chose a kit wears a default computed on read -- its name, its
initials, and the first palette colour nobody else wears -- so an unconfigured room still
shows every side distinctly. Two seats may never share a monogram (refused with a reason);
colours may repeat. Kits lock when the host starts the matches, because a drafted side
plays under its kit name and monogram (`room_match._sides_with_pid`) and must be named the
same way on every replay of the tournament.



## 17. Puzzle games [A182]

The site grows beyond the simulations into short daily puzzles built from the archive. They
share one foundation and none of them touches the database at runtime.

**Facts, not cards.** The draft and the auction ask about a player-SEASON; a puzzle asks
whether a PERSON ever did something. `game/puzzle_facts.py` holds one row per person (804
today) -- franchises (the 15 canonical, never the era's display name), calendar years, the
overseas and keeper flags, career runs and wickets, the best season for each, and four
counts the deck lacks: hundreds, fifties, four-wicket hauls and sixes, read from
`deliveries` with super overs excluded. It is frozen to `data/puzzle_facts.json.gz` (29 kB)
by `tools.snapshot_facts`, whose `--check` compares it with the archive. "Played" means
batted or bowled (A27); a substitute fielder is not a player here.

**Bingo** (`game/bingo.py`, `web/bingo_routes.py`, `/bingo`). A 3x3 grid: three franchises
down the side (each with 60+ players), three criteria across the top (a franchise with 45+
players, or one of fifteen career facts). Each cell wants one player who fits both. Rules,
ratified before building: **nine guesses in all, a player may fill one cell only, a filled
cell closes, a wrong guess costs a guess and nothing else does.** A cell scores
`round(100/sqrt(n))` for its `n` valid players, so a grid is won on its hard cells; rarity is
the cell's own answer count, not a "% of players who picked him", which needs a results table
and is deliberately left until there is a reason to build one.

The generator **rejects rather than repairs**: a grid is kept only if every cell has 3+
answers and at most two have 4 or fewer. Measured over 14,000 random draws, 83% pass, there
are about **205,000** distinct playable grids, and a typical cell has 22 valid answers.
A grid is a pure function of its seed (`random.Random(f"bingo:{seed}")`, never `hash()`); the
daily seed is the UTC date's ordinal (about 740,000) and practice seeds start at 10,000,000
so the two never collide. The game is stateless like the draft (A62): the client holds the
guess list, each move sends it, and the server replays it. State lives in `localStorage`
(the guess list, and the days a daily was finished, from which a streak is computed by A130's
rule). **No account, no table, no migration.** The share line is built on the server and
names nobody (A129): `🟩` a cell filled, `🟪` a rare one (5 or fewer answers), `⬛` empty.
Names are the archive's initials form ("V Kohli"), so a search is by surname.

**Guess the Player** (`game/guess.py`, `web/guess_routes.py`, `/guess`, A183). Find the mystery
player in eight guesses. Any player who has appeared may be guessed; each guess returns eight
tiles against the mystery man: **teams** (the clubs shared, shown as crests), **role**,
**country**, **bowling** (pace, spin or doesn't bowl), **debut season**, **last season**
("Active" for 2026), **career runs** and **career wickets**. A tile is `match`, `close` or
`miss`; a number tile also carries an arrow toward the mystery player's value. Close means a
season within 2, runs or wickets within a quarter of the answer but never tighter than 100
runs or 10 wickets. A value the archive does not hold is `unknown` and is never a clue (A23);
batting hand is not a tile because `people.batting_hand` is empty for every player.

The mystery is drawn only from players with `runs + 20*wickets >= 1000` and three or more
seasons (197 today). A daily seed walks a fixed shuffle of that pool, so no player returns
before all have had a day; practice seeds draw at random. Same stateless shape as Bingo: the
guess list is the whole state, each move replays it, the mystery is named only when the
puzzle is over, and the share line is one row of squares per guess with no names.
Browser-side helpers shared by both games live in `web/static/puzzle.js`.

**Common Ground** (`game/ground.py`, `web/ground_routes.py`, `/common`, A188; it replaced Teammate
Chain, A184, whose `/chain` address now redirects). Two well-known players are shown and, in four
minutes, you name everyone who was a teammate of BOTH. A teammate is the same franchise in the same
season (`PlayerFacts.squads`), and the two seasons may differ: he can have played with one in 2010
and the other in 2016. Each find scores 100, each wrong guess costs 20 (never below nothing), and
finding the whole set earns 1 point per whole second left. The pair is drawn only from pairs whose
FULL set holds 4 to 8 players, at least three of them well known: measured over the 19,306 pairs of
the 197 well-known players the median pair has 17 common teammates and a quarter have 30 or more,
which nobody can name in four minutes, so 3,037 pairs (about eight years of dailies) qualify, and
every member of the set, fringe players included, is a valid answer. A miss says how it missed
(played with only one of them, or neither). The clock is the page's in anonymous play: each guess
carries its milliseconds since the clock started and the server checks only order and the limit;
a ranked attempt (A188 phase 2) takes its times from the server. Same stateless shape as the other
games: the move list is the state. The original plan for Teammate Chain ("link A to B in the fewest
steps") was measured and dropped (74% of pairs share exactly one bridge); the endurance chain that
replaced it was in turn replaced by this.

**Puzzle results** (`game/puzzle_results.py`, `web/puzzle_results.py`, `web/puzzle_routes.py`, migration 046,
A189). The first persistence the puzzle games have: `puzzle_results` (one row per account, game and day, by
primary key) and `puzzle_picks` (the correct answers each voter, signed in or not, put in each slot, which rarity
reads). A signed-in player's finished daily is submitted as its MOVES, replayed server-side against the day's
puzzle, and the replayed outcome is recorded; the score is the game's own (Bingo `100/sqrt(n)` per cell, Guess the
Player 100 per guess left, Name the XI 100 per man less 20 per mistake, Common Ground as above). Common Ground's
timed attempt is clocked by the database, not the page: Start stamps an open row, each guess is stamped on
arrival, and a clock that runs out unobserved is finished by a sweep at the limit. Only the day's own daily
(or yesterday's) is ranked; signed-out play is unchanged and unranked.

**Leaderboards** (A190). `/api/puzzles/board/{game}` serves a day's board for each game and for `overall`: more
points, then the quicker, then whoever finished first. The overall board scores each game as a share of the day's
best in it, out of 100, and sums the games a player finished (a perfect day is 500 since Three to Make, A196;
it was 400 with four games). Boards are public; they are
computed in Python from the day's finished rows when read, so a rarity adjustment (A191) never leaves a stored
number stale. The Puzzles hub shows them as tabs and each game's finish screen shows its own.

**Rarity** (`game/rarity.py`, A191). A correct pick few other players made earns a bonus of up to 50 on top of the
base score; one everybody made earns none. A slot earns nothing until 20 players have been counted in it, so a
small sample never moves a score. In Bingo the share is the part of the players who filled that cell who chose
this answer; in Name the XI and Common Ground it is the part of the day's players who found it. Signed-out
players' picks are counted (under a browser id) and never ranked.

**Badges** (`game/badges.py`, A192). Fourteen (thirteen until A196 added "Bang on"), derived from a player's finished dailies each time they are shown
and never stored: streaks of 7, 30 and 100 days; a perfect Bingo grid; Guess the Player in two guesses or fewer;
a full Common Ground set, and one inside 90 seconds; the full XI, and a flawless one; an exact Three to Make; every
daily that existed on that day finished on it (four before `TRIO_FROM`, five after, so an earlier slam stays earned);
25 and 100 puzzles finished; and a pick fewer than one player in twenty made. Each shows the day it was first won
and progress toward the rest. They are on the profile page, from `GET /api/puzzles/me`.

**Three to Make** (`game/trio.py`, `web/trio_routes.py`, `/trio`, migration 048, A196). A daily target -- a
total of one stat, rotating day by day through IPL career runs, career wickets, career sixes and runs in a
player's best single season -- and ninety seconds to pick three different players whose figures add up as close
to it as possible. Every player who has appeared is a valid pick. The target is always the sum of three real
well-known players (the guessing pool, each above a per-stat floor), so an exact answer exists; the figures stay
hidden until the trio is locked in. **Ranking is by distance, then rarity, then time**: rarity breaks ties and is
never added to anything, because measured over 300 targets an exact answer is never unique (median 3,336 exact
trios for career runs among all 804 players, tens of thousands for wickets and sixes), so a distance-only board is
a tie for first. Hundreds, fifties and four-wicket hauls were measured and left out: millions of trios hit any
target. The stored score is a 0-1000 closeness (1000 exact, down by the miss as a share of the target, rounded so
any miss is below exact), which is only what the overall board puts beside the other games. The ranked attempt is
clocked by the database as Common Ground's is; the trio held is sent on every change, so a clock that runs out
with a full trio held counts it at the limit and anything less is no answer. A refresh of the facts mid-season
changes that day's target for anyone who starts after it; stored scores do not move (the board reads them).

**Name the XI** (`game/xi.py`, `web/xi_routes.py`, `/xi`, A185). A famous match's scorecard with
the names blanked. Each blank keeps the man's batting position and his figures that day; name the
side. Five mistakes end it; a player who played for the other side is a mistake that says so.
The matches are the 18 finals (a final is the last match of its season by date), every match with
a century, and every super-over match: 149 matches, of which 254 sides have an unambiguous XI.
Before 2023 the archive names exactly the 11 who played; from 2023 it names a twelfth who may not
have taken the field, so only a side where every man named took part is used (and is then the "12
who played"). `participated` is not the XI -- it misses a fielder who neither batted nor bowled.
Facts format 4 holds the sides (`PlayerFacts` unchanged); `clean_side` and `scan_deliveries` are
pure so the rules and the clues are tested without a database. Same stateless shape as the other
puzzle games; the daily walks a fixed shuffle of the 254 sides.


## 18. Navigation [A186]

Draft and Auction lead. The top bar is `Draft, Auction, Career, Almanack, IPL Auction 2027, Rooms,
Puzzles` (Career replaced Records in A201, the Almanack took Daily's place in A315, and the IPL Auction
2027 hub was added at the user's request in A327, marked out in gold as the season's one event; it
should leave the bar once the auction and its aftermath are over). A new game is still a card on the
Puzzles hub, never a new top-level item. (This paragraph listed the A186 bar until 27 November 2026,
two changes after it stopped being true.) On the home page Draft &
season and Auction are the only large tiles; Rooms and the daily challenge are a smaller row; the
puzzles are one strip. The puzzle games (Bingo, Guess the Player, Common Ground, Name the XI, the
Flashback quiz) share a second bar that appears on their pages only, and `/puzzles` is a hub that
shows which of the four daily puzzles are finished today and one streak across them. A day counts
toward that streak if any daily puzzle was finished on it. Progress is kept in the visitor's own
browser (each game under its own key), so the hub needs no account and no request beyond today's date.


## 19. Name and identity [A187]

The site is **Fine Leg XI**, at **finelegxi.in**. Its name and address live in `game/site.py` (Python) and
`SITE_ORIGIN` in `web/static/common.js` (browser), kept equal by a test; share lines and links name the real
site rather than the host a page is served from. The logo is one transparent master in `assets/brand/`; every
served brand image (emblem, full logo, favicons, install icons, maskable icon, link-preview image) is built from
it by `tools.build_brand`, and `--check` is a deploy gate. Brand images are content-stamped in the pages like
scripts, because they are cached for 30 days under their own name.


## 20. Build a Career in the papers [A228]

A career is told in newspaper clippings from a made-up paper, *The Fine Leg Gazette*
(`game/press.py`). Each season records its newsworthy FACTS (`SeasonRecord.press`: numbers and
names, never words), and a fact becomes a clipping each time a page asks, so better wording
improves every career already played. A match makes the papers for a hundred, a hat-trick, a
five-wicket haul, 70 or more at a strike rate of 200, 50 runs or three wickets in a final, or a
playoff won as Player of the Match; a season for a debut, a move, a mega auction, a title or a
lost final, a cap, a first captaincy, an injury, a first 90+ grade, an ambition reached, and the
last IPL season of a real long-serving teammate (the archive's own last season for him, never
within two seasons of the archive's end). An edition is at most five clippings, the most
newsworthy first. Real news from around the league (new, returning, absent and renamed
franchises, seasons played abroad, mega auctions) is read off which franchises the archive has
each year and never names a champion, since the season you play is simulated.

Rules the clippings keep: only your own player is quoted; a real player is named only for what
the scorecard shows; your player is never given a pronoun; templates are chosen by hashing the
seed with the fact, so no random stream is touched and no match result can change; no AI call.
A final is datelined at the real final's city; a league clipping at the home city of the side
that batted first, and at none in a season played away from home grounds.

Player of the Match is the winning side's best by runs, strike against par, wickets at 20 runs
and overs under par (both sides when a match stays level after the super overs). On the archive's
own scorecards this rule picks the real award in 68% of 1,218 decided matches; 97.6% of real
awards went to a winner.

At creation a player may also choose a shirt number, a home town, a celebration and up to three
ambitions; none of it touches a match. When a career ends it asks once where the player went
next (`w{i}`), the last clipping; a checkpoint from before A228 is never asked.


## 21. Playing for your country [A229]

After each IPL season of a career the selectors read it (`game/national.py`). An uncapped
player may be called up, a player in the side keeps his place or is dropped, and a dropped
one may be recalled, each at a rate MEASURED from the international archives against every
real IPL season of a player in the deck, banded by the season's card (70-79, 80-84, 85+):
for Indian players a first call-up 7 / 27 / 49%, keeping the place 65 / 86 / 97%, a recall
9 / 25 / 46%; overseas players, picked mostly on home form, 31-50%, 87-92% and 22%.
Internationals in the following window are drawn from the measured deciles. An Indian career
plays for India; an overseas one for the country it chose at creation, and a career from
before this has none. A cap is worth money: an uncapped player is retained at the real 2025
uncapped price (Rs 4 cr) and valued at 0.8 of a capped player in offers and at a mega auction
(the 0.8 declared). The verdict uses its own random stream and moves no match; at a mega
auction the changed price can change which club buys you. Measured against the real record,
54% of comparable real players were capped and 85-88% of simulated careers are, because
simulated careers are longer and better than the real cohort; recorded, not tuned.


## 22. A career told as a story [A230]

No choice in Build a Career is worded in numbers. Each answer carries a line in the voice of
somebody at the club, and the season card tells what happened in sentences, each marked ▲, ▼
or neither by the engine itself; Rating and potential stay on the player card, but nothing
explains their movement in points.

Before each season the player meets one card, a decision made in the off-season: a new coach,
a mentor (a real teammate), the captaincy, a rivalry with a real star, a sponsor's shoot that
clashes with camp, a trade the club has agreed (a real IPL trade needs the player's yes), a
debutant asking to shadow a senior player, the national board managing workload (a player in
his national side), a league back home (overseas), a fitness programme (a veteran) and one more
season (late). A card that does not fit the season (a trade for a player not staying, in a mega
year, or in a squad season) gives way to another. A quiet pre-season is rare.

During the season, at most one thing happens to the player, set off by a match that really
happened and asked about before the next: a hamstring, a side strain or a stress fracture (a
fast bowler), the papers turning on a poor game, a row after a hammering, a collapse that asks
someone to drop anchor, a bad over at the death that asks a bowler to take it on, a family
wedding, or a slump read off his last three matches. An answer can keep him out of the next
matches, move his form for a while, set a call he keeps for the season, give him the death
overs, change how the club sees him, or cost something for good. Injuries keep A226's rates
per career, now as one chance a season by role.

**[A250] A newcomer is left out only when his form says so.** In his first two seasons at a
club a player may still lose a block of league matches to selection (team balance, rotation,
the overseas combination, a rest), its length drawn from what real newcomers missed (A216).
The block waits: it starts at the first league match after one where his last three matches
are in the worst third of his kind AND his season so far is in the worst quarter, from his
fifth match on. A player who never reaches that loses nothing to selection, and a captain is
never left out this way. Illness, a family matter and international duty fall where they are
drawn, since they have nothing to do with form.

**[A251] Your player has his own batting number and rises to it.** He debuts at the foot of
his batting band (top order 3, middle order 5, finisher 7) and moves up one place each time
his Rating clears a mark (80, then 84) in a season that was not poor, to the band's home
number (1, 4, 6). It moves between seasons only, one place at a time. A place he has earned
is kept: he moves back down only past his peak, in a poor season, with his Rating ten below
his best. Every club bats him at his number and arranges the rest around him, and an Impact
Player never moves him. A keeper or all-rounder goes by his band; a player in the tail is not
pinned.

**[A255] The band, and the peak rung.** A keeper's or all-rounder's band is his CEILING spin's,
the player he can become, not his start's (the start keeps its own numbers; only where he bats
moves). A career begun before keeps its start's band. A middle-order batter whose Rating clears
90 moves up once more, to No. 3, and a finisher to No. 5 -- the place in each band that faces the
most balls. A promotion counts the same in every band, so the middle order's and finisher's
second mark (84) still keeps them at 4 and 6, and the peak is a third mark on top. It is earned
and lost like the others.

The club's view of the player (its standing) is hidden and never a number. It rises and falls
with his answers and starts again at a new club. A club that trusts him keeps him in the side
through one poor season, retains him a little below the usual bar at a mega auction, and its
dressing room may ask him to lead; one that has soured does not offer to keep him. Some answers
start threads a later season remembers: a mentor's last IPL season, a youngster he helped who
became a star (from the archive), and a feud with the papers that comes back the next year.
Answers to incidents are moves (`i{n}`) like key-moment calls, so a career stays a pure function
of its seed and moves.


## 23. Changing role on the coach's offer [A238]

A player can change job during a career, and every change is an OFFER FROM THE TEAM COACH that
he may turn down (`t{i}` moves, like any other answer). An opener or middle-order batter can
become an all-rounder and then a full-time bowler; a spinner or fast bowler can move up the
order and become an all-rounder; an all-rounder can become a full-time bowler. A FULL-TIME
BOWLER bowls his four overs every match and keeps his place in the batting order: an
all-rounder who is never rested from the attack (an all-rounder bowls in about six matches in
ten). A batter can also be asked to keep wicket (below). Finishers and keepers do not
otherwise change role.

The way in is a TRIAL SEASON. From the second season to the tenth, a player still in the role
he was created in has a declared 25% chance a season of the coach offering one, at most twice a
career: a batter bowls as an all-rounder for a season (picking seam or spin if his start never
bowled), a bowler bats at five to seven and keeps bowling. The trial is judged on the new
discipline alone, against that discipline's regulars of the same simulated season, and needs
real volume (60 balls bowled, five innings). If it was not a poor season in that discipline --
clear of the bottom 30%, the way back's own bar, so a trial never passes at a level that would
send a full-time player back -- the coach offers the job full-time before the next season;
otherwise he goes back to his old one. (Eased from halfway up at the user's request: over 494
trial seasons, 9% cleared halfway and 21% the bottom 30%.) An all-rounder needs no
trial: the coach offers him four overs every match (a full-time bowler's job) when his bowling was in the top 40% of the
league's, or when his batting fell to the bottom 30% while his bowling held in the top 60% -- the
archive's own pattern, where an all-rounder becomes a bowler when his batting fades rather than
when his bowling shines. Turned down, that offer is not repeated the next season.

Where he bats follows the job: an all-rounder or full-time bowler made from a batter keeps his
place in the order, one made from a bowler bats in the band his club's squad is weaker in that
season [A255] -- the middle order (3-5) or five to seven, judged by each band's best regular
batter's batting value, ties to five to seven -- and is coached by that band's best batter; an all-rounder who
becomes a full-time bowler bats where he did. The
discipline he took up starts from his own start card's numbers in it, or, where it has none,
from the pooled level of those like him (real part-time bowlers for a batter, the finisher
band's below-floor level for a bowler -- A48's rule, never league average), and grows each
season in the role toward a SECOND CEILING: a third spin, from the seed, among the real seasons
of that job better than where he starts. It never runs ahead of his body: it declines with him.
A full-time bowler's way back reads his bowling, and takes him back to bowling when the side
needs him. A passed trial counts as a season of that growth, so a full-time switch does not start the new
skill again from scratch. A poor season in the new discipline (the bottom 30%) and the coach
sends him back one step -- except in his first full-time season in the new job, which is the
coach's to give: a poor one is not yet the end.
Every threshold here is declared game design. A season in a changed role keeps its role, so a
career legend is carded in the role his best season was played in.

**The side's need [A246].** The coach is far more likely to ask (60% instead of 25%) when the
club you join that season needs the job done: a batter whose twelve, without him, has fewer than
five regular bowlers (150+ balls, the engine's own rule -- such a side bowls him anyway as its
change bowler), or a bowler whose twelve has fewer than five regular batters. The offer says
why. Saying yes to a side that needs you builds leadership; saying no costs the club's standing
and some leadership. With no need the offer, its chance and its answers are exactly as before.
The archive does NOT say real sides behave like this -- real squads cover a weak attack with
all-rounders, not batters (2.2% of overs from batters in the weakest-attack quartile against
1.7% in the strongest) -- so the reason is the game's own engine, not realism.

**Taking the gloves [A255].** An opener, middle-order batter or finisher still in the role he
was created in may be asked, from his second season, to keep wicket, when the keeper his club
would pick is outbatted (A160's batting value) by five or more of its regular batters and by
him: true of 36 of the 166 real squads. The coach asks on his own stream at 15% of such seasons,
once a career at most (lowered from 35% and twice at the user's request, once measured). Saying yes is for good: no trial and no way back; he bats where he did,
never bowls again, and is offered no bowling trial. His side keeps him behind the stumps, and its
own keepers are picked, if at all, as batters -- as a career created as a wicketkeeper-batter
now is too (before, he kept only when his card outranked the squad's own keeper). The engine has
no keeping skill, so the change is one of selection only. Every constant is declared game design.

**A teammate breaks down [A247].** In a batter's season (opener or middle order, where a trial
could follow next season), one league match may bring a breakdown: one of his side's five
frontline bowlers pulls up after one, two or three overs and bowls no more, and the batter bowls
the overs he had left -- with his own bowling, or the pooled level of real part-time bowlers if
he never bowled. The match row and the season card say so ("Z Khan pulled up after two overs
against Kolkata Knight Riders, and you bowled the rest of his spell: 1/14 in 2 overs"). The next
pre-season the coach, who saw it, offers the bowling trial for certain, naming the match: warmly
after a good spell (a wicket, or under ten an over), doubtfully after a bad one. It is an
ordinary trial offer and counts toward the two a career. The chance is **6.5% of eligible
seasons**, set at the archive's upper bound: in full-length innings a regular batter took the
ball after a regular bowler stopped at two overs or fewer by the fourteenth in 53 of 818 regular
batter seasons, and that counts tactical changes as well as injuries. It is drawn on its own
stream. With no breakdown, a match plays exactly as before (`play_innings`' `breakdown` is None
in every other mode).

## 24. Who your player becomes [A245]

Every choice in a career makes something of the player, for good. Four TRAITS, each a number
from -3 to +3, never shown as a number -- the player card shows words ("An aggressive
player", "Steely in big games"), and a season card says when one moved a whole level:

- **Temper**, calm to aggressive. A STYLE, not a value: an aggressive batter scores faster and
  gets out more often, an aggressive bowler takes more wickets and costs more, along the
  trade-off a key moment's call already uses (A204, `TRADE_SLOPE` measured from the state
  model). A full step is a third of a key-moment call; a fully aggressive player plays every
  match as one attacking call. It does not move the Rating.
- **Nerve**, how he plays in must-wins, make-or-breaks and playoffs, and only there.
- **Work**, 1.5 Rating points a step for good, added AFTER the career's arc is capped at the
  ceiling: the one way past the potential shown, and the Rating shows it.
- **Leadership**, no change to how he bats or bowls. A leader (two steps or more) keeps his
  place through one poor season and is asked to lead the side.

A move is CERTAIN -- the choice decides it, never a coin flip -- and lands from the next
season. Every option of every card either moves a trait or has a concrete consequence
(matches, money, standing, the career clock, the armband), or is marked neutral and says in
its hint what it protects; a test holds every card to that. The hard path usually costs this
season (a rebuilt technique, a missed camp) and builds the player; the comfortable answer
protects the season and often costs something later. Key-moment calls build temper too: three
the same way make a step.

A teammate who teaches passes on his style, read from his own real numbers that season
projected onto the same trade-off: a mentor who took the game on makes you lean aggressive.
When the coach offers a trial in a new discipline (§23), the squad's best regular bowler of
that style (or its best batter at five to seven) comes with it, and the new discipline grows
toward the player HE was that season where that is better than where you start.

**Captaincy** pays off where the archive can back it, and nowhere it cannot: a captain is never
dropped at a make-or-break; his club pays 10% more to keep him and offers to retain him a
little below the usual bar; each season as captain builds leadership, and taking the side into
the playoffs builds nerve. It never makes teammates play better.

**Cards that make sense.** A captain meets a dressing-room row as the captain (a team meeting,
a quiet word, or letting it go), is never asked to "back the captain", and makes his case to
the coach rather than to himself. A mentor is offered only to a player still growing, no more
than nine seasons in, rated under 88, and only when the squad has someone rated at least three
above him. Nobody rebuilds the technique of a veteran or of a player rated 88 or more. A card
that does not fit gives way to one that does.

The guardrail is measured, not argued: on paired careers (`tools.career_traits_report`), all
the right choices lift a peak Rating about five points, all the wrong ones lower it, and a
careless player lands close to a career with the traits switched off.

## 25. Phase specialisation, in Build a Career only [A248]

Your player leans toward a phase: he scores faster (or concedes less) in the powerplay or at
the death than his own average, and a little less elsewhere. **Only runs lean.** Measured in
the archive first: a real player's lean in economy and scoring carries over between seasons
and between the odd and even years of a career (r about 0.25-0.35), while his lean in wickets
or dismissals carries over not at all (r about 0). The true spread of a real lean is
0.045-0.073 runs a ball.

- **Where it comes from.** `etl.phase_skill` measures every real player's career lean
  against his own average, each season against that season's par in the phase, shrunk by
  pseudo-balls MEASURED from the split-half covariance (600-1,200 by phase). It is frozen to
  `data/phase_skill.json.gz` (`tools.snapshot_phase`, with `--check`). Your player's lean is
  the two real players behind his spins, `t` of the way from start to ceiling.
- **The coach.** From the second season, on its own stream (30% a pre-season, twice a career),
  when he has no other offer, the coach asks you to make a phase your job: an opener the
  powerplay, a batter lower down the death, a bowler his clearer lean of the powerplay and the
  death (a seamer the death, a spinner the new ball when he has none). Yes adds 0.03 runs a ball
  there and costs 0.01 in each other phase, to at most 0.09 from his work. Taking the death
  overs in the mid-season incident is the same step.
- **Where you bowl.** When you are not the captain setting a plan, your side bowls you in your
  clearly stronger phase (a lean 0.03 above your weakest). A captain sets his own plan (A213).
- **Words.** A lean of 0.05 or more shows on the player card: Powerplay hitter, Dangerous at
  the death, New-ball bowler, Death-overs specialist. Never numbers.

Every other player, in every mode and in your own career's other sides, plays exactly as
before (verified by fingerprinting historical leagues on the old and new engine). A saved
legend brings no lean into a friends' auction room.

## 26. The season grade in Build a Career [A274]

A career season's grade (the second number on the season card) is **the average real card of
your kind plus your margin over this season's peers, on the real cards' own spread**, kept to
72-99:

- **Your margin** is your season's statistics score (A163's weights) against the regulars of
  your kind in the same simulated season, in their standard deviations: you against the
  others, never a pool that includes you. A batter is compared within his band, a bowler with
  bowlers, an all-rounder with everybody who did enough of both (A198).
- **The scale** is the mean and standard deviation of the real regulars' cards of your kind
  over all nineteen years: batters and keepers on 100+ balls faced, bowlers on 150+ bowled,
  all-rounders on either. One scale for every year.
- **Linear, not a percentile**, as real cards are linear on merit (A44): finishing first by a
  whisker and finishing first by a mile read differently.

**Your rank among the same peers is unchanged and still decides a poor season, development
and the coach's trials.** Only the number on the card is read from the margin. The grade then
takes the 3-match pull toward your career so far (A267), as before.

Replaced, and why: the grade was your rank read off that year's real cards. That capped it at
the best real card of the year (an all-rounder in 2014 could never pass Raina's 90, however far
ahead he finished), made a year with eight real cards read differently from one with seven
(which fell back to every year's), and could not tell a narrow win from a runaway.

## 27. A focus each pre-season, and mastered skills [A285]

**A focus.** Every pre-season you choose one thing to work on (`game/career_focus.py`), from
a menu that fits your role: batters and all-rounders take on spin or pace, learn to bat time,
value the wicket, play for the runs, and own the powerplay (top band) or finish innings
(otherwise); bowlers take the new ball, and a seamer also bowls yorkers or owns the death; a
pure bowler bowls for wickets or bowls dry. All-rounders have one temper, so theirs is a
batting focus only. Each focus names the skill it works toward and builds a lever that
already existed -- a drill (A281), phase work (A248) or temper (A245). The coach's random
drill and phase offers are gone; his trials, role changes and the gloves stay.

**The challenge.** Each focus has a per-match test counted from your own balls (`Counter`, a
`ball_log` callback that draws nothing, so a season is the season played without it): runs
off the spinners or quicks, balls faced, not out, strike rate, runs in the powerplay or at the
death, wickets and runs in a phase or a spell. Runs are off the bat. A season meeting it in
the target number of matches builds a full step of the lever for next season, a missed one
half, and the first season on a new focus half again. Targets are measured
(`tools.career_focus_targets`): the number of matches about half of regular seasons reach
with the focus off. A focus never hands out a skill; the season still has to show it (A278).

**Mastered.** A skill shown in `MASTER_SEASONS` = 4 seasons (3 when first built, raised the same day because mastery was common) is mastered: a milestone, a
clipping, and a permanent mark on the player card, the career card and the Hall of Fame. It
records the career's history, so it stays when the season-by-season badge goes. Saved
careers from before carry their signature's season counts, so mastery is read from those
(without the year).

**Tuned foci.** Each focus carries `power` (steps a met season builds) and `reach` (how far its lever may go, as a multiple of the usual cap). Yorkers at the death and Take the new ball are power 2, reach 2; Bowl to take wickets is power 2; every other focus is 1 and 1. Measured in A285.

## 28. Honours [A286]

Honours describe what a career did and never how it plays: feat titles (Big-match player, Finals specialist, Scourge of a club, Chase master), captaincy titles (Title-winning captain, Dynasty builder, Leader of men, a club's captain, Born winner, Captain's knock), a nickname the papers coin once and keep, the real players who taught you, the career's best match, its record against each rival the papers built up, and a card finish (Standard, Bronze, Silver, Gold, Platinum) from what it won. All are derived from the season records when read; each season keeps a small `feats` record off its match feed for the ones the feed alone supports. None reaches the engine, a rating or a legend's value. A card, coach offer or incident drawn again in the same career names the year it was last asked and what was chosen.


## 29. The contract cycle [A288]

A career no longer fields three offers every winter; staying is the norm, as it is in the IPL
(measured: a regular with 7+ matches changes club in 11.7% of ordinary seasons and 53% of the
seasons into a mega auction).

**Debut.** Four of that year's clubs invite you to a trial (`TRIAL_INVITES`), and you attend
two (`v{i}{j}`). How each trial goes is drawn from the seed (impressed 35%, steady 45%,
struggled 20%), never from which two you chose. Then the uncapped auction at a ₹20L base: a
club that saw you bids on your value times `DEBUT_VALUE` (0.5) and that impression (1.35 /
1.0 / 0.6); a club short in your band (`NEED_SHORT`) bids `TRIAL_NEED` (1.25) more; a club
that did not see you bids only `SCOUTED` (15%) of the time, at `SCOUT_VIEW` (0.6). Nobody
meeting the base: one of your trial clubs signs you late, as a squad player.

**A club is short in your band** at or below this many regulars (A33's volume floors), measured
over the 166 real squads: top order 4 (31% of squads), middle order 5 (29%), finishers 2 (19%),
pace bowlers 2 (22%), spinners 1 (43%).

**The deal** runs to the next mega auction (`cycle_contract`): a 2012 debut is two years, a
2015 one three. In between your club keeps you at the price you signed for, and the season asks
nothing at its start. Mega years are A212's, and their deal runs to the next mega year too.

**Release.** Two poor seasons, or a club that has lost patience with you (standing at
`STANDING_COLD` or below), and the club releases you; a contract no longer protects you, a star
(Rating 85+) still is never released. A release sends you to the next auction: in an ordinary
year the mini auction, where you set a base and every club but the one that let you go bids on
A212's ceilings; unsold there, the career is over. A released player at a mega auction gets no
retention offer and no loyalty premium. A club with no team that year (Deccan after 2012, the
2016-17 suspensions) also sends you to the mini auction, where unsold means a late signing.

## 30. The trade window [A289]

Every ordinary pre-season of a deal (from the second season; never a debut, a mega year or a
mini auction) opens a trade window, answered `x0` to stay, `x{i}` to take what is on the
table, or `a{i}` to ask for a move to club i.

**What can be on the table** is drawn from the seed alone (two independent draws, so one
never moves the other):
- an APPROACH (`APPROACH_CHANCE` 10%) from a club that needs you: to bat a band higher (a
  finisher into the middle order, a middle-order batter to the top three, from a club short in
  that band), to bowl full time (a batter who bowls, from a club short of his kind of bowler;
  he becomes an all-rounder there, with A238's grace and way back), or to captain it (a player
  rated `STAR_RATING`+ from his fifth season). Weighted 1.0 / 0.4 / 0.6.
- your own club SHOPPING you (`SHOP_CHANCE` 8%), once it has gone cold on you (standing 0 or
  below, not a star, not its captain), to a club short where you play if there is one.
  Turning it down costs a point of standing. This replaces A230's trade card under the cycle.

**A request** is refused if your club trusts you (standing `STANDING_BACKED`+) or you hold its
armband, unwanted if the other club is not short where you play and you are not a star
(`WANTED_RATING` = 85), and otherwise agreed. Asking costs a point of standing either way.

A traded player keeps his fee and his contract. A club that came for you starts you at a
standing of 1; one you asked to join, at 0. A move up the order is kept on the checkpoint
(`up_band`) and your card bats in that band from then on, with the promotions it had earned.
The chances are declared and small, because moves are rare in the archive and role-changing
ones rarer (A288).
