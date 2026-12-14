title: Steadier rooms on patchy connections
kind: improved
summary: A room request that gets stuck is now sent again by another route, so bids and picks get through even when the connection freezes.
try: /rooms | Open a room
---
Reports of rooms getting stuck kept coming in, and I measured why. A connection kept open between a phone and the site's servers in Mumbai sometimes freezes for about fifteen seconds, once or twice a minute. It wasn't the game and it wasn't the database: even a request that touches nothing froze.

So a room request that gets no answer within two seconds is now sent again by a different route, and whichever reply arrives first wins. Only requests that are safe to send twice are resent: a bid or a pick names the lot or turn it is for, so a repeat is refused rather than counted twice.

On a live auction room with five players bidding for fifteen minutes, timeouts went from 37 to none.

### Update, 28 October: a third route

A third route was added, and a page no longer gives up on a backup route after two failures. In a side-by-side test, stalls long enough to lose a lot went from 33 to none.
