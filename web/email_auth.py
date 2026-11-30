"""Email verification and password reset [A343].

Ratified with the user 2026-11-30: a verified email is REQUIRED to sign in. Registering
sends a link and signs nobody in; an account that has never verified (every account made
before A343) is sent one the next time it signs in with the right password.

A token is a random secret carried in a link. Only its SHA-256 is stored (migration 065), so
the table cannot be used to act on an account. A verify token also records the address it
was sent to and only counts while that is still the account's address, so correcting a
mistyped address kills the links sent to the wrong one. Following a reset link proves the
inbox as surely as a verify link, so it verifies the email too -- which is also how the
real owner takes back an address somebody else registered first.

The tokens table is the rate limit: an account is sent at most MAX_EMAILS_PER_HOUR emails
an hour, counted from its rows, so no separate counter can drift from what was sent.
"""

from __future__ import annotations

import datetime
import hashlib
import secrets
from html import escape

from web import accounts, auth, mail
from game.site import SITE_NAME

VERIFY_HOURS = 48
RESET_MINUTES = 60
MAX_EMAILS_PER_HOUR = 3
# A sign-in by an unverified account sends a fresh link only if none was sent this
# recently, so retyping a password does not fill an inbox (or the hourly allowance).
SIGNIN_RESEND_GAP = datetime.timedelta(minutes=10)


class TokenError(accounts.AccountError):
    """A link that is unknown, expired, already used, or meant for something else."""


class RateLimited(accounts.AccountError):
    """Too many emails for one account this hour."""


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def mask_email(email: str) -> str:
    """`k•••@gmail.com`: enough for a player to recognise their own address, not enough to
    hand somebody else's to a stranger."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}•••@{domain}" if domain else "your email"


def sent_recently(conn, account_id: int, purpose: str, gap: datetime.timedelta) -> bool:
    row = conn.execute(
        "select 1 from email_tokens where account_id = %s and purpose = %s "
        "and created_at > now() - %s limit 1", (account_id, purpose, gap)).fetchone()
    return row is not None


def issue(conn, account_id: int, purpose: str, email: str) -> str:
    """A new token for `purpose`, returning the SECRET (for the link). Refused past the
    hourly limit, counting every email the account was sent, whatever its purpose."""
    (sent,) = conn.execute(
        "select count(*) from email_tokens where account_id = %s "
        "and created_at > now() - interval '1 hour'", (account_id,)).fetchone()
    if sent >= MAX_EMAILS_PER_HOUR:
        raise RateLimited("too many emails for this account -- try again in an hour")
    secret = secrets.token_urlsafe(32)
    life = (f"{VERIFY_HOURS} hours" if purpose == "verify" else f"{RESET_MINUTES} minutes")
    conn.execute(
        "insert into email_tokens (token_hash, account_id, purpose, email, expires_at) "
        "values (%s, %s, %s, %s, now() + %s::interval)",
        (_hash(secret), account_id, purpose, email, life))
    return secret


def consume(conn, secret: str, purpose: str) -> int:
    """Uses up a token and returns its account, or raises TokenError. The row is locked, so
    a link clicked twice at once is honoured once."""
    row = conn.execute(
        "select t.account_id, t.purpose, t.email, t.used_at, t.expires_at <= now(), a.email "
        "  from email_tokens t join accounts a using (account_id) "
        " where t.token_hash = %s for update of t", (_hash(secret or ""),)).fetchone()
    if row is None:
        raise TokenError("that link is not valid")
    account_id, kind, sent_to, used_at, expired, current = row
    if kind != purpose:
        raise TokenError("that link is not valid")
    if used_at is not None:
        raise TokenError("that link has already been used")
    if expired:
        raise TokenError("that link has expired -- ask for a new one")
    if purpose == "verify" and sent_to.lower() != current.lower():
        raise TokenError("that link was sent to an address this account no longer uses")
    conn.execute("update email_tokens set used_at = now() where token_hash = %s",
                 (_hash(secret),))
    return account_id


def verify(conn, secret: str) -> int:
    account_id = consume(conn, secret, "verify")
    conn.execute("update accounts set email_verified_at = coalesce(email_verified_at, now()) "
                 "where account_id = %s", (account_id,))
    return account_id


def reset(conn, secret: str, password: str) -> int:
    """Sets a new password from a reset link. It verifies the email (the link proves the
    inbox) and spends every other reset link the account was sent."""
    accounts.validate_password(password)
    account_id = consume(conn, secret, "reset")
    conn.execute(
        "update accounts set password_hash = %s, "
        "       email_verified_at = coalesce(email_verified_at, now()) "
        " where account_id = %s", (auth.hash_password(password), account_id))
    conn.execute("update email_tokens set used_at = now() where account_id = %s "
                 "and purpose = 'reset' and used_at is null", (account_id,))
    return account_id


def change_unverified_email(conn, account_id: int, email: str) -> str:
    """Corrects a mistyped address. Only while unverified: once verified, the address is the
    one thing that proves who owns the account, and changing it is not a self-service job."""
    email = accounts.validate_email(email)
    row = conn.execute("select email_verified_at from accounts where account_id = %s",
                       (account_id,)).fetchone()
    if row is None:
        raise accounts.AccountError("no such account")
    if row[0] is not None:
        raise accounts.AccountError("this email is already verified")
    taken = conn.execute(
        "select 1 from accounts where lower(email) = lower(%s) and account_id <> %s",
        (email, account_id)).fetchone()
    if taken is not None:
        raise accounts.AccountError("that email is already registered")
    conn.execute("update accounts set email = %s where account_id = %s", (email, account_id))
    return email


def find_for_reset(conn, identifier: str) -> tuple[int, str, str] | None:
    """(account_id, username, email) for a username or email, or None."""
    return conn.execute(
        "select account_id, username, email from accounts "
        "where lower(username) = lower(%s) or lower(email) = lower(%s)",
        (identifier.strip(), identifier.strip())).fetchone()


# --- the emails themselves -------------------------------------------------------------

def _html(heading: str, lead: str, button: str, link: str, foot: str) -> str:
    return f"""<!doctype html><html><body style="margin:0;background:#050b1a;padding:32px 16px;
