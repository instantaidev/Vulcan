"""OtpChannel that emails the code through any EmailSender. No links, no tokens in the message."""

from __future__ import annotations

from html import escape

from ...models import DeliveryResult, Purpose, Recipient
from ...ports import EmailSender


class EmailOtpChannel:
    name = "email"

    def __init__(self, sender: EmailSender, app_name: str = "Vulcan"):
        self._sender, self._app = sender, app_name

    def describe(self) -> str:
        return "sent to your email address"

    def send(self, recipient: Recipient, code: str, purpose: Purpose, ttl_seconds: int) -> DeliveryResult:
        subject, text, html = self.render(recipient, code, purpose, ttl_seconds)
        return self._sender.send(recipient.email, subject, text, html)

    def render(self, recipient: Recipient, code: str, purpose: Purpose, ttl_seconds: int) -> tuple[str, str, str]:
        name = recipient.display_name.split(" ")[0] if recipient.display_name else "there"
        if purpose == "password_changed_notice":
            subject = f"Your {self._app} password was changed"
            lines = [f"Hello {name},", "", f"The password for your {self._app} account was just changed.",
                     "If this was you, no action is needed.",
                     "If it was not you, contact your administrator right away."]
            return subject, "\n".join(lines), self._html(lines, None)
        minutes = max(ttl_seconds // 60, 1)
        subject = f"Your {self._app} verification code"
        lines = [f"Hello {name},", "", f"Your verification code is: {code}",
                 f"It is valid for {minutes} minutes and can be used once.", "",
                 "If you did not ask for this, you can ignore this message. Your password has not changed."]
        return subject, "\n".join(lines), self._html(lines, code)

    @staticmethod
    def _html(lines: list[str], code: str | None) -> str:
        paragraphs = []
        for line in lines:
            if not line:
                continue
            if code and code in line:
                before, _, _ = line.partition(code)
                paragraphs.append(f'<p style="margin:16px 0">{escape(before)}<br>'
                                  f'<span style="font-size:32px;letter-spacing:6px;font-weight:600;'
                                  f'color:#0b2442">{escape(code)}</span></p>')
            else:
                paragraphs.append(f'<p style="margin:12px 0">{escape(line)}</p>')
        return ('<html><body style="font-family:Arial,Helvetica,sans-serif;color:#454343;font-size:15px">'
                + "".join(paragraphs) + "</body></html>")
