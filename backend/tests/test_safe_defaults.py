"""DEP-001 (9 Dec 2026): leaving APP_ENV or AUTH_MODE out never starts an open demo app."""

import pytest

from app.auth.settings import AuthSettings, SettingsError


@pytest.fixture
def env(monkeypatch):
    for k in ("APP_ENV", "AUTH_MODE", "AUTH_SECRET", "SESSION_SECRET", "OTP_CHANNEL", "EMAIL_SENDER", "K_SERVICE", "APP_STORE"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_missing_app_env_is_production_and_refuses_an_unsafe_start(env):
    with pytest.raises(SettingsError) as e:
        AuthSettings.from_env()
    assert "APP_ENV=production" in str(e.value) and "APP_ENV=local" in str(e.value)  # says how to develop locally


def test_missing_auth_mode_is_real_login(env):
    env.setenv("APP_ENV", "local")
    assert AuthSettings.from_env().auth_mode == "local"


def test_missing_app_env_with_demo_is_refused(env):
    env.setenv("AUTH_MODE", "demo")
    with pytest.raises(SettingsError) as e:
        AuthSettings.from_env()
    assert "AUTH_MODE=demo" in str(e.value)


def test_explicit_local_demo_still_works_for_development(env):
    env.setenv("APP_ENV", "local")
    env.setenv("AUTH_MODE", "demo")
    s = AuthSettings.from_env()
    assert (s.app_env, s.auth_mode) == ("local", "demo")


def test_cloud_run_must_say_production(env):
    env.setenv("K_SERVICE", "sap-dashboard")
    env.setenv("APP_ENV", "local")
    env.setenv("AUTH_MODE", "demo")
    with pytest.raises(SettingsError) as e:
        AuthSettings.from_env()
    assert "Cloud Run" in str(e.value)


def test_a_complete_production_configuration_starts(env):
    env.setenv("K_SERVICE", "sap-dashboard")
    for k, v in {"APP_ENV": "production", "AUTH_MODE": "local", "AUTH_SECRET": "a" * 48, "SESSION_SECRET": "b" * 48,
                 "OTP_CHANNEL": "email", "EMAIL_SENDER": "smtp", "APP_STORE": "bigquery"}.items():
        env.setenv(k, v)
    s = AuthSettings.from_env()
    assert s.app_env == "production" and s.secure_cookie
