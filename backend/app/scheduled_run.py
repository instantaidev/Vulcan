"""POST /api/internal/scheduled-run (REL-006, 9 Dec 2026): Cloud Scheduler runs the scheduled work here.

Cloud Run gives a service CPU only while it handles a request and scales to zero, so a background thread cannot be
trusted to freeze the month on the 28th, take the daily efficiency snapshot or the ready stock at the start of the
month. Cloud Scheduler calls this endpoint at 00:15 and 22:30 IST (with retries) instead, and the request keeps the
instance busy until the work is done. The work is idempotent (planning/scheduler.run_once), so a retry is safe.

Only Cloud Scheduler may call it: the request must carry a Google-signed ID token minted for SCHEDULER_AUDIENCE by
the SCHEDULER_INVOKER service account. Without both settings the endpoint does not exist (404). It is open to the IP
allowlist (Cloud Scheduler calls from Google's addresses); the token is the gate.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request

from . import config

router = APIRouter(prefix="/api/internal", tags=["internal"])
PATH = "/api/internal/scheduled-run"
log = logging.getLogger("scheduled_run")


def verify_token(token: str, audience: str) -> dict:
    """The token's claims if Google signed it for `audience` and it has not expired; raises ValueError otherwise."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token
    return id_token.verify_oauth2_token(token, google_requests.Request(), audience=audience)


def _authorize(request: Request) -> str:
    if not (config.SCHEDULER_INVOKER and config.SCHEDULER_AUDIENCE):
        raise HTTPException(404, "Not Found")
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "A Google-signed ID token is required.")
    try:
        claims = verify_token(header[7:].strip(), config.SCHEDULER_AUDIENCE)
    except Exception:  # noqa: BLE001  (bad signature, wrong audience, expired, malformed)
        log.warning("scheduled-run refused: invalid token")
        raise HTTPException(401, "Invalid token.") from None
    email = str(claims.get("email", "")).lower()
    if email != config.SCHEDULER_INVOKER or not claims.get("email_verified"):
        log.warning("scheduled-run refused: token for %s", email or "unknown")
        raise HTTPException(403, "This caller may not run the scheduled work.")
    return email


@router.post("/scheduled-run")
def scheduled_run(request: Request):
    who = _authorize(request)
    from .auth.container import current_container
    from .planning.scheduler import run_once
    sources = config.scheduled_sources()
    results = run_once(current_container(), sources) if sources else ["nothing to do: no warehouse data source"]
    log.info("scheduled-run by %s: %s", who, "; ".join(map(str, results)))
    return {"ok": True, "sources": sources, "results": [str(r) for r in results]}
