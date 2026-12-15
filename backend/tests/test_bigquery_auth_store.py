"""The BigQuery auth store on the in-memory backend: write-through, secure dataset, conditional one-time updates, background
audit, and reloading what another process changed. (The shared contract tests also run against it.)"""

import logging

import pytest

from app.auth.adapters.bigquery_store import BigQueryAuthStore
from app.auth.models import AuditEvent, OtpChallenge, ResetToken, User
from app.auth.ports import AlreadyUsed
from app.store.bq import StoreError
from tests.fakes.bq_fake import FakeBackend


@pytest.fixture
def fake():
    return FakeBackend()


@pytest.fixture
def store(fake):
    return BigQueryAuthStore(fake, background_audit=False)


def user(**kw) -> User:
    base = dict(id="u1", email="maya@example.com", display_name="Maya", persona_id="p", password_hash="$argon2id$HASHVALUE",
                scope={"divisions": ["MMP"]}, created_at=1000.0)
    return User(**{**base, **kw})


# ------------------------------------------------------------------------------------------------- the secure dataset
def test_the_hash_is_only_in_the_secure_tables(store, fake):
    store.users.add(user())
    store.users.add_password_history("u1", "$argon2id$OLDHASH", 900.0)
    assert fake.table("user_secrets")[0]["password_hash"] == "$argon2id$HASHVALUE"
    assert "password_hash" not in fake.table("users")[0]
    assert "HASHVALUE" not in store.dump_text() and "OLDHASH" not in store.dump_text()  # nothing secret in the app dataset
    assert store.users.get("u1").password_hash == "$argon2id$HASHVALUE" and store.users.password_history("u1", 5) == ["$argon2id$OLDHASH"]


def test_nothing_secret_reaches_any_app_table(store):
    from app.auth.services.common import Auditor
    from tests.fakes import FakeClock
    store.users.add(user())
    store.otp.add_challenge(OtpChallenge(id="c1", user_id="u1", code_hmac="HMACVALUE", created_at=1.0, expires_at=9.0))
    Auditor(store.audit, FakeClock(), "s" * 40).record("login_success", user_id="u1", ip="1.2.3.4")
    dump = store.dump_text()
    assert "HASHVALUE" not in dump and "password" not in dump.lower().replace("password_issued_by", "")


def test_changing_the_password_updates_only_the_secret(store, fake):
    store.users.add(user())
    u = store.users.get("u1")
    u.password_hash = "$argon2id$NEW"
    store.users.update(u)
    assert fake.table("user_secrets")[0]["password_hash"] == "$argon2id$NEW" and store.users.get("u1").password_hash == "$argon2id$NEW"


# ----------------------------------------------------------------------------------------------------- write-through
def test_a_failed_write_leaves_memory_unchanged_and_raises(store, fake):
    store.users.add(user())
    u = store.users.get("u1")
    u.display_name = "Changed"
    fake.fail = StoreError("down")
    with pytest.raises(StoreError):
        store.users.update(u)
    fake.fail = None
    assert store.users.get("u1").display_name == "Maya" and fake.table("users")[0]["display_name"] == "Maya"


def test_two_users_cannot_share_an_email(store):
    store.users.add(user())
    with pytest.raises(StoreError):
        store.users.add(user(id="u2"))


def test_users_come_back_after_a_restart(fake):
    first = BigQueryAuthStore(fake, background_audit=False)
    first.users.add(user(prefs={"emailNotifications": False}, directory_departments=[], source="directory"))
    second = BigQueryAuthStore(fake, background_audit=False)  # a new process loads from BigQuery
    got = second.users.get_by_email("maya@example.com")
    assert got == user(prefs={"emailNotifications": False}, directory_departments=[], source="directory")


# --------------------------------------------------------------------------------------------- session version
def test_the_version_lives_in_the_secure_table_and_survives_updates(store, fake):
    store.users.add(user())
    assert store.users.bump_session_version("u1") == 1
    u = store.users.get("u1")
    u.display_name = "Renamed"
    store.users.update(u)
    assert store.users.get("u1").session_version == 1 and fake.table("user_secrets")[0]["session_version"] == 1
    assert BigQueryAuthStore(fake, background_audit=False).users.get("u1").session_version == 1


