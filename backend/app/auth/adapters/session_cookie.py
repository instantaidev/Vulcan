"""The session cookie: a signed payload, nothing stored on the server (change move-app-store-to-bigquery, D4).

value = base64url(JSON payload) + "." + base64url(HMAC-SHA256(secret, payload part)). The payload names the user, the
session_version it was issued under, and its times. The signature is compared in constant time; a value that does not parse or
verify is simply "no session".
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(secret: bytes, body: str) -> str:
    return _b64(hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest())


def encode(payload: dict, secret: bytes) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{body}.{_sign(secret, body)}"


def decode(value: str | None, secret: bytes) -> dict | None:
    """The payload if the signature is valid, else None. Never raises on garbage."""
    if not value or value.count(".") != 1:
        return None
    body, signature = value.split(".")
    try:
        if not hmac.compare_digest(signature.encode("ascii"), _sign(secret, body).encode("ascii")):
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeError):
        return None
    return payload if isinstance(payload, dict) else None
