"""The site's name and address, in one place. [A187]

The address used to be typed into SEVEN files (every game's share line, the daily's, the
flashback and puzzle scripts, the keep-warm workflow), so moving the site meant finding them
all and a missed one would have shared a dead link. Python reads it from here; the one place
the browser needs it is `SITE_ORIGIN` in `web/static/common.js`, and a test fails if the two
ever disagree.

Share links name the REAL site rather than whatever host a page happens to be served from
(A129's reasoning): a result pasted into a chat must work for whoever reads it, and a link
built from the request would carry a preview deployment's address into other people's messages.

A share line uses `SITE_ORIGIN`, never `SITE_HOST`: several chat apps do not turn a bare
"fineleg.app/bingo" into a link, so a pasted result could not be tapped.
"""

SITE_NAME = "Fine Leg XI"
SITE_HOST = "fineleg.app"
SITE_ORIGIN = f"https://{SITE_HOST}"

# [A380] Who makes the site, and where to find it. The footer partial, the about page and
# the announcements' byline all carry these; `tests/test_announcements.py` fails if any of
# them disagrees with what is written here. Discord has no public profile page: the link
# opens the profile only for someone who shares a server with it.
FOUNDER_NAME = "Krause"
FOUNDER_LINKS = {
    "LinkedIn": "https://www.linkedin.com/in/koustavmishra/",
    "X": "https://x.com/Kanchan_Monet",
    "Instagram": "https://www.instagram.com/kanchanmonet/",
    "Discord": "https://discord.com/users/494490652902686732",
}
SITE_SOCIALS = {
    "X": "https://x.com/finelegXI",
    "Instagram": "https://www.instagram.com/finelegxi/",
}
