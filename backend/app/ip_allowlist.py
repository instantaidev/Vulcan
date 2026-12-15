"""Only let requests from the client's networks reach the app (env IP_ALLOWLIST, comma-separated IPs or CIDRs).

Empty IP_ALLOWLIST = off (local development). /api/health stays open so Cloud Run's startup probe works.

Who is the caller? Google's front end APPENDS the address it saw to X-Forwarded-For, so the rightmost entry is the
real caller and anything a client wrote earlier in the header is ignored. When the request came through our own load
balancer, the rightmost entry is the load balancer itself (IP_TRUSTED_PROXIES), so we step one to the left; Cloud
Armor has already checked that address there.
"""

from __future__ import annotations

import html
import ipaddress
import logging

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

log = logging.getLogger("ip_allowlist")

OPEN_PATHS = frozenset({"/api/health", "/api/internal/scheduled-run"})  # the latter needs a Google-signed token (REL-006)

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(spec: str) -> list[Network]:
    """'1.2.3.4, 10.0.0.0/8, 2401:4900::/32' -> networks. A bad entry stops the server (fail fast)."""
    return [ipaddress.ip_network(part.strip(), strict=False) for part in (spec or "").split(",") if part.strip()]


def _ip(value: str):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def caller_ip(forwarded_for: str, peer: str | None, trusted: list[Network], trust_proxy: bool):
    """The caller's address: the rightmost X-Forwarded-For entry that is not one of our own proxies."""
    if trust_proxy and forwarded_for:
        for entry in reversed(forwarded_for.split(",")):
            ip = _ip(entry)
            if ip is None:
                return None  # malformed header: refuse rather than guess
            if not any(ip in net for net in trusted):
                return ip
        return None
    return _ip(peer) if peer else None


def _allowed(ip, allow: list[Network]) -> bool:
    if ip is None:
        return False
    if getattr(ip, "ipv4_mapped", None):  # ::ffff:1.2.3.4
        ip = ip.ipv4_mapped
    return any(ip.version == net.version and ip in net for net in allow)


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Access restricted</title>
<body style="font-family:system-ui,sans-serif;background:#f8fafc;color:#0b2442;display:grid;place-items:center;min-height:100vh;margin:0;padding:16px">
<div style="max-width:480px;background:#fff;border:1px solid #d6dade;border-radius:12px;padding:28px">
<h1 style="margin:0 0 12px;font-size:22px">Access restricted</h1>
<p style="margin:0 0 12px;line-height:1.5">This dashboard can only be opened from the company network.</p>
<p style="margin:0;line-height:1.5;color:#586571">Your address: <b>{ip}</b><br>If you are in the office and still see this, send this address to your administrator.</p>
</div></body></html>"""


class IpAllowlistMiddleware:
    """Pure ASGI middleware (no BaseHTTPMiddleware: no buffering of streamed or websocket traffic)."""

    def __init__(self, app, allow: list[Network], trusted: list[Network], trust_proxy: bool):
        self.app = app
        self.allow = allow
        self.trusted = trusted
        self.trust_proxy = trust_proxy

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not self.allow or scope.get("path") in OPEN_PATHS:
            return await self.app(scope, receive, send)
        request = Request(scope)
        forwarded = request.headers.get("x-forwarded-for", "")
        ip = caller_ip(forwarded, request.client.host if request.client else None, self.trusted, self.trust_proxy)
        if _allowed(ip, self.allow):
            return await self.app(scope, receive, send)

        log.warning("ip_denied ip=%s xff=%r path=%s", ip, forwarded, scope.get("path"))
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        shown = html.escape(str(ip) if ip else "unknown")
        if scope.get("path", "").startswith("/api/"):
            response = JSONResponse({"code": "ip_not_allowed", "message": f"Access from {shown} is not allowed."},
                                    status_code=403)
        else:
            response = HTMLResponse(_PAGE.format(ip=shown), status_code=403, headers={"Cache-Control": "no-store"})
        await response(scope, receive, send)
