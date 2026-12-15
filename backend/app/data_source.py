"""The data source of the current request: `simulated` (built-in sample data), `sap` (the SAP connector) or `bigquery` (the SAP data warehouse).

The source belongs to the session (chosen at login), not to the server. A router-level dependency,
`bind_data_source`, resolves it for every request and stores it in a ContextVar; `current()` reads it anywhere
below, including worker threads started for the request (they inherit a copy of the context).
"""

from __future__ import annotations

from contextvars import ContextVar

from fastapi import Request

from . import config

LABELS = {"simulated": "Simulated data", "sap": "SAP connector", "bigquery": "SAP data (BigQuery)"}
MODE_LABELS = {"simulated": "simulated", "sap": "sap-sandbox", "bigquery": "bigquery"}

_current: ContextVar[str | None] = ContextVar("data_source", default=None)


def current() -> str:
    return _current.get() or config.DEFAULT_DATA_SOURCE


def is_simulated() -> bool:
    return current() == "simulated"


def mode_label(source: str | None = None) -> str:
    """`simulated` or `sap-sandbox`: the value of `mode` / `source` fields in API responses."""
    return MODE_LABELS[source or current()]


def enabled_sources() -> list[dict]:
    """Every configured source with whether it can be chosen now, and why not."""
    out = []
    for source in config.DATA_SOURCES:
        enabled, reason = True, None
        if source == "sap" and config.USE_MOCK:
            enabled, reason = False, "Locked to simulated data (USE_MOCK=true)"
        elif source == "sap" and not config.sap_configured():
            enabled, reason = False, "SAP connector is not configured"
        elif source == "bigquery" and config.USE_MOCK:
            enabled, reason = False, "Locked to simulated data (USE_MOCK=true)"
        elif source == "bigquery" and not config.bigquery_configured():
            enabled, reason = False, "BigQuery is not configured"
        entry = {"id": source, "label": LABELS[source], "enabled": enabled}
        if reason:
            entry["reason"] = reason
        out.append(entry)
    return out


def usable(source: str | None) -> bool:
    return any(s["id"] == source and s["enabled"] for s in enabled_sources())


def resolve(requested: str | None) -> str:
    """A requested source when it can be used, otherwise the default (absent or unknown input falls back)."""
    requested = (requested or "").strip().lower()
    return requested if usable(requested) else config.DEFAULT_DATA_SOURCE


def bind(source: str | None):
    """Set the source for the current context. Returns a token for `reset`."""
    return _current.set(source)


def reset(token) -> None:
    _current.reset(token)


async def bind_data_source(request: Request) -> None:
    """Router dependency. local mode: the session's stored source. demo mode: the X-Data-Source header.
    It is `async` so the ContextVar is set in the request's own context, which the endpoint then inherits."""
    from .auth.container import current_container
    from .auth.deps import COOKIE_NAME

    c = current_container()
    requested = None
    if c.settings.auth_mode == "local":
        token = request.cookies.get(COOKIE_NAME)
        session = c.sessions.peek(token)
        requested = session.data_source if session else None
    else:
        requested = request.headers.get("x-data-source")
    _current.set(resolve(requested))
