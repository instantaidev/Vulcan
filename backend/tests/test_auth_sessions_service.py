"""Signed-cookie sessions (change move-app-store-to-bigquery, D4): nothing stored per session."""

import base64
import json

import pytest

from app.auth.adapters import session_cookie
from app.auth.services.session_service import SessionExpired, SessionInvalid, SessionService
from app.auth.settings import AuthSettings, SettingsError
from tests.auth_helpers import make_kit

MIN = 60
HOUR = 3600
DAY = 86400


@pytest.fixture
def kit():
    k = make_kit()
    k.add_user("u1@example.com", id="u1")
    k.add_user("u2@example.com", id="u2")
    return k


def test_the_cookie_is_signed_and_carries_no_secret(kit):
    token, session = kit.sessions.create("u1", data_source="simulated")
    body = json.loads(base64.urlsafe_b64decode(token.split(".")[0] + "=="))
    assert body["uid"] == "u1" and body["ds"] == "simulated" and body["sv"] == 0 and session.user_id == "u1"
    assert "password" not in json.dumps(body) and kit.sessions.resolve(token).data_source == "simulated"


def test_a_tampered_cookie_is_refused(kit):
    token, _ = kit.sessions.create("u1")
    body, sig = token.split(".")
    other = json.loads(base64.urlsafe_b64decode(body + "=="))
    other["uid"] = "u2"  # swap the user, keep the old signature
    forged = base64.urlsafe_b64encode(json.dumps(other, separators=(",", ":"), sort_keys=True).encode()).rstrip(b"=").decode() + "." + sig
    for bad in (forged, body + "." + sig[:-2] + "AA", body, token + "x", "made-up", "", None, ".", "a.b.c"):
        with pytest.raises(SessionInvalid):
            kit.sessions.resolve(bad)
    # a cookie signed with another secret is no session either
    foreign = session_cookie.encode(json.loads(base64.urlsafe_b64decode(body + "==")), b"another-secret-" + b"y" * 32)
    with pytest.raises(SessionInvalid):
        kit.sessions.resolve(foreign)


def test_idle_expiry_slides_when_the_cookie_is_renewed(kit):
    token, _ = kit.sessions.create("u1")
    kit.clock.advance(59 * MIN)
    renewed = kit.sessions.resolve(token).renewed_token  # older than 5 minutes: re-issued with a new `last`
    assert renewed
    kit.clock.advance(59 * MIN)
    renewed = kit.sessions.resolve(renewed).renewed_token
    kit.clock.advance(61 * MIN)
    with pytest.raises(SessionExpired):
        kit.sessions.resolve(renewed)


def test_renewal_happens_at_most_every_five_minutes(kit):
    token, _ = kit.sessions.create("u1")
    kit.clock.advance(4 * MIN)
    assert kit.sessions.resolve(token).renewed_token is None
    kit.clock.advance(2 * MIN)
    assert kit.sessions.resolve(token).renewed_token


def test_renewal_never_extends_the_absolute_limit(kit):
    token, session = kit.sessions.create("u1")
    for _ in range(12):  # active every 55 minutes for 11 hours
        kit.clock.advance(55 * MIN)
        token = kit.sessions.resolve(token).renewed_token or token
    kit.clock.advance(55 * MIN)  # 11 h 55 m
    token = kit.sessions.resolve(token).renewed_token or token
    assert kit.sessions.resolve(token).absolute_expires_at == session.absolute_expires_at
    kit.clock.advance(10 * MIN)  # past 12 h although the user was active a moment ago
    with pytest.raises(SessionExpired):
        kit.sessions.resolve(token)


def test_remember_session_lifetimes_and_cookie(kit):
    token, session = kit.sessions.create("u1", remember=True)
    assert session.absolute_expires_at - session.created_at == 30 * DAY
    assert kit.sessions.cookie_max_age(True) == 30 * DAY and kit.sessions.cookie_max_age(False) is None
    kit.clock.advance(6 * DAY)
    token = kit.sessions.resolve(token).renewed_token
    kit.clock.advance(8 * DAY)
    with pytest.raises(SessionExpired):
        kit.sessions.resolve(token)


def test_a_version_bump_ends_every_session_of_that_user_only(kit):
    t1, _ = kit.sessions.create("u1")
    t2, _ = kit.sessions.create("u1")
    t3, _ = kit.sessions.create("u2")
    kit.sessions.revoke(t1)  # logging out clears the browser's cookie; nothing is stored to delete
    kit.sessions.revoke(None)
    assert kit.sessions.resolve(t2).user_id == "u1"
    kit.sessions.revoke_all_for_user("u1")
    for gone in (t1, t2):
        with pytest.raises(SessionInvalid):
            kit.sessions.resolve(gone)
    assert kit.sessions.resolve(t3).user_id == "u2"
    fresh, _ = kit.sessions.create("u1")  # a new sign-in works under the new version
    assert kit.sessions.resolve(fresh).user_id == "u1"


def test_a_disabled_or_removed_user_has_no_session(kit):
    token, _ = kit.sessions.create("u1")
    user = kit.store.users.get("u1")
    user.disabled = True
    kit.store.users.update(user)
    with pytest.raises(SessionInvalid):
        kit.sessions.resolve(token)
    ghost, _ = kit.sessions.create("nobody")
    with pytest.raises(SessionInvalid):
        kit.sessions.resolve(ghost)


def test_peek_reads_a_valid_cookie_without_checking_the_user(kit):
    token, _ = kit.sessions.create("u1", data_source="sap")
    assert kit.sessions.peek(token).data_source == "sap"
    assert kit.sessions.peek("junk") is None and kit.sessions.peek(None) is None
    kit.clock.advance(13 * HOUR)
    assert kit.sessions.peek(token) is None


def test_startup_fails_without_a_signing_secret(kit):
    for secret in ("", "short"):
        with pytest.raises(SettingsError, match="sessions cannot be signed"):
            SessionService(kit.store.users, kit.clock, AuthSettings(auth_mode="local", secret=secret, session_secret=""))
    ok = SessionService(kit.store.users, kit.clock, AuthSettings(auth_mode="local", secret="", session_secret="z" * 32))
    assert ok.create("u1")[0]
