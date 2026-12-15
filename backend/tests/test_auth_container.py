import pytest

from app.auth.adapters.channels.console import ConsoleOtpChannel
from app.auth.adapters.channels.email import EmailOtpChannel
from app.auth.adapters.email_senders.console import ConsoleEmailSender
from app.auth.adapters.email_senders.smtp import SmtpEmailSender
from app.auth.container import build_container
from app.auth.ports import ChannelNotConfigured
from app.auth.settings import AuthSettings, SettingsError


def settings(**kw):
    return AuthSettings(auth_mode="local", secret="s" * 40, db_path=":memory:", **kw)


def test_console_is_the_local_default():
    c = build_container(settings())
    assert isinstance(c.channel, ConsoleOtpChannel) and c.sender is None


def test_email_with_console_sender():
    c = build_container(settings(otp_channel="email", email_sender="console"))
    assert isinstance(c.channel, EmailOtpChannel) and isinstance(c.sender, ConsoleEmailSender)


def test_email_with_smtp_sender():
    c = build_container(settings(otp_channel="email", email_sender="smtp", smtp_host="h", smtp_from="a@b.c"))
    assert isinstance(c.sender, SmtpEmailSender)


def test_smtp_needs_host_and_from():
    with pytest.raises(SettingsError, match="SMTP_HOST and SMTP_FROM"):
        build_container(settings(otp_channel="email", email_sender="smtp"))


def test_whatsapp_fails_fast():
    with pytest.raises(ChannelNotConfigured, match="not implemented"):
        build_container(settings(otp_channel="whatsapp"))


@pytest.mark.parametrize("kw,fragment", [
    ({"otp_channel": "carrier-pigeon"}, "OTP_CHANNEL"),
    ({"otp_channel": "email", "email_sender": "telegram"}, "EMAIL_SENDER"),
    ({"app_env": "production", "otp_channel": "email", "email_sender": "console", "cookie_secure": True}, "EMAIL_SENDER=console"),
    ({"app_env": "production", "otp_channel": "console"}, "OTP_CHANNEL=console"),
])
def test_refusals(kw, fragment):
    with pytest.raises(SettingsError, match=fragment):
        build_container(settings(**kw))


def test_channel_and_clock_can_be_injected():
    from tests.fakes import FakeClock, RecordingChannel
    ch, clock = RecordingChannel(), FakeClock()
    c = build_container(settings(), channel=ch, clock=clock)
    assert c.channel is ch and c.clock is clock
