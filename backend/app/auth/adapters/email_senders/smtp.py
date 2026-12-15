"""EmailSender over plain SMTP (stdlib smtplib). Works with any provider that offers SMTP.

Never logs the password, the message body, the code or attachment contents.
"""

import logging
import smtplib
import ssl
from typing import Sequence
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from ...models import DeliveryResult
from ...ports import Attachment

log = logging.getLogger("auth")


class SmtpEmailSender:
    def __init__(self, host: str, port: int, username: str, password: str, starttls: bool, sender: str,
                 timeout: float = 10.0, redirect_to: str = ""):
        self._host, self._port, self._username, self._password = host, port, username, password
        self._starttls, self._from, self._timeout = starttls, sender, timeout
        self._redirect_to = redirect_to.strip()  # SMTP_REDIRECT_TO: send everything here, not to the real recipient

    def send(self, to: str, subject: str, text: str, html: str, *,
             attachments: Sequence[Attachment] = ()) -> DeliveryResult:
        msg = EmailMessage()
        if self._redirect_to:
            subject, to = f"[for {to}] {subject}", self._redirect_to
        msg["From"], msg["To"], msg["Subject"] = self._from, to, subject
        msg["Date"], msg["Message-ID"] = formatdate(localtime=False), make_msgid()
        msg.set_content(text)
        msg.add_alternative(html, subtype="html")
        for a in attachments:
            maintype, _, subtype = a.content_type.partition("/")
            msg.add_attachment(a.data, maintype=maintype or "application", subtype=subtype or "octet-stream",
                               filename=a.filename)
        try:
            if self._port == 465:
                client = smtplib.SMTP_SSL(self._host, self._port, timeout=self._timeout,
                                          context=ssl.create_default_context())
            else:
                client = smtplib.SMTP(self._host, self._port, timeout=self._timeout)
            with client:
                if self._starttls and self._port != 465:
                    client.starttls(context=ssl.create_default_context())
                if self._username:
                    client.login(self._username, self._password)
                client.send_message(msg)
        except Exception as exc:  # noqa: BLE001 - report the type only: messages can echo credentials or addresses
            log.error("SMTP delivery to %s:%s failed: %s", self._host, self._port, type(exc).__name__)
            return DeliveryResult(False, f"smtp_{type(exc).__name__}")
        return DeliveryResult(True)
