title: Rooms that keep moving
kind: improved
summary: Rooms no longer roll back a pick or freeze on a missing player. The host's screen moves the matches on by itself, and a stalled step carries on after ninety seconds.
try: /rooms | Open a room
---
Rooms had two problems that made them feel unreliable. This update fixes both.

## Picks that vanished

With several people in a room, a slow response could arrive after a newer one and briefly undo a pick on screen. Every room now has a version number, and a page ignores anything older than what it already shows. The countdown is also measured against the server's clock rather than when a response happened to arrive, so it counts down steadily.

## Rooms that froze

During the matches, the room used to wait for the host to press Continue at every step: 74 presses in a ten-team league. If the host stepped away, everyone was stuck. Now the host's screen moves on by itself after a short pause, with Continue now, Pause and Skip ahead if they want them. And if any step waits more than ninety seconds, the next person to look moves it on, so a room can never freeze for good.

The host can also **skip to the end of the group stage** or **skip to the end of the tournament** in one press.
