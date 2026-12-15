title: Win probability for every match since 2008
kind: new
summary: Every real IPL match in the replays now has a win-probability line, ball by ball, with the three overs that swung it named.
try: /almanack/replay | Pick a match
---
Open any match in the Almanack's replays, scroll to **Match charts** and pick **Win probability**. It shows how likely the side batting first was to win after every ball of both innings.

## What it shows

- The line, washed in each side's colour where that side is ahead.
- The three overs that moved the match most, numbered on the line and named under it. In Rinku Singh's match in 2023, the last over takes Gujarat from over 99% to a Kolkata win.
- How low the winner's chance fell. Kolkata won that match from under 1%.

## How it works

Two models fitted on every IPL match since 2008: one for the first innings, one for the chase. They read the score, balls left, wickets down, the target and how high that season scored. 180 was a big total in 2009 and an ordinary one in 2025. A target cut by rain is the real revised one.

The models don't know who is playing, so the line reads "a side in this position, in this season, wins this often". A rating would partly count each result twice, because our ratings come from the same seasons.

We checked the models on half the matches before fitting them on all of them. On matches it had never seen, the chase model was right to within 4 points in every band: when it said 30%, the chasing side won about 30% of the time. The first innings is harder to call early on, so its line moves less there.

Six matches have no line, because one of their innings has no known length in the record.
