import smtplib
import socket
from email import message_from_bytes

import pytest
from aiosmtpd.controller import Controller

from app.auth.adapters.channels.console import ConsoleOtpChannel
from app.auth.adapters.channels.email import EmailOtpChannel
from app.auth.adapters.channels.whatsapp import WhatsAppOtpChannel
from app.auth.adapters.email_senders.console import ConsoleEmailSender
from app.auth.adapters.email_senders.smtp import SmtpEmailSender
from app.auth.models import Recipient
from app.auth.ports import Attachment, ChannelNotConfigured

R = Recipient(user_id="u1", email="maya@example.com", display_name="Maya Chen")


class CapturingSender:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, text, html, *, attachments=()):
        from app.auth.models import DeliveryResult
        self.sent.append((to, subject, text, html))
        self.attachments = list(attachments)
        return DeliveryResult(True)


def test_console_channel_prints_labelled_block(capsys):
    assert ConsoleOtpChannel().send(R, "042913", "password_reset", 600).sent
    out = capsys.readouterr().out
    assert "DEVELOPMENT OTP" in out and "042913" in out and "maya@example.com" in out and "10 minutes" in out
    ConsoleOtpChannel().send(R, "", "password_changed_notice", 0)
    assert "password was changed" in capsys.readouterr().out


def test_console_email_sender_prints(capsys):
    assert ConsoleEmailSender().send("a@b.c", "Subj", "body text", "<p>x</p>").sent
    out = capsys.readouterr().out
    assert "DEVELOPMENT EMAIL" in out and "Subj" in out and "body text" in out


def test_email_channel_message_content():
    sender = CapturingSender()
    ch = EmailOtpChannel(sender, "Vulcan")
    assert ch.send(R, "042913", "password_reset", 600).sent
    to, subject, text, html = sender.sent[0]
    assert to == "maya@example.com" and "verification code" in subject
    assert "042913" in text and "042913" in html and "10 minutes" in text
    assert "ignore" in text.lower() and "http" not in text and "http" not in html
    assert ch.describe() == "sent to your email address"


def test_email_channel_notice_has_no_code_or_link():
    sender = CapturingSender()
    EmailOtpChannel(sender).send(R, "", "password_changed_notice", 0)
    _, subject, text, html = sender.sent[0]
    assert "changed" in subject and "http" not in text and "Your verification code" not in text


def test_email_channel_escapes_names():
    sender = CapturingSender()
    EmailOtpChannel(sender).send(Recipient("u", "a@b.c", "<script>x</script>"), "123456", "password_reset", 600)
    assert "<script>" not in sender.sent[0][3]


def test_whatsapp_placeholder_fails_fast():
    with pytest.raises(ChannelNotConfigured, match="WhatsApp"):
        WhatsAppOtpChannel()


class Collector:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(envelope.content)
        return "250 OK"


@pytest.fixture
def smtp_server():
    handler = Collector()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    controller = Controller(handler, hostname="127.0.0.1", port=port)
    controller.start()
    yield handler, port
    controller.stop()


def test_smtp_sender_delivers_text_and_html_with_code(smtp_server, caplog):
    handler, port = smtp_server
    sender = SmtpEmailSender("127.0.0.1", port, "", "s3cret-pass", starttls=False, sender="noreply@vulcan.test")
    assert EmailOtpChannel(sender).send(R, "482913", "password_reset", 600).sent
    assert len(handler.messages) == 1
    msg = message_from_bytes(handler.messages[0])
    assert msg["To"] == "maya@example.com" and msg["From"] == "noreply@vulcan.test"
    parts = {p.get_content_type(): p.get_payload(decode=True).decode() for p in msg.walk() if not p.is_multipart()}
    assert "482913" in parts["text/plain"] and "482913" in parts["text/html"]
    assert "482913" not in caplog.text and "s3cret-pass" not in caplog.text


def test_smtp_redirect_sends_everything_to_one_address(smtp_server):
    handler, port = smtp_server
    sender = SmtpEmailSender("127.0.0.1", port, "", "pw", starttls=False, sender="noreply@vulcan.test",
                             redirect_to="me@example.com")
    assert EmailOtpChannel(sender).send(R, "482913", "password_reset", 600).sent
    msg = message_from_bytes(handler.messages[0])
    assert msg["To"] == "me@example.com" and "maya@example.com" in msg["Subject"]


def test_smtp_otp_message_has_no_attachment(smtp_server):
    handler, port = smtp_server
    sender = SmtpEmailSender("127.0.0.1", port, "", "pw", starttls=False, sender="noreply@vulcan.test")
    assert EmailOtpChannel(sender).send(R, "482913", "password_reset", 600).sent
    msg = message_from_bytes(handler.messages[-1])
    assert msg.get_content_type() == "multipart/alternative"
    assert not [p for p in msg.walk() if p.get_filename()]


def test_smtp_sender_delivers_a_pdf_attachment_byte_identical(smtp_server, caplog):
    handler, port = smtp_server
    pdf = b"%PDF-1.4\n" + bytes(range(256)) * 40 + b"\n%%EOF"
    sender = SmtpEmailSender("127.0.0.1", port, "", "s3cret-pass", starttls=False, sender="noreply@vulcan.test")
    assert sender.send("a@b.c", "Report", "plain body", "<p>html body</p>",
                       attachments=[Attachment("VULCAN_Delays.pdf", "application/pdf", pdf)]).sent
    msg = message_from_bytes(handler.messages[-1])
    assert msg.get_content_type() == "multipart/mixed"
    kinds = [p.get_content_type() for p in msg.get_payload()]
    assert kinds == ["multipart/alternative", "application/pdf"]
    pdf_part = msg.get_payload()[1]
    assert pdf_part.get_filename() == "VULCAN_Delays.pdf" and pdf_part.get_payload(decode=True) == pdf
    assert "s3cret-pass" not in caplog.text


def test_console_sender_logs_attachment_name_and_size_only(capsys):
    data = b"SECRET-PDF-BYTES" * 1000
    assert ConsoleEmailSender().send("a@b.c", "S", "t", "<p>x</p>",
                                     attachments=[Attachment("r.pdf", "application/pdf", data)]).sent
    out = capsys.readouterr().out
    assert "attachment r.pdf (16 KB)" in out and "SECRET-PDF-BYTES" not in out


def test_smtp_failure_returns_result_without_leaking(caplog):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # nothing listens here
    result = SmtpEmailSender("127.0.0.1", port, "u", "hunter2-password", True, "x@y.z", timeout=1).send(
        "a@b.c", "s", "t", "h")
    assert not result.sent and result.reason.startswith("smtp_")
    assert "hunter2" not in caplog.text
