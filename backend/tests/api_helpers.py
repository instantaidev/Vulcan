"""A real FastAPI app with a fresh in-memory container, fake clock and recording OTP channel."""

from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from app.auth.container import Container, build_container, set_container
from app.auth.models import User
from app.auth.settings import AuthSettings
from main import app
from tests.fakes import FakeClock, RecordingChannel

ORIGIN = "http://localhost:5173"
PASSWORD = "correct horse battery staple"
HEADERS = {"X-Requested-With": "fetch"}


@dataclass
class Api:
    client: TestClient
    c: Container
    clock: FakeClock
    channel: RecordingChannel

    def add_user(self, email="maya@example.com", persona="sales-manager", name="Maya Chen", password=PASSWORD,
                 **kw) -> User:
        user = User(id=kw.pop("id", email.split("@")[0]), email=email, display_name=name, persona_id=persona,
                    password_hash=self.c.hasher.hash(password) if password else None,
                    created_at=self.clock.now(), **kw)
        self.c.store.users.add(user)
        return user

    def post(self, path, json=None, **kw):
        return self.client.post(path, json=json, headers={**HEADERS, **kw.pop("headers", {})}, **kw)

    def login(self, email="maya@example.com", password=PASSWORD, as_=None, remember=False, **kw):
        body = {"email": email, "password": password, "remember": remember}
        if as_ is not None:  # legacy field, ignored by the server
            body["loginAs"] = as_
        return self.post("/api/auth/login", body, **kw)


def make_api(backend=None, **overrides) -> Api:
    """`backend`: an in-memory BigQuery (tests.fakes.bq_fake.FakeBackend) runs the app in APP_STORE=bigquery mode; its personas
    are imported from the seed file first, because BigQuery mode never seeds by itself."""
    if backend is not None:
        overrides.setdefault("app_store", "bigquery")
    settings = AuthSettings(auth_mode="local", secret="api-test-secret-" + "x" * 32, db_path=":memory:",
                            argon2_memory_kib=1024, argon2_time_cost=1, forgot_min_seconds=0,
                            frontend_origin=ORIGIN, **overrides)
    clock, channel = FakeClock(), RecordingChannel()
    if backend is not None and not backend.table("personas"):
        from app import persona_config
        from app.auth.adapters.bigquery_store import BigQueryAuthStore
        seed = BigQueryAuthStore(backend, background_audit=False)
        for item in persona_config.load_yaml(persona_config.SEED_FILE):
            seed.personas.save(persona_config.parse(item).to_dict())
    container = build_container(settings, clock=clock, channel=channel, sleep=lambda s: None, backend=backend)
    set_container(container)
    return Api(TestClient(app, base_url="http://testserver"), container, clock, channel)


@pytest.fixture
def api():
    a = make_api()
    yield a
    set_container(None)
