"""WhatsApp placeholder. The client has not decided on WhatsApp Business yet (Meta account, number, template
approval, and whether phone numbers may be stored). Selecting it fails fast with a clear message."""

from ...models import DeliveryResult, Purpose, Recipient
from ...ports import ChannelNotConfigured

MESSAGE = ("OTP_CHANNEL=whatsapp is selected but the WhatsApp adapter is not implemented yet "
           "(see app/auth/adapters/channels/whatsapp.py). Use OTP_CHANNEL=console or email.")


class WhatsAppOtpChannel:
    name = "whatsapp"

    def __init__(self, *args, **kwargs):
        raise ChannelNotConfigured(MESSAGE)

    def send(self, recipient: Recipient, code: str, purpose: Purpose, ttl_seconds: int) -> DeliveryResult:
        raise ChannelNotConfigured(MESSAGE)

    def describe(self) -> str:
        return "sent to your WhatsApp number"
