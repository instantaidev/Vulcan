"""
SAP Persona Dashboard - backend
-------------------------------
FastAPI service that calls the SAP Business Accelerator Hub sandbox (OData V2),
cleans the rows and serves persona-scoped, dashboard-ready JSON to the React frontend.

Run:  uvicorn main:app --reload --port 8000
"""

import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.auth import admin_router, router as auth_router
from app.auth.container import current_container
from app.ip_allowlist import IpAllowlistMiddleware, parse_networks
from app.planning import router as planning_router
from app.directory import admin_router as members_router
from app.planning.config import get as planning_config
from app.routers import account as account_routes, dashboard, live, personas, query


def _warm_bigquery() -> None:
    """When BigQuery is the default source, load it in the background so the first request is fast. A failure is
    logged and never stops the server: the first request then retries."""
    if config.DEFAULT_DATA_SOURCE != "bigquery":
        return

    def run() -> None:
        try:
            from app.planning import bigquery_source
            bigquery_source.load()
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("bigquery").warning("BigQuery warm-up failed: %s", getattr(exc, "detail", exc))

    threading.Thread(target=run, name="bigquery-warmup", daemon=True).start()


def _directory_repo():
    """The BigQuery member table, for the sync and for the management page. None when BigQuery is not configured or the
    app is locked to mock data."""
    if config.USE_MOCK or not config.bigquery_configured():
        return None
    try:
        import os
        from app.directory.repository import BigQueryDirectory, make_client
        from app.directory.settings import DirectorySettings
        settings = DirectorySettings.from_env(os.environ)
        return BigQueryDirectory(make_client(settings), settings)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("directory").warning("Member table not available: %s", exc)
        return None


def _start_directory_sync(c):
    """Create and update department-member users from the BigQuery table, at startup and every 5 minutes.
    Off with DIRECTORY_SYNC=off. A failure is logged and never stops the server."""
    if not config.directory_sync_enabled() or c.directory_repo is None:
        return None
    try:
        from app.directory.sync import DirectorySyncer
        syncer = DirectorySyncer(c.directory_repo, c, planning_config().division_ids())
        syncer.start()
        return syncer
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("directory").warning("Directory sync not started: %s", exc)
        return None


def _start_freeze_scheduler(c):
    """Freeze next month on the 28th for the real data (see app/planning/scheduler.py). Off with FREEZE_SCHEDULER=off."""
    sources = config.freeze_sources()
    if not sources:
        return None
    from app.planning.scheduler import FreezeScheduler
    scheduler = FreezeScheduler(c, sources)
    scheduler.start()
    return scheduler


@asynccontextmanager
async def lifespan(_app: FastAPI):
    planning_config()  # fail fast: config/planning.yaml
    config.validate_data_sources()  # fail fast: DATA_SOURCES / DEFAULT_DATA_SOURCE / DEMO_AS_OF
    container = current_container()  # fail fast: unsafe settings or invalid personas stop the server here
    _warm_bigquery()
    if container.refresher:
        container.refresher.start()  # BigQuery mode: reload memory when a table changes (roles, departments, personas)
    container.directory_repo = _directory_repo()
    syncer = container.directory_syncer = _start_directory_sync(container)
    freezer = _start_freeze_scheduler(container)
    yield
    if container.refresher:
        container.refresher.stop()
    if hasattr(container.store, "close"):
        container.store.close()  # flushes pending audit events in BigQuery mode
    if syncer:
        syncer.stop()
    if freezer:
        freezer.stop()


app = FastAPI(title="SAP Persona Dashboard API", lifespan=lifespan)

auth_router.install(app)  # /api/auth/*, CSRF check (AUTH_MODE=local), error shapes
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.FRONTEND_ORIGINS,  # the Vite dev server, or the deployed address(es)
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["*"],  # includes X-Persona, X-Requested-With
    allow_credentials=True,  # the session cookie
)

# Added last, so it runs first: blocked callers never reach CORS, auth or the routers.
app.add_middleware(
    IpAllowlistMiddleware,
    allow=parse_networks(config.IP_ALLOWLIST),
    trusted=parse_networks(config.IP_TRUSTED_PROXIES),
    trust_proxy=os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() in ("1", "true", "yes", "on"),
)

from app import scheduled_run  # noqa: E402  (REL-006: Cloud Scheduler's entry point)

app.include_router(scheduled_run.router)
app.include_router(admin_router.router)
app.include_router(planning_router.router)
app.include_router(members_router.router)
app.include_router(personas.router)
app.include_router(account_routes.router)
app.include_router(dashboard.router)
app.include_router(query.router)
app.include_router(live.router)


def mount_frontend(application: FastAPI, static_dir: str | None) -> bool:
    """Serve the built React app from the same origin as /api (the Cloud Run image).

    Only when `static_dir` holds an index.html, so local development with Vite is unchanged. Registered after every
    API router: /api/* keeps its own JSON 404, and any other GET path returns index.html for React Router."""
    if not static_dir:
        return False
    root = Path(static_dir).resolve()
    index = root / "index.html"
    if not index.is_file():
        return False

    assets = root / "assets"
    if assets.is_dir():
        class ImmutableAssets(StaticFiles):
            def file_response(self, *args, **kwargs):
                response = super().file_response(*args, **kwargs)
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"  # hashed file names
                return response

        application.mount("/assets", ImmutableAssets(directory=assets), name="assets")

    @application.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and root in candidate.parents:  # favicon and other root files
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return True


mount_frontend(app, os.environ.get("STATIC_DIR"))
