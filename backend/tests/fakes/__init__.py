"""Test doubles for the auth ports."""

from app.auth.models import DeliveryResult, Purpose, Recipient


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0):
        self.t = start

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class RecordingChannel:
    """OtpChannel that records every call and can be told to fail."""
    name = "recording"

    def __init__(self, fail: str | None = None):
        self.sent: list[dict] = []
        self.fail = fail

    def send(self, recipient: Recipient, code: str, purpose: Purpose, ttl_seconds: int) -> DeliveryResult:
        if self.fail:
            return DeliveryResult(False, self.fail)
        self.sent.append({"recipient": recipient, "code": code, "purpose": purpose, "ttl": ttl_seconds})
        return DeliveryResult(True)

    def describe(self) -> str:
        return "sent to your email address"

    def codes(self, purpose: str = "password_reset") -> list[str]:
        return [m["code"] for m in self.sent if m["purpose"] == purpose]

    def last_code(self) -> str:
        return self.codes()[-1]

    def notices(self) -> list[dict]:
        return [m for m in self.sent if m["purpose"] == "password_changed_notice"]