font-family:Arial,Helvetica,sans-serif;color:#e8ecf5">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">
<table role="presentation" width="100%" style="max-width:480px;background:#0c1730;border-radius:14px;
padding:28px" cellpadding="0" cellspacing="0"><tr><td>
<div style="font-size:13px;letter-spacing:2px;text-transform:uppercase;color:#c9a227">{escape(SITE_NAME)}</div>
<h1 style="font-size:22px;margin:10px 0 12px;color:#ffffff">{escape(heading)}</h1>
<p style="font-size:15px;line-height:1.5;margin:0 0 22px">{escape(lead)}</p>
<a href="{escape(link, quote=True)}" style="display:inline-block;background:#c9a227;color:#050b1a;
font-weight:bold;text-decoration:none;padding:12px 22px;border-radius:8px">{escape(button)}</a>
<p style="font-size:13px;line-height:1.5;color:#9aa6c0;margin:22px 0 0">Or paste this into your browser:<br>
<span style="word-break:break-all">{escape(link)}</span></p>
<p style="font-size:13px;line-height:1.5;color:#9aa6c0;margin:16px 0 0">{escape(foot)}</p>
</td></tr></table></td></tr></table></body></html>"""


def verify_message(username: str, email: str, link: str) -> mail.Message:
    lead = (f"Hi {username}, confirm this is your email to finish setting up your "
            f"{SITE_NAME} account.")
    foot = (f"The link works for {VERIFY_HOURS} hours. If you didn't sign up, "
            "ignore this email and nothing will happen.")
    return mail.Message(
        to=email, subject=f"Confirm your email for {SITE_NAME}",
        text=f"{lead}\n\n{link}\n\n{foot}\n",
        html=_html("Confirm your email", lead, "Confirm email", link, foot))


def reset_message(username: str, email: str, link: str) -> mail.Message:
    lead = f"Hi {username}, someone asked to reset the password for your {SITE_NAME} account."
    foot = (f"The link works for {RESET_MINUTES} minutes and only once. If it wasn't you, "
            "ignore this email: your password has not changed.")
    return mail.Message(
        to=email, subject=f"Reset your {SITE_NAME} password",
        text=f"{lead}\n\n{link}\n\n{foot}\n",
        html=_html("Reset your password", lead, "Choose a new password", link, foot))
