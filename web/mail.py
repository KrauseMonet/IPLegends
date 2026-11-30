"""Sending email through Resend [A343]. One HTTPS call with the standard library, so no
package is added (A102's stance).

`send` is the only entry point. Where the mail actually goes is `TRANSPORT`, a plain
function the tests replace with an outbox, so no test ever sends a real email.

With no RESEND_API_KEY the email cannot be sent. Outside production that is normal (a
preview, or a laptop without the key), and the message is printed instead so a developer
can still follow the link; in production it is an error, because a player would otherwise
wait for an email that never comes.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

from game.site import SITE_NAME

SENDER = f"{SITE_NAME} <hello@fineleg.app>"
RESEND_URL = "https://api.resend.com/emails"
TIMEOUT_S = 8


class MailError(RuntimeError):
    """The email could not be sent. Routes turn this into a 503 the player can retry."""


@dataclass(frozen=True)
class Message:
    to: str
    subject: str
    text: str
    html: str


def _production() -> bool:
    return os.environ.get("VERCEL_ENV") == "production"


def _resend(msg: Message) -> None:
    key = os.environ.get("RESEND_API_KEY")
    if not key:
        if _production():
            raise MailError("email is not configured")
        print(f"[mail] RESEND_API_KEY unset; not sent.\n  To: {msg.to}\n  Subject: {msg.subject}\n"
              f"{msg.text}", file=sys.stderr)
        return
    body = json.dumps({"from": SENDER, "to": [msg.to], "reply_to": "hello@fineleg.app",
                       "subject": msg.subject, "text": msg.text, "html": msg.html}).encode()
    req = urllib.request.Request(RESEND_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "User-Agent": "fineleg-mail"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        # Resend's error body names the problem (a bad key, an unverified domain, a limit);
        # it goes to the function log, never to the player.
        print(f"[mail] Resend refused: {exc.code} {exc.read()[:300]!r}", file=sys.stderr)
        raise MailError("the email could not be sent") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[mail] Resend unreachable: {exc!r}", file=sys.stderr)
        raise MailError("the email could not be sent") from exc


TRANSPORT = _resend


def send(msg: Message) -> None:
    TRANSPORT(msg)
