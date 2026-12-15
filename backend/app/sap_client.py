"""Generic OData V2 client for the SAP Business Accelerator Hub sandbox."""

import re
import threading
import time
from datetime import datetime, timezone

import requests
from fastapi import HTTPException

from . import config

CACHE_TTL_SECONDS = 60
_cache: dict[tuple, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


class SapRejected(HTTPException):
    """SAP answered 4xx: the request itself was refused (bad key value, bad filter literal)."""


def _sap_message(resp: requests.Response) -> str:
    try:  # OData V2 error envelope: {"error": {"message": {"value": "..."}}}
        return resp.json()["error"]["message"]["value"]
    except (ValueError, KeyError, TypeError):
        return resp.text[:300]


def parse_sap_date(value: str | None) -> str | None:
    """OData V2 returns dates as '/Date(1492041600000)/'. Convert to YYYY-MM-DD."""
    if not value:
        return None
    match = re.search(r"/Date\((-?\d+)", value)
    if not match:
        return value
    ms = int(match.group(1))
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def odata_get(
    service: str,
    entity: str,
    *,
    top: int,
    select: list[str],
    orderby: str | None = None,
    odata_filter: str | None = None,
    expand: str | None = None,
) -> list[dict]:
    """GET {base}/{service}/{entity} and return OData V2 `d.results`."""
    if not config.SAP_API_KEY or config.SAP_API_KEY == "paste-your-key-here":
        raise HTTPException(500, "SAP_API_KEY is missing. Add it to backend/.env")

    params = {"$top": top, "$select": ",".join(select), "$format": "json"}
    if orderby:
        params["$orderby"] = orderby
    if odata_filter:
        params["$filter"] = odata_filter
    if expand:
        params["$expand"] = expand

    key = ("sap", service, entity, tuple(sorted(params.items())))  # keyed by source: simulated rows are never cached here
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[1]

    url = f"{config.SAP_BASE_URL}/{service}/{entity}"
    headers = {"APIKey": config.SAP_API_KEY, "Accept": "application/json"}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=30)
    except requests.RequestException as exc:
        raise HTTPException(502, f"Could not reach the SAP sandbox ({type(exc).__name__}). Check your network, "
                                 "or sign in with the Simulated data option (or set USE_MOCK=true in backend/.env).") from exc

    if resp.status_code == 401:
        # 502, not 401: a 401 from us means "invalid persona login" and makes the browser sign the user out.
        raise HTTPException(502, "SAP rejected the API key (401). Check SAP_API_KEY in backend/.env.")
    if 400 <= resp.status_code < 500:
        raise SapRejected(resp.status_code, f"SAP rejected the request: {_sap_message(resp)}")
    if not resp.ok:
        raise HTTPException(502, f"SAP error ({resp.status_code}): {_sap_message(resp)}")

    results = resp.json()["d"]["results"]  # OData V2 envelope
    with _cache_lock:
        _cache[key] = (now, results)
    return results
