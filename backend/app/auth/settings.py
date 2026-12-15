"""AuthSettings: every auth-related environment variable, read and validated in one place."""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from .. import config  # noqa: F401  (loads backend/.env before we read the environment)

log = logging.getLogger("auth")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent


class SettingsError(RuntimeError):
    """Unsafe or invalid configuration. The app refuses to start."""


def _env(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    return default if raw is None or raw.strip() == "" else raw.strip()


def _int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise SettingsError(f"{name} must be a whole number, got '{raw}'.") from None


def _bool(name: str, default: bool | None) -> bool | None:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in ("1", "true", "yes", "on")


def _resolve_path(raw: str) -> str:
    """Relative database paths are relative to backend/, not to wherever the server was started."""
    if raw == ":memory:":
        return raw
    path = Path(raw)
    return str(path if path.is_absolute() else BACKEND_DIR / path)


@dataclass(frozen=True)
class AuthSettings:
    auth_mode: str = "demo"  # local | demo
    app_env: str = "local"  # local | production
    secret: str = ""
    db_path: str = str(BACKEND_DIR / "data" / "app.db")
    # Where app data lives (change move-app-store-to-bigquery): sqlite for one more release, then bigquery only.
    app_store: str = "sqlite"  # sqlite | bigquery
    bq_app_dataset: str = "vulcan_app"
    bq_secure_dataset: str = "vulcan_app_secure"  # password hashes: readable by the app's service account only
    store_refresh_seconds: int = 60
    session_secret: str = ""  # signs the session cookie (at least 32 bytes); falls back to `secret` where unset
    cookie_secure: bool = False
    frontend_origin: str = "http://localhost:5173"  # one origin, or several comma-separated; the first is used in links

    @property
    def frontend_origins(self) -> tuple[str, ...]:
        """Every origin the app is served from (e.g. the load balancer address and the run.app URL during a move)."""
        return tuple(o.strip().rstrip("/") for o in self.frontend_origin.split(",") if o.strip())

    # OTP
    otp_channel: str = "console"  # console | email | whatsapp
    otp_length: int = 6
    otp_ttl_seconds: int = 600
    otp_max_attempts: int = 5
    otp_resend_seconds: int = 30
    otp_max_sends_per_hour: int = 5
    otp_max_sends_per_hour_per_ip: int = 10
    reset_token_ttl_seconds: int = 600
    forgot_min_seconds: float = 0.25  # minimum time `forgot` takes, so unknown emails cost as long as real ones

    # Sessions
    session_idle_seconds: int = 60 * 60
    session_absolute_seconds: int = 12 * 60 * 60
    remember_idle_seconds: int = 7 * 24 * 60 * 60
    remember_absolute_seconds: int = 30 * 24 * 60 * 60
    session_touch_seconds: int = 300  # a cookie is re-issued with a new `last` when it is this old

    # Lockout
    lockout_max_failures: int = 5
    lockout_window_seconds: int = 15 * 60
    lockout_seconds: int = 15 * 60
    ip_max_failures: int = 20

    # Passwords
    password_min_length: int = 12
    password_max_length: int = 128
    password_history: int = 5
    argon2_memory_kib: int = 19456
    argon2_time_cost: int = 2
    argon2_parallelism: int = 1

    # Email
    email_sender: str = "console"  # console | smtp
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    smtp_from: str = ""
    smtp_redirect_to: str = ""  # when set, every email goes here instead (demos and rehearsals)
    admin_contact_email: str = ""

    app_name: str = "Vulcan"
    trust_proxy_headers: bool = False  # true behind a proxy that sets X-Forwarded-For (for example Cloud Run)

    @property
    def secure_cookie(self) -> bool:
        return self.cookie_secure or self.app_env == "production"

    @classmethod
    def from_env(cls) -> "AuthSettings":
        d = cls()
        # DEP-001 (9 Dec 2026): a setting left out must never open the app. A missing APP_ENV means production (with
        # its startup safety checks) and a missing AUTH_MODE means real login. Development says APP_ENV=local
        # (backend/.env, .env.example); the persona-picker demo also says AUTH_MODE=demo.
        app_env = _env("APP_ENV", "production").lower()
        auth_mode = _env("AUTH_MODE", "local").lower()
        if app_env not in ("local", "production"):
            raise SettingsError(f"APP_ENV must be 'local' or 'production', got '{app_env}'.")
        if auth_mode not in ("local", "demo"):
            raise SettingsError(f"AUTH_MODE must be 'local' or 'demo', got '{auth_mode}'.")
        if os.getenv("K_SERVICE") and app_env != "production":  # Cloud Run sets K_SERVICE in every container
            raise SettingsError("This is Cloud Run: APP_ENV must be 'production' (it turns on the startup safety checks).")

        secret = _env("AUTH_SECRET")
        if not secret and app_env == "local":
            secret = secrets.token_urlsafe(48)
            log.warning("AUTH_SECRET is not set: using a random in-memory secret. Reset codes and sessions "
                        "will not survive a restart. Set AUTH_SECRET in backend/.env to keep them.")

        app_store = _env("APP_STORE", d.app_store).lower()
        if app_store not in ("sqlite", "bigquery"):
            raise SettingsError(f"APP_STORE must be 'sqlite' or 'bigquery', got '{app_store}'.")
        names = {"BQ_APP_DATASET": _env("BQ_APP_DATASET", d.bq_app_dataset), "BQ_SECURE_DATASET": _env("BQ_SECURE_DATASET", d.bq_secure_dataset)}
        for key, value in names.items():
            if not all(ch.isalnum() or ch in "_-" for ch in value):
                raise SettingsError(f"{key} has characters that are not allowed in a BigQuery dataset name.")
        refresh = _int("APP_STORE_REFRESH_SECONDS", d.store_refresh_seconds)
        if refresh < 5:
            raise SettingsError("APP_STORE_REFRESH_SECONDS must be at least 5.")
        session_secret = os.getenv("SESSION_SECRET", "").strip()
        if session_secret and len(session_secret.encode("utf-8")) < 32:
            raise SettingsError("SESSION_SECRET must be at least 32 bytes.")
        s = cls(
            app_store=app_store, bq_app_dataset=names["BQ_APP_DATASET"], bq_secure_dataset=names["BQ_SECURE_DATASET"],
            store_refresh_seconds=refresh, session_secret=session_secret,
            auth_mode=auth_mode, app_env=app_env, secret=secret,
            db_path=_resolve_path(_env("AUTH_DB_PATH", d.db_path)),
            cookie_secure=bool(_bool("COOKIE_SECURE", False)),
            frontend_origin=_env("FRONTEND_ORIGIN", d.frontend_origin),
            otp_channel=_env("OTP_CHANNEL", d.otp_channel).lower(),
            otp_ttl_seconds=_int("OTP_TTL_SECONDS", d.otp_ttl_seconds),
            otp_max_attempts=_int("OTP_MAX_ATTEMPTS", d.otp_max_attempts),
            otp_resend_seconds=_int("OTP_RESEND_SECONDS", d.otp_resend_seconds),
            otp_max_sends_per_hour=_int("OTP_MAX_SENDS_PER_HOUR", d.otp_max_sends_per_hour),
            otp_max_sends_per_hour_per_ip=_int("OTP_MAX_SENDS_PER_HOUR_PER_IP", d.otp_max_sends_per_hour_per_ip),
            reset_token_ttl_seconds=_int("RESET_TOKEN_TTL_SECONDS", d.reset_token_ttl_seconds),
            session_idle_seconds=_int("SESSION_IDLE_SECONDS", d.session_idle_seconds),
            session_absolute_seconds=_int("SESSION_ABSOLUTE_SECONDS", d.session_absolute_seconds),
            remember_idle_seconds=_int("REMEMBER_IDLE_SECONDS", d.remember_idle_seconds),
            remember_absolute_seconds=_int("REMEMBER_ABSOLUTE_SECONDS", d.remember_absolute_seconds),
            lockout_max_failures=_int("LOCKOUT_MAX_FAILURES", d.lockout_max_failures),
            lockout_window_seconds=_int("LOCKOUT_WINDOW_SECONDS", d.lockout_window_seconds),
            lockout_seconds=_int("LOCKOUT_SECONDS", d.lockout_seconds),
            password_min_length=_int("PASSWORD_MIN_LENGTH", d.password_min_length),
            email_sender=_env("EMAIL_SENDER", d.email_sender).lower(),
            smtp_host=_env("SMTP_HOST"), smtp_port=_int("SMTP_PORT", d.smtp_port),
            smtp_username=_env("SMTP_USERNAME"), smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_starttls=bool(_bool("SMTP_STARTTLS", True)),
            smtp_from=_env("SMTP_FROM"), smtp_redirect_to=_env("SMTP_REDIRECT_TO"), admin_contact_email=_env("ADMIN_CONTACT_EMAIL"),
            trust_proxy_headers=bool(_bool("TRUST_PROXY_HEADERS", False)),
        )
        s.check_production()
        return s

    def check_production(self) -> None:
        """Refuse unsafe production configurations (design D2)."""
        if self.app_env != "production":
            return
        problems = []
        if self.auth_mode == "demo":
            problems.append("AUTH_MODE=demo trusts the browser's X-Persona header; use AUTH_MODE=local")
        if not self.secret:
            problems.append("AUTH_SECRET is missing (needed to protect reset codes and sessions)")
        if not self.session_secret:
            problems.append("SESSION_SECRET is missing (needed to sign the session cookie; at least 32 bytes)")
        if not self.secure_cookie:
            problems.append("session cookies would not be Secure")
        if self.otp_channel == "console":
            problems.append("OTP_CHANNEL=console prints codes to the log; choose email")
        if self.email_sender == "console":
            problems.append("EMAIL_SENDER=console prints messages to the log; choose smtp")
        if self.app_store != "bigquery":  # ARC-003 (10 Dec 2026): one production mode
            problems.append("APP_STORE=sqlite keeps data inside the container (lost on restart); production uses APP_STORE=bigquery")
        if problems:
            raise SettingsError("Unsafe configuration for APP_ENV=production: " + "; ".join(problems) + ". "
                                "(For development on a laptop set APP_ENV=local in backend/.env.)")
