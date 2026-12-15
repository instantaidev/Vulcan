"""Builds a fully wired set of auth services on fakes, for service-level tests."""

from dataclasses import dataclass

from app.auth.adapters.argon2_hasher import Argon2PasswordHasher
from app.auth.adapters.memory_rate_limiter import InMemoryRateLimiter
from app.auth.adapters.sqlite_store import SqliteStore
from app.auth.models import User
from app.auth.services.common import Auditor
from app.auth.services.login_service import LoginService
from app.auth.services.password_policy import PasswordPolicy
from app.auth.services.session_service import SessionService
from app.auth.settings import AuthSettings
from tests.fakes import FakeClock, RecordingChannel

GOOD_PASSWORD = "correct horse battery staple"
AUDIENCES = {"sales-manager": "management", "production-manager": "management", "ghost": None, "staff": "employee"}


@dataclass
class Kit:
    settings: AuthSettings
    clock: FakeClock
    store: SqliteStore
    hasher: Argon2PasswordHasher
    limiter: InMemoryRateLimiter
    sessions: SessionService
    auditor: Auditor
    login: LoginService
    policy: PasswordPolicy
    channel: RecordingChannel

    def add_user(self, email="maya@example.com", persona="sales-manager", password=GOOD_PASSWORD, **kw) -> User:
        user = User(id=kw.pop("id", email.split("@")[0]), email=email, display_name=kw.pop("display_name", "Maya Chen"),
                    persona_id=persona, password_hash=self.hasher.hash(password) if password else None,
                    created_at=self.clock.now(), **kw)
        self.store.users.add(user)
        return user


def make_kit(**setting_overrides) -> Kit:
    settings = AuthSettings(auth_mode="local", secret="test-secret-" + "x" * 32, **setting_overrides)
    clock = FakeClock()
    store = SqliteStore(":memory:")
    hasher = Argon2PasswordHasher(memory_kib=1024, time_cost=1)
    limiter = InMemoryRateLimiter(clock)
    sessions = SessionService(store.users, clock, settings)
    auditor = Auditor(store.audit, clock, settings.secret)
    login = LoginService(store.users, hasher, limiter, sessions, auditor, clock, settings, AUDIENCES.get)
    policy = PasswordPolicy(hasher, settings.password_min_length, settings.password_max_length, settings.password_history)
    return Kit(settings, clock, store, hasher, limiter, sessions, auditor, login, policy, RecordingChannel())
