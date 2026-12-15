import pytest

from app.auth.settings import AuthSettings, SettingsError

ENV_NAMES = ["AUTH_MODE", "APP_ENV", "AUTH_SECRET", "AUTH_DB_PATH", "COOKIE_SECURE", "OTP_CHANNEL", "OTP_TTL_SECONDS",
             "OTP_MAX_ATTEMPTS", "OTP_RESEND_SECONDS", "OTP_MAX_SENDS_PER_HOUR", "EMAIL_SENDER", "SMTP_HOST",
             "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_STARTTLS", "SMTP_FROM", "ADMIN_CONTACT_EMAIL",
             "SESSION_IDLE_SECONDS", "LOCKOUT_MAX_FAILURES", "PASSWORD_MIN_LENGTH", "SESSION_SECRET", "APP_STORE",
             "BQ_APP_DATASET", "BQ_SECURE_DATASET", "APP_STORE_REFRESH_SECONDS"]


@pytest.fixture
def clean_env(monkeypatch):
    for n in ENV_NAMES:
        monkeypatch.delenv(n, raising=False)
    return monkeypatch


def production(env, **overrides):
    values = {"APP_ENV": "production", "AUTH_MODE": "local", "AUTH_SECRET": "x" * 40, "SESSION_SECRET": "y" * 40, "OTP_CHANNEL": "email",
              "EMAIL_SENDER": "smtp", "SMTP_HOST": "smtp.example.com", "APP_STORE": "bigquery", **overrides}
    for k, v in values.items():
        env.setenv(k, v)


def test_defaults(clean_env, caplog):
    clean_env.setenv("APP_ENV", "local")  # development says so; without it the app is production (DEP-001)
    s = AuthSettings.from_env()
    assert (s.auth_mode, s.app_env, s.otp_channel, s.email_sender) == ("local", "local", "console", "console")
    assert (s.otp_ttl_seconds, s.otp_max_attempts, s.otp_resend_seconds, s.otp_max_sends_per_hour) == (600, 5, 30, 5)
    assert (s.session_idle_seconds, s.session_absolute_seconds) == (3600, 43200)
    assert (s.remember_idle_seconds, s.remember_absolute_seconds) == (7 * 86400, 30 * 86400)
    assert (s.lockout_max_failures, s.lockout_window_seconds, s.lockout_seconds) == (5, 900, 900)
    assert (s.password_min_length, s.password_history) == (12, 5)
    assert s.db_path.endswith("backend/data/app.db") and s.secure_cookie is False
    assert len(s.secret) >= 32  # generated in memory
    assert "AUTH_SECRET" in caplog.text


def test_environment_overrides(clean_env):
    clean_env.setenv("APP_ENV", "local")
    clean_env.setenv("OTP_RESEND_SECONDS", "45")
    clean_env.setenv("LOCKOUT_MAX_FAILURES", "3")
    clean_env.setenv("AUTH_DB_PATH", ":memory:")
    clean_env.setenv("AUTH_SECRET", "abc")
    s = AuthSettings.from_env()
    assert (s.otp_resend_seconds, s.lockout_max_failures, s.db_path, s.secret) == (45, 3, ":memory:", "abc")


def test_invalid_values_are_refused(clean_env):
    clean_env.setenv("OTP_TTL_SECONDS", "ten")
    with pytest.raises(SettingsError, match="OTP_TTL_SECONDS"):
        AuthSettings.from_env()
    clean_env.delenv("OTP_TTL_SECONDS")
    clean_env.setenv("AUTH_MODE", "magic")
    with pytest.raises(SettingsError, match="AUTH_MODE"):
        AuthSettings.from_env()


def test_safe_production_configuration_is_accepted(clean_env):
    production(clean_env)
    s = AuthSettings.from_env()
    assert s.secure_cookie is True


@pytest.mark.parametrize("override,fragment", [
    ({"AUTH_MODE": "demo"}, "AUTH_MODE=demo"),
    ({"AUTH_SECRET": ""}, "AUTH_SECRET"),
    ({"SESSION_SECRET": ""}, "SESSION_SECRET is missing"),
    ({"OTP_CHANNEL": "console"}, "OTP_CHANNEL=console"),
    ({"EMAIL_SENDER": "console"}, "EMAIL_SENDER=console"),
])
def test_unsafe_production_settings_are_refused(clean_env, override, fragment):
    production(clean_env, **override)
    with pytest.raises(SettingsError, match=fragment):
        AuthSettings.from_env()


def test_cookie_not_secure_is_refused_in_production():
    s = AuthSettings(app_env="production", auth_mode="local", secret="x", otp_channel="email", email_sender="smtp",
                     cookie_secure=False)
    assert s.secure_cookie is True  # production forces Secure, so this configuration cannot be unsafe
    object.__setattr__(s, "app_env", "local")
    assert s.secure_cookie is False


def test_store_settings_defaults_and_validation(clean_env):
    clean_env.setenv("APP_ENV", "local")
    s = AuthSettings.from_env()
    assert (s.app_store, s.bq_app_dataset, s.bq_secure_dataset, s.store_refresh_seconds) == ("sqlite", "vulcan_app", "vulcan_app_secure", 60)
    clean_env.setenv("APP_STORE", "bigquery")
    clean_env.setenv("BQ_APP_DATASET", "my_app")
    clean_env.setenv("SESSION_SECRET", "s" * 32)
    t = AuthSettings.from_env()
    assert (t.app_store, t.bq_app_dataset, t.session_secret) == ("bigquery", "my_app", "s" * 32)


@pytest.mark.parametrize("name,value,fragment", [
    ("APP_STORE", "mongo", "APP_STORE must be"),
    ("BQ_APP_DATASET", "bad name;", "BQ_APP_DATASET"),
    ("BQ_SECURE_DATASET", "a.b", "BQ_SECURE_DATASET"),
    ("APP_STORE_REFRESH_SECONDS", "1", "at least 5"),
    ("SESSION_SECRET", "short", "at least 32 bytes"),
])
def test_bad_store_settings_are_refused(clean_env, name, value, fragment):
    clean_env.setenv(name, value)
    with pytest.raises(SettingsError, match=fragment):
        AuthSettings.from_env()


def test_production_refuses_the_sqlite_store(clean_env):
    """ARC-003 (10 Dec 2026): production runs on BigQuery only."""
    production(clean_env, APP_STORE="sqlite")
    with pytest.raises(SettingsError, match="APP_STORE=sqlite"):
        AuthSettings.from_env()
