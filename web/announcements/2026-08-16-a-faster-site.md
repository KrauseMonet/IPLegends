title: A much faster site
kind: improved
summary: Pages now load straight from a CDN, and the game starts without waiting on a database, so a first visit opens in well under a second.
---
Speed was the biggest problem with the early site. Every page, image and stylesheet went through a server that took several seconds to wake up, and a cold stylesheet could take six seconds.

Three changes fixed most of it:

- **Pages and images now come from a CDN.** Only the game itself reaches the server, so pages and images open in a fraction of a second.
- **Scripts and pages can never get out of step.** Every script's address now includes a fingerprint of its contents, so a returning visitor never gets a new page paired with an old script.
- **The game starts without the database.** Every card and the match engine now ship with the site, so starting a draft or playing a season never waits on a database. A cold start went from over seven seconds to a few hundredths of one.

Fonts are now served by the site itself, and the images were converted to smaller formats, which took page assets from 476 kB to 110 kB.