# ------------------------------------------------------------------------------------------------- one-time codes
def test_a_code_can_be_consumed_once_even_across_instances(fake):
    a, b = BigQueryAuthStore(fake, background_audit=False), BigQueryAuthStore(fake, background_audit=False)
    a.otp.add_challenge(OtpChallenge(id="c1", user_id="u1", code_hmac="h", created_at=1.0, expires_at=900.0))
    b.refresh()
    ca, cb = a.otp.active_challenge_for_user("u1"), b.otp.active_challenge_for_user("u1")
    ca.consumed = cb.consumed = True
    a.otp.update_challenge(ca)  # the first one wins
    with pytest.raises(AlreadyUsed):
        b.otp.update_challenge(cb)  # the second is refused by the UPDATE's own condition
    assert b.otp.active_challenge_for_user("u1") is None


def test_a_reset_token_is_used_once(store):
    store.otp.add_reset_token(ResetToken(id="t1", token_hash="th", user_id="u1", challenge_id="c1", created_at=1.0, expires_at=9.0))
    token = store.otp.get_reset_token_by_hash("th")
    token.used = True
    store.otp.update_reset_token(token)
    again = store.otp.get_reset_token_by_hash("th")
    again.used = True
    with pytest.raises(AlreadyUsed):
        store.otp.update_reset_token(again)


def test_attempts_are_counted_and_cancelled_codes_are_not_active(store):
    store.otp.add_challenge(OtpChallenge(id="c1", user_id="u1", code_hmac="h", created_at=1.0, expires_at=900.0))
    c = store.otp.active_challenge_for_user("u1")
    c.attempts = 3
    store.otp.update_challenge(c)
    assert store.otp.active_challenge_for_user("u1").attempts == 3
    store.otp.cancel_challenges_for_user("u1")
    assert store.otp.active_challenge_for_user("u1") is None


# ---------------------------------------------------------------------------------------------------- audit
def test_audit_is_written_in_the_background_and_listed_from_bigquery(fake):
    s = BigQueryAuthStore(fake)  # background writer
    s.audit.write(AuditEvent(event="login_success", user_id="u1", at=5.0, detail={"remember": True}))
    s.audit.flush()
    got = s.audit.list(10)
    assert [(e.event, e.user_id, e.detail) for e in got] == [("login_success", "u1", {"remember": True})]


def test_a_failed_audit_write_is_retried_once_then_logged_locally(fake, caplog):
    s = BigQueryAuthStore(fake, background_audit=False)
    calls = {"n": 0}
    real = fake.insert

    def flaky(table, row):
        if table == "auth_events":
            calls["n"] += 1
            if calls["n"] == 1:
                raise StoreError("blip")
        return real(table, row)

    fake.insert = flaky
    s.audit.write(AuditEvent(event="login_success", at=1.0))
    assert calls["n"] == 2 and len(fake.table("auth_events")) == 1  # the retry worked
    fake.insert = lambda table, row: (_ for _ in ()).throw(StoreError("down"))
    with caplog.at_level(logging.ERROR, logger="store"):
        s.audit.write(AuditEvent(event="login_failure", at=2.0, detail={"reason": "x"}))  # never raises into the request
    assert "login_failure" in caplog.text


# ----------------------------------------------------------------------------------------------------- lockout
def test_a_lockout_cleared_by_another_process_is_seen_at_once(fake):
    app, cli = BigQueryAuthStore(fake, background_audit=False), BigQueryAuthStore(fake, background_audit=False)
    assert app.users.lockout_cleared_at("maya@example.com") is None
    cli.users.mark_lockout_cleared("maya@example.com", 123.0)
    assert app.users.lockout_cleared_at("maya@example.com") == 123.0


# --------------------------------------------------------------------------------------------------- refresh
def test_refresh_reloads_only_what_changed(fake):
    app, other = BigQueryAuthStore(fake, background_audit=False), BigQueryAuthStore(fake, background_audit=False)
    assert app.refresh() == []  # nothing moved
    other.users.add(user())
    changed = app.refresh()
    assert "users" in changed and "personas" not in changed
    assert app.users.get_by_email("maya@example.com").display_name == "Maya"
    other.personas.save({"id": "x", "audience": "employee"})
    assert app.refresh() and app.personas.get("x") == {"id": "x", "audience": "employee"}


def test_personas_round_trip_in_order(store):
    for pid in ("b", "a", "c"):
        store.personas.save({"id": pid, "audience": "employee", "views": [pid]})
    assert [p["id"] for p in store.personas.list()] == ["a", "b", "c"] and store.personas.count() == 3
    store.personas.save({"id": "a", "audience": "management"})
    assert store.personas.get("a") == {"id": "a", "audience": "management"} and store.personas.count() == 3
