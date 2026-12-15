"""OtpChannel that prints the code to the server output. Local development only."""

import sys

from ...models import DeliveryResult, Purpose, Recipient


class ConsoleOtpChannel:
    name = "console"

    def send(self, recipient: Recipient, code: str, purpose: Purpose, ttl_seconds: int) -> DeliveryResult:
        bar = "=" * 64
        if purpose == "password_reset":
            body = f" Code:      {code}\n Valid for: {ttl_seconds // 60} minutes ({ttl_seconds} s)"
        else:
            body = " Notice:    your password was changed"
        print(f"\n{bar}\n DEVELOPMENT OTP (OTP_CHANNEL=console, not delivered)\n Recipient: {recipient.email}\n"
              f"{body}\n{bar}\n", file=sys.stdout, flush=True)
        return DeliveryResult(True)

    def describe(self) -> str:
        return "sent to your email address"
