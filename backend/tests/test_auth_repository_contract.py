"""Contract tests: any implementation of the four repositories and the audit log must pass these.

To test a new adapter (for example Firestore), add a factory to STORES that returns an object with the
attributes `users`, `otp`, `personas` and `audit`.
"""

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.auth.models import AuditEvent, OtpChallenge, ResetToken, Session, User

from app.auth.adapters.bigquery_store import BigQueryAuthStore
from tests.fakes.bq_fake import FakeBackend

STORES = {"sqlite-memory": lambda tmp_path: SqliteStore(":memory:"),
          "sqlite-file": lambda tmp_path: SqliteStore(str(tmp_path / "nested" / "app.db")),
          # BigQuery's code, on the in-memory fake backend (no network); audit writes are inline so the test sees them
          "bigquery-fake": lambda tmp_path: BigQueryAuthStore(FakeBackend(), background_audit=False)}


@pytest.fixture(params=list(STORES))
def store(request, tmp_path):
    s = STORES[request.param](tmp_path)
    yield s
    s.close()


def make_user(**kw) -> User:
    base = dict(id="u1", email="maya@example.com", display_name="Maya Chen", persona_id="sales-manager",
                password_hash="hash", created_at=1.0)
    return User(**{**base, **kw})


def test_user_round_trip_and_lookup(store):
    store.users.add(make_user(scope={"plants": ["1010"]}, is_admin=True))
    got = store.users.get("u1")
    assert got == make_user(scope={"plants": ["1010"]}, is_admin=True)
    assert store.users.get_by_email("maya@example.com").id == "u1"
    assert store.users.get("nope") is None and store.users.get_by_email("nope@x.com") is None


def test_user_update_list_and_unique_email(store):
    store.users.add(make_user())
    store.users.add(make_user(id="u2", email="aaa@example.com"))
    assert [u.email for u in store.users.list()] == ["aaa@example.com", "maya@example.com"]
    u = store.users.get("u1")
    u.disabled, u.password_hash, u.scope = True, None, {"plants": ["1710"]}
    store.users.update(u)
    again = store.users.get("u1")
    assert again.disabled and again.password_hash is None and again.scope == {"plants": ["1710"]}
    with pytest.raises(Exception):
        store.users.add(make_user(id="u3"))  # duplicate email


def test_password_history_newest_first_and_limited(store):
    store.users.add(make_user())
    for i in range(7):
        store.users.add_password_history("u1", f"h{i}", float(i))
    assert store.users.password_history("u1", 5) == ["h6", "h5", "h4", "h3", "h2"]
    assert store.users.password_history("other", 5) == []


def test_otp_challenges(store):
    assert store.otp.active_challenge_for_user("u1") is None
    c1 = OtpChallenge(id="c1", user_id="u1", code_hmac="m1", created_at=1.0, expires_at=601.0)
    c2 = OtpChallenge(id="c2", user_id="u1", code_hmac="m2", created_at=2.0, expires_at=602.0)
    store.otp.add_challenge(c1)
    store.otp.add_challenge(c2)
    assert store.otp.active_challenge_for_user("u1").id == "c2"
    c2.attempts, c2.consumed = 3, True
    store.otp.update_challenge(c2)
    active = store.otp.active_challenge_for_user("u1")
    assert active.id == "c1" and active.attempts == 0
    store.otp.cancel_challenges_for_user("u1")
    assert store.otp.active_challenge_for_user("u1") is None


def test_reset_tokens(store):
    t = ResetToken(id="r1", token_hash="rh1", user_id="u1", challenge_id="c1", created_at=1.0, expires_at=601.0)
    store.otp.add_reset_token(t)
    assert store.otp.get_reset_token_by_hash("rh1") == t
    assert store.otp.get_reset_token_by_hash("zzz") is None
    t.used = True
    store.otp.update_reset_token(t)
    assert store.otp.get_reset_token_by_hash("rh1").used is True
    store.otp.delete_reset_tokens_for_user("u1")
    assert store.otp.get_reset_token_by_hash("rh1") is None


def test_personas(store):
    assert store.personas.count() == 0
    store.personas.save({"id": "a", "role": "A", "views": ["x", "y"], "default_scope": {"plants": ["1"]}})
    store.personas.save({"id": "b", "role": "B"})
    store.personas.save({"id": "a", "role": "A2", "views": ["x"]})  # save replaces
    assert store.personas.count() == 2
    assert store.personas.get("a") == {"id": "a", "role": "A2", "views": ["x"]}
    assert [p["id"] for p in store.personas.list()] == ["a", "b"]
    assert store.personas.get("zzz") is None


def test_audit_log_newest_first(store):
    for i in range(3):
        store.audit.write(AuditEvent(event=f"e{i}", outcome="ok", user_id="u1", ip="1.2.3.4", detail={"i": i}, at=float(i)))
    events = store.audit.list(limit=2)
    assert [e.event for e in events] == ["e2", "e1"]
    assert events[0].detail == {"i": 2} and events[0].ip == "1.2.3.4"


def test_sql_is_parameterised(store):
    nasty = "x'; DROP TABLE users; --"
    store.users.add(make_user(email=nasty))
    assert store.users.get_by_email(nasty).email == nasty
    assert len(store.users.list()) == 1


def test_lockout_clear_marker(store):
    assert store.users.lockout_cleared_at("a@b.c") is None
    store.users.mark_lockout_cleared("a@b.c", 5.0)
    store.users.mark_lockout_cleared("a@b.c", 9.0)
    assert store.users.lockout_cleared_at("a@b.c") == 9.0


def test_session_version_bumps(store):
    store.users.add(User(id="v1", email="v1@x.co", display_name="V", persona_id="p"))
    assert store.users.get("v1").session_version == 0
    assert store.users.bump_session_version("v1") == 1 and store.users.bump_session_version("v1") == 2
    assert store.users.get("v1").session_version == 2
    other = store.users.get("v1")
    other.display_name = "Renamed"
    store.users.update(other)  # an ordinary update never moves the version
    assert store.users.get("v1").session_version == 2
