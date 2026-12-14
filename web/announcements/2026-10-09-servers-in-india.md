title: The servers move to India's side of the world
kind: notice
summary: Fine Leg XI now runs in Mumbai with its database in Singapore, close to where nearly everyone plays, and a season simulates up to thirty times faster.
---
Almost everyone who plays Fine Leg XI is in India, but until today every request crossed to the United States and back. On a phone network that long trip was the main cause of "could not reach server" errors, worst of all in the auction, where every seat checks the room every second.

The site now runs in **Mumbai**, with its database in **Singapore**, the nearest region the database provider offers. A request that took 0.43 seconds from India now takes about 0.21.

## Faster seasons

Playing a whole season was also slower than it should have been: up to nine seconds on the server. I found where the time went and sped it up without changing a single result. Every season, re-run after the change, came out identical ball for ball. A first season now takes about two seconds, and a repeat about half a second.

The site also now records when a request fails in your browser, so I can see failures the server never hears about.
