"""The only module that knows which adapter is used. Everything else depends on ports."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import threading

from ..personas import PersonaRegistry
from ..planning.repository import BigQueryPlanningRepository, SqlitePlanningRepository
from .adapters.argon2_hasher import Argon2PasswordHasher
from .adapters.channels.console import ConsoleOtpChannel
from .adapters.channels.email import EmailOtpChannel
from .adapters.channels.whatsapp import WhatsAppOtpChannel
from .adapters.email_senders.console import ConsoleEmailSender
from .adapters.email_senders.smtp import SmtpEmailSender
from .adapters.memory_rate_limiter import InMemoryRateLimiter
from .adapters.bigquery_store import BigQueryAuthStore
from .adapters.sqlite_store import SqliteStore
from .clock import SystemClock
from .ports import Clock, EmailSender, OtpChannel, PasswordHasher, RateLimiter
from .services.common import Auditor
from .services.login_service import LoginService
from .services.password_policy import PasswordPolicy
from .services.password_reset_service import PasswordResetService
from .services.session_service import SessionService
from .settings import AuthSettings, SettingsError


@dataclass
class Container:
    settings: AuthSettings
    clock: Clock
    store: "SqliteStore | BigQueryAuthStore"
    hasher: PasswordHasher
    limiter: RateLimiter
    sender: EmailSender | None
    channel: OtpChannel
    policy: PasswordPolicy
    auditor: Auditor
    sessions: SessionService
    login: LoginService
    reset: PasswordResetService
    personas: PersonaRegistry
    planning: "SqlitePlanningRepository | BigQueryPlanningRepository"
    directory_repo: object | None = None  # the BigQuery member table (set by the server when BigQuery is configured)
    directory_syncer: object | None = None  # runs the directory sync; None when DIRECTORY_SYNC is off
    refresher: object | None = None  # reloads BigQuery-backed memory when a table changes (BigQuery mode only)
    backend: object | None = None  # the BigQuery backend (BigQuery mode only)


def build_email_sender(s: AuthSettings) -> EmailSender:
    if s.email_sender == "console":
        if s.app_env == "production":
            raise SettingsError("EMAIL_SENDER=console is not allowed when APP_ENV=production.")
        return ConsoleEmailSender()
    if s.email_sender == "smtp":
        missing = [n for n, v in (("SMTP_HOST", s.smtp_host), ("SMTP_FROM", s.smtp_from)) if not v]
        if missing:
            raise SettingsError(f"EMAIL_SENDER=smtp needs {' and '.join(missing)}.")
        return SmtpEmailSender(s.smtp_host, s.smtp_port, s.smtp_username, s.smtp_password, s.smtp_starttls,
                               s.smtp_from, redirect_to=s.smtp_redirect_to)
    raise SettingsError(f"EMAIL_SENDER must be 'console' or 'smtp', got '{s.email_sender}'.")


def build_channel(s: AuthSettings) -> tuple[OtpChannel, EmailSender | None]:
    if s.otp_channel == "console":
        if s.app_env == "production":
            raise SettingsError("OTP_CHANNEL=console is not allowed when APP_ENV=production: it prints codes.")
        return ConsoleOtpChannel(), None
    if s.otp_channel == "email":
        sender = build_email_sender(s)
        return EmailOtpChannel(sender, s.app_name), sender
    if s.otp_channel == "whatsapp":
        return WhatsAppOtpChannel(), None  # raises ChannelNotConfigured until an adapter exists
    raise SettingsError(f"OTP_CHANNEL must be 'console', 'email' or 'whatsapp', got '{s.otp_channel}'.")


def _bigquery_backend(settings: AuthSettings):
    from .. import config
    from ..store.bq import BqSettings, make_backend
    if not config.BQ_PROJECT or not config.BQ_LOCATION:
        raise SettingsError("APP_STORE=bigquery needs BQ_PROJECT and BQ_LOCATION.")
    return make_backend(BqSettings(config.BQ_PROJECT, config.BQ_LOCATION, settings.bq_app_dataset, settings.bq_secure_dataset))


def build_container(settings: AuthSettings, *, clock: Clock | None = None, channel: OtpChannel | None = None,
                    db_path: str | None = None, sleep: Callable[[float], None] = time.sleep,
                    check_personas: bool = True, backend=None) -> Container:
    """Wire the adapters. `channel`, `clock`, `db_path`, `backend` can be replaced by tests.

    APP_STORE=sqlite keeps the app data in the SQLite file (the default for one more release). APP_STORE=bigquery keeps all of
    it in BigQuery: no SQLite file is opened, and `backend` (a BigQuery or in-memory one) is the only storage."""
    settings.check_production()
    clock = clock or SystemClock()
    sender = None
    if channel is None:
        channel, sender = build_channel(settings)
    refresher = None
    if settings.app_store == "bigquery":
        from ..store.refresh import StoreRefresher
        backend = backend or _bigquery_backend(settings)
        store = BigQueryAuthStore(backend)
        planning = BigQueryPlanningRepository(backend)
    else:
        store = SqliteStore(db_path or settings.db_path)
        planning = SqlitePlanningRepository(store)
    hasher = Argon2PasswordHasher(settings.argon2_memory_kib, settings.argon2_time_cost, settings.argon2_parallelism)
    limiter = InMemoryRateLimiter(clock)
    policy = PasswordPolicy(hasher, settings.password_min_length, settings.password_max_length,
                            settings.password_history)
    personas = PersonaRegistry(store.personas, seed_on_empty=settings.app_store != "bigquery")
    if check_personas:
        personas.startup_check()  # seeds from config/personas.yaml when empty; refuses to start with none valid
    auditor = Auditor(store.audit, clock, settings.secret)
    sessions = SessionService(store.users, clock, settings)
    login = LoginService(store.users, hasher, limiter, sessions, auditor, clock, settings,
                         personas.audience_of)
    reset = PasswordResetService(store.users, store.otp, sessions, limiter, hasher, policy, channel, auditor, clock,
                                 settings, clear_lockout=login.clear_lockout, sleep=sleep)
    if settings.app_store == "bigquery":
        def changed(tables: list[str]) -> None:
            if "personas" in tables:
                personas.invalidate()  # a role edited in BigQuery applies on the next request, without a restart
        refresher = StoreRefresher([store.refresh, planning.refresh], settings.store_refresh_seconds, on_change=changed)
    return Container(settings, clock, store, hasher, limiter, sender, channel, policy, auditor, sessions, login, reset,
                     personas, planning, refresher=refresher, backend=backend if settings.app_store == "bigquery" else None)


_current: Container | None = None
_lock = threading.Lock()


def current_container() -> Container:
    """The process-wide container, built from the environment on first use."""
    global _current
    with _lock:
        if _current is None:
            _current = build_container(AuthSettings.from_env())
        return _current


def set_container(container: Container | None) -> None:
    """Replace (or clear) the process-wide container. Used by tests and the CLI."""
    global _current
    with _lock:
        _current = container
