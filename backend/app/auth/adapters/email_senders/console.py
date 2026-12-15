"""EmailSender that prints the message. Local development only (refused when APP_ENV=production)."""

import sys
from typing import Sequence

from ...models import DeliveryResult
from ...ports import Attachment


class ConsoleEmailSender:
    def send(self, to: str, subject: str, text: str, html: str, *,
             attachments: Sequence[Attachment] = ()) -> DeliveryResult:
        bar = "=" * 64
        print(f"\n{bar}\n DEVELOPMENT EMAIL (EMAIL_SENDER=console, not delivered)\n To: {to}\n Subject: {subject}\n"
              f"{bar}\n{text}\n{bar}", file=sys.stdout, flush=True)
        for a in attachments:  # name and size only, never the bytes
            print(f" attachment {a.filename} ({max(1, round(len(a.data) / 1024))} KB)", flush=True)
        print(flush=True)
        return DeliveryResult(True)
