"""Request-time identity: the current user, the effective persona, and the admin check."""

from __future__ import annotations

from fastapi import HTTPException, Request

from ..personas import Persona, effective_persona
from .container import Container, current_container
from .models import User
from .services.session_service import SessionInvalid

COOKIE_NAME = "sid"


def client_ip(request: Request, trust_proxy: bool) -> str | None:
    """The caller's address for rate limits and lockouts (SEC-004, 9 Dec 2026): read like the IP allowlist does, the
    rightmost X-Forwarded-For entry that is not our own load balancer or Google front end (IP_TRUSTED_PROXIES). The
    leftmost entry is whatever the client sent, so one attacker could rotate it, or put the office address there and
    lock the office out. A malformed header falls back to the peer address."""
    from .. import config
    from ..ip_allowlist import caller_ip, parse_networks
    peer = request.client.host if request.client else None
    ip = caller_ip(request.headers.get("x-forwarded-for", ""), peer, parse_networks(config.IP_TRUSTED_PROXIES), trust_proxy)
    if ip is None:
        return peer
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return str(ip)


def user_and_session(request: Request, container: Container | None = None):
    """The signed-in, enabled user and their session, or SessionInvalid / SessionExpired (HTTP 401)."""
    c = container or current_container()
    session = c.sessions.resolve(request.cookies.get(COOKIE_NAME))
    user = c.store.users.get(session.user_id)
    if user is None or user.disabled:  # disabling a user ends their sessions at once
        raise SessionInvalid()
    from .network import require_network
    require_network(request, user, c)  # employees: office networks only, on every request (management: anywhere)
    if session.renewed_token:  # the cookie is re-issued with a new `last`; RenewCookieMiddleware sends it
        request.state.renewed_session = (session.renewed_token, session.remember)
    return user, session


def user_from_session(request: Request, container: Container | None = None) -> User:
    return user_and_session(request, container)[0]


def current_user(request: Request) -> User:
    return user_from_session(request)


def require_admin(request: Request) -> User:
    user = user_from_session(request)
    if not user.is_admin:
        raise HTTPException(403, "Administrator access required.")
    return user


def persona_for(user: User, container: Container | None = None) -> Persona:
    c = container or current_container()
    base = c.personas.get(user.persona_id)
    if base is None:
        c.auditor.record("persona_unavailable", "fail", user_id=user.id, persona=user.persona_id)
        raise HTTPException(403, "Your role is not available. Ask an administrator.")
    return effective_persona(base, user.display_name, user.scope)


def resolve_persona(request: Request, x_persona: str | None) -> Persona:
    """local mode: from the session only (X-Persona is ignored). demo mode: the simulated header, as before."""
    c = current_container()
    if c.settings.auth_mode == "local":
        return persona_for(user_from_session(request, c), c)
    if not x_persona:
        raise HTTPException(401, "Missing X-Persona header. Log in by choosing a persona.")
    personas = c.personas.all()
    persona = personas.get(x_persona)
    if not persona:
        raise HTTPException(401, f"Unknown persona '{x_persona}'. Valid: {', '.join(personas)}")
    if persona.requires_user_scope:  # the demo picker has no user departments: fail closed
        return effective_persona(persona, persona.name, None)
    return persona
