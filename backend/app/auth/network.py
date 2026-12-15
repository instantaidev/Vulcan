"""Role-aware network rule (client, 28 Nov 2026): management may use the dashboard from anywhere; everyone else (the
employee portal: planners and department admins) only from the Vulcan office networks in EMPLOYEE_IP_ALLOWLIST.

Checked after the password at sign-in (so the rule never tells a stranger whether an account exists) and on every request
that uses a session (so a laptop taken home, or a copied cookie, does not get round it). An empty list turns it off.
The caller's address is read the same way as the site-wide allowlist (app/ip_allowlist.py): the rightmost X-Forwarded-For
entry that is not our own proxy, so a client cannot fake it.
"""

from __future__ import annotations

from functools import lru_cache

from fastapi import Request

from .. import config
from ..ip_allowlist import caller_ip, parse_networks
from .services.common import AuthError

MANAGEMENT = "management"


class NetworkNotAllowed(AuthError):
    status = 403
    code = "network_not_allowed"
    message = "Planning pages are available only from the Vulcan office network. Please connect from the office."


@lru_cache(maxsize=8)
def _networks(spec: str):
    return tuple(parse_networks(spec))


def employee_networks():
    return _networks(config.EMPLOYEE_IP_ALLOWLIST)


def audience_of(user, c) -> str | None:
    """The audience of the user's role; None when the role cannot be read (then the office rule applies)."""
    return c.personas.audience_of(user.persona_id)


def allowed(request: Request, user, c) -> tuple[bool, str | None]:
    """(allowed, caller ip). Management, demo mode and an empty list are always allowed."""
    nets = employee_networks()
    if not nets or c.settings.auth_mode != "local" or audience_of(user, c) == MANAGEMENT:
        return True, None
    ip = caller_ip(request.headers.get("x-forwarded-for", ""), request.client.host if request.client else None,
                   list(_networks(config.IP_TRUSTED_PROXIES)), c.settings.trust_proxy_headers)
    if ip is None:
        return False, None
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return any(ip.version == n.version and ip in n for n in nets), str(ip)


def require_network(request: Request, user, c) -> None:
    ok, ip = allowed(request, user, c)
    if not ok:
        raise NetworkNotAllowed(extra={"ip": ip})
