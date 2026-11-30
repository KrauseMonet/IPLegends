"""Email verification and password reset [A343].

The pure parts (cookie format, masking, the mailer, the emails) need no database. The token
rules and the routes run against a REAL Postgres when IPLEGENDS_SCRATCH_DB points at a
throwaway, fully migrated database, each test rolled back -- a fake connection cannot see
expiry, locking or the CHECKs. No test sends a real email: `mail.TRANSPORT` is an outbox.
"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import re
import urllib.error

import pytest
from fastapi.testclient import TestClient

from web import accounts, admin, auth, email_auth, mail

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRATCH = os.environ.get("IPLEGENDS_SCRATCH_DB")
needs_pg = pytest.mark.skipif(
    not SCRATCH, reason="set IPLEGENDS_SCRATCH_DB to a throwaway, fully migrated database")


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    sent: list[mail.Message] = []
    monkeypatch.setattr(mail, "TRANSPORT", sent.append)
    monkeypatch.setenv("SESSION_SECRET", "test-only-email-secret")
    return sent


# --- no database -----------------------------------------------------------------------

def test_mask_email_keeps_the_domain_and_one_letter():
    assert email_auth.mask_email("koustav@gmail.com") == "k•••@gmail.com"
    assert email_auth.mask_email("not-an-email") == "your email"


def test_a_version_one_cookie_no_longer_signs_anyone_in():
    payload = "42.99999999999"
    old = f"{payload}.{auth._sign(payload)}"     # validly signed, old format
    assert auth.verify_session_cookie(old) is None
    assert auth.verify_session_cookie(auth.make_session_cookie(42)) == 42


def test_a_signed_cookie_of_another_version_is_refused():
    payload = "1.42..99999999999"
    assert auth.verify_session_cookie(f"{payload}.{auth._sign(payload)}") is None


def test_the_cookie_carries_its_fingerprint_and_the_signature_covers_it():
    token = auth.make_session_cookie(42, "abc123def456")
    assert auth.session_fingerprint(token) == "abc123def456"
    parts = token.split(".")
    parts[2] = "000000000000"
    assert auth.verify_session_cookie(".".join(parts)) is None
    with pytest.raises(ValueError):
        auth.make_session_cookie(42, "NOT-HEX")


def test_a_password_fingerprint_changes_with_the_password():
    one, two = auth.hash_password("password1"), auth.hash_password("password1")
    assert accounts.password_fingerprint(one) != accounts.password_fingerprint(two)
    assert re.fullmatch(r"[0-9a-f]{12}", accounts.password_fingerprint(one))


def test_the_emails_carry_the_link_and_escape_the_name():
    link = "https://fineleg.app/verify#t=abc_DEF-123"
    msg = email_auth.verify_message("<b>x</b>", "a@b.co", link)
    assert msg.to == "a@b.co" and link in msg.text and link in msg.html
    assert "<b>x</b>" not in msg.html and "&lt;b&gt;x&lt;/b&gt;" in msg.html
    reset = email_auth.reset_message("ann", "a@b.co", link)
    assert "60 minutes" in reset.text and link in reset.html


def test_no_key_prints_outside_production_and_refuses_in_production(monkeypatch, capsys):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    msg = email_auth.verify_message("ann", "a@b.co", "http://x/verify#t=1")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    mail._resend(msg)
    assert "http://x/verify#t=1" in capsys.readouterr().err
    monkeypatch.setenv("VERCEL_ENV", "production")
    with pytest.raises(mail.MailError):
        mail._resend(msg)


def test_resend_refusing_is_a_mail_error_and_the_request_is_well_formed(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    seen = {}

    def refuse(req, timeout):
        seen["body"], seen["auth"] = req.data, req.headers["Authorization"]
        raise urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(b"bad key"))
    monkeypatch.setattr(mail.urllib.request, "urlopen", refuse)
    with pytest.raises(mail.MailError):
        mail._resend(email_auth.verify_message("ann", "a@b.co", "https://l"))
    assert seen["auth"] == "Bearer re_test"
    assert b'"from": "Fine Leg XI <hello@fineleg.app>"' in seen["body"]
    assert b'"to": ["a@b.co"]' in seen["body"]


def test_links_point_at_the_real_site_except_on_this_machine():
    from web.app import _link_base

    class R:
        def __init__(self, host, base):
            self.url = type("U", (), {"hostname": host})()
            self.base_url = base
    assert _link_base(R("fineleg.app", "https://fineleg.app/")) == "https://fineleg.app"
    assert _link_base(R("evil.example", "https://evil.example/")) == "https://fineleg.app"
    assert _link_base(R("127.0.0.1", "http://127.0.0.1:8010/")) == "http://127.0.0.1:8010"


def test_the_dialog_and_pages_are_wired():
    js = (ROOT / "web/static/auth.js").read_text()
    for route in ("/api/auth/resend", "/api/auth/email", "/api/auth/forgot"):
        assert route in js
    assert "e.status === 403" in js                     # an unconfirmed sign-in shows the inbox step
    page = (ROOT / "web/static/account.js").read_text()
    assert "/api/auth/verify" in page and "/api/auth/reset" in page
    assert "history.replaceState" in page               # the secret leaves the address bar
    vercel = (ROOT / "vercel.json").read_text()
    assert '"src": "/(verify|reset)"' in vercel


# --- a real Postgres ---------------------------------------------------------------------

@pytest.fixture
def pg():
    import psycopg
    conn = psycopg.connect(SCRATCH)
    # Open the outer transaction now, so a request's `pg.transaction()` below is a SAVEPOINT
    # inside it; on a connection with none open it would start one and COMMIT it.
    conn.execute("select 1")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def _account(pg, name, verified=False):
    a = accounts.create_account(pg, name, f"{name}@example.com", "password1")
    if verified:
        pg.execute("update accounts set email_verified_at = now() where account_id = %s",
                   (a.account_id,))
    return a


@needs_pg
def test_only_the_hash_of_a_token_is_stored(pg):
    a = _account(pg, "em_hash")
    secret = email_auth.issue(pg, a.account_id, "verify", a.email)
    (stored,) = pg.execute("select token_hash from email_tokens where account_id = %s",
                           (a.account_id,)).fetchone()
    assert secret not in stored and len(stored) == 64


@needs_pg
def test_a_verify_link_works_once_and_confirms_the_email(pg):
    a = _account(pg, "em_once")
    secret = email_auth.issue(pg, a.account_id, "verify", a.email)
    assert not accounts.get_account(pg, a.account_id).email_verified
    assert email_auth.verify(pg, secret) == a.account_id
    assert accounts.get_account(pg, a.account_id).email_verified
    with pytest.raises(email_auth.TokenError, match="already been used"):
        email_auth.verify(pg, secret)


@needs_pg
def test_an_expired_link_or_one_for_something_else_is_refused(pg):
    a = _account(pg, "em_expired")
    secret = email_auth.issue(pg, a.account_id, "verify", a.email)
    pg.execute("update email_tokens set created_at = now() - interval '3 days', "
               "expires_at = now() - interval '1 day' where account_id = %s", (a.account_id,))
    with pytest.raises(email_auth.TokenError, match="expired"):
        email_auth.verify(pg, secret)
    reset = email_auth.issue(pg, a.account_id, "reset", a.email)
    with pytest.raises(email_auth.TokenError, match="not valid"):
        email_auth.verify(pg, reset)
    with pytest.raises(email_auth.TokenError, match="not valid"):
        email_auth.verify(pg, "made-up-token-value")


@needs_pg
def test_a_link_to_an_old_address_stops_working_when_it_is_corrected(pg):
    a = _account(pg, "em_typo")
    old_link = email_auth.issue(pg, a.account_id, "verify", a.email)
    email_auth.change_unverified_email(pg, a.account_id, "em_typo_fixed@example.com")
    with pytest.raises(email_auth.TokenError, match="no longer uses"):
        email_auth.verify(pg, old_link)
    new_link = email_auth.issue(pg, a.account_id, "verify", "em_typo_fixed@example.com")
    assert email_auth.verify(pg, new_link) == a.account_id


@needs_pg
def test_a_verified_or_taken_address_cannot_be_changed_by_the_player(pg):
    a, b = _account(pg, "em_mine", verified=True), _account(pg, "em_theirs")
    with pytest.raises(accounts.AccountError, match="already verified"):
        email_auth.change_unverified_email(pg, a.account_id, "new@example.com")
    with pytest.raises(accounts.AccountError, match="already registered"):
        email_auth.change_unverified_email(pg, b.account_id, "EM_MINE@example.com")


@needs_pg
def test_three_emails_an_hour_then_refused(pg):
    a = _account(pg, "em_limit")
    for purpose in ("verify", "reset", "verify"):
        email_auth.issue(pg, a.account_id, purpose, a.email)
    with pytest.raises(email_auth.RateLimited):
        email_auth.issue(pg, a.account_id, "reset", a.email)
    pg.execute("update email_tokens set created_at = now() - interval '61 minutes', "
               "expires_at = now() + interval '1 day' where account_id = %s", (a.account_id,))
    email_auth.issue(pg, a.account_id, "verify", a.email)   # the hour has passed


@needs_pg
def test_a_reset_sets_the_password_verifies_and_spends_every_other_reset_link(pg):
    a = _account(pg, "em_reset")
    first = email_auth.issue(pg, a.account_id, "reset", a.email)
    second = email_auth.issue(pg, a.account_id, "reset", a.email)
    with pytest.raises(accounts.AccountError):
        email_auth.reset(pg, second, "short")
    email_auth.reset(pg, second, "brandnewpass")
    assert accounts.authenticate(pg, "em_reset", "password1") is None
    signed = accounts.authenticate(pg, "em_reset", "brandnewpass")
    assert signed is not None and signed.email_verified
    with pytest.raises(email_auth.TokenError, match="already been used"):
        email_auth.reset(pg, first, "anotherpass1")


@needs_pg
def test_admin_can_correct_an_address_and_vouch_for_it(pg):
    a, boss = _account(pg, "em_adm"), _account(pg, "em_boss")
    admin.change_email(pg, boss.account_id, a.account_id, "em_adm2@example.com", verified=False)
    got = accounts.get_account(pg, a.account_id)
    assert got.email == "em_adm2@example.com" and not got.email_verified
    admin.mark_verified(pg, boss.account_id, a.account_id)
    assert accounts.get_account(pg, a.account_id).email_verified
    admin.change_email(pg, boss.account_id, a.account_id, "em_adm3@example.com", verified=False)
    assert not accounts.get_account(pg, a.account_id).email_verified   # a new address needs proving
    admin.change_email(pg, boss.account_id, a.account_id, "em_adm4@example.com", verified=True)
    assert accounts.get_account(pg, a.account_id).email_verified
    with pytest.raises(admin.AdminError, match="already registered"):
        admin.change_email(pg, boss.account_id, a.account_id, "em_boss@example.com", verified=True)


@pytest.fixture
def api(pg, monkeypatch):
    @contextlib.contextmanager
    def same_conn():
        # Like db.connection(): an exception inside rolls the request's writes back (here
        # to a savepoint), so a test can see a write lost to a 4xx raised too early.
        with pg.transaction():
            yield pg
    import web.app as appmod
    monkeypatch.setattr(appmod, "_db", same_conn)
    monkeypatch.setattr(appmod.db, "connection", same_conn)
    with TestClient(appmod.app, base_url="http://127.0.0.1:8010") as c:
        yield c


def _secret(msg: mail.Message) -> str:
    return re.search(r"#t=([A-Za-z0-9_-]+)", msg.text).group(1)


@needs_pg
def test_register_signs_nobody_in_and_signing_in_waits_for_the_link(api, outbox):
    r = api.post("/api/auth/register", json={"username": "em_flow", "email": "em_flow@example.com",
                                             "password": "password1"})
    assert r.status_code == 200 and r.json()["email"] == "e•••@example.com"
    assert auth.COOKIE_NAME not in api.cookies
    assert len(outbox) == 1 and outbox[0].to == "em_flow@example.com"
    assert "http://127.0.0.1:8010/verify#t=" in outbox[0].text

    denied = api.post("/api/auth/login", json={"identifier": "em_flow", "password": "password1"})
    assert denied.status_code == 403 and "e•••@example.com" in denied.json()["detail"]
    assert len(outbox) == 1                       # a link went out moments ago: not another
    assert auth.COOKIE_NAME not in api.cookies
    wrong = api.post("/api/auth/login", json={"identifier": "em_flow", "password": "nope-nope"})
    assert wrong.status_code == 401               # a stranger learns nothing about verification

    ok = api.post("/api/auth/verify", json={"token": _secret(outbox[0])})
    assert ok.status_code == 200 and ok.json()["username"] == "em_flow"
    assert api.get("/api/auth/me").json()["username"] == "em_flow"
    api.cookies.clear()
    assert api.post("/api/auth/login", json={"identifier": "em_flow",
                                             "password": "password1"}).status_code == 200


@needs_pg
def test_an_old_unverified_account_is_sent_a_link_when_it_signs_in(api, pg, outbox):
    _account(pg, "em_old")                        # made before A343: no token, not verified
    r = api.post("/api/auth/login", json={"identifier": "em_old@example.com", "password": "password1"})
    assert r.status_code == 403 and len(outbox) == 1
    (n,) = pg.execute("select count(*) from email_tokens t join accounts a using (account_id) "
                      "where a.username = 'em_old'").fetchone()
    assert n == 1                                 # the token survived the 403


@needs_pg
def test_resend_and_fix_email_need_the_password(api, pg, outbox):
    _account(pg, "em_fix")
    bad = {"identifier": "em_fix", "password": "wrongpass"}
    assert api.post("/api/auth/resend", json=bad).status_code == 401
    assert api.post("/api/auth/email", json={**bad, "email": "x@y.co"}).status_code == 401
    assert outbox == []
    good = {"identifier": "em_fix", "password": "password1"}
    assert api.post("/api/auth/resend", json=good).status_code == 200
    fixed = api.post("/api/auth/email", json={**good, "email": "em_fix_real@example.com"})
    assert fixed.status_code == 200 and outbox[-1].to == "em_fix_real@example.com"
    assert api.post("/api/auth/verify", json={"token": _secret(outbox[0])}).status_code == 400
    assert api.post("/api/auth/verify", json={"token": _secret(outbox[-1])}).status_code == 200


@needs_pg
def test_forgot_answers_the_same_for_anyone_and_a_reset_signs_other_browsers_out(api, pg, outbox):
    a = _account(pg, "em_forgot", verified=True)
    assert api.post("/api/auth/forgot", json={"identifier": "nobody@example.com"}).json() == {"ok": True}
    assert outbox == []
    assert api.post("/api/auth/forgot", json={"identifier": "em_forgot"}).json() == {"ok": True}
    assert len(outbox) == 1 and "/reset#t=" in outbox[0].text

    other = TestClient(api.app)                   # a second device, signed in on the old password
    other.post("/api/auth/login", json={"identifier": "em_forgot", "password": "password1"})
    assert other.get("/api/auth/me").json()["account_id"] == a.account_id

    r = api.post("/api/auth/reset", json={"token": _secret(outbox[0]), "password": "newpassword9"})
    assert r.status_code == 200
    assert api.get("/api/auth/me").json()["account_id"] == a.account_id
    assert other.get("/api/auth/me").json()["account_id"] is None
    assert api.post("/api/auth/reset", json={"token": _secret(outbox[0]),
                                             "password": "again12345"}).status_code == 400
