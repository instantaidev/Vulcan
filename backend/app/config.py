"""Environment configuration (loaded once from backend/.env)."""

import os
from pathlib import Path

from dotenv import load_dotenv

# SEC-001 (9 Dec 2026): secrets live outside the project, so a copy of the folder never carries them. Settings come from
# VULCAN_ENV_FILE, else backend/.env if one exists (a developer's choice; never part of a handover), else
# ~/.config/vulcan-sap-dashboard/backend.env. Cloud Run sets everything itself (env vars and Secret Manager).
SECRETS_DIR = Path(os.getenv("VULCAN_SECRETS_DIR") or Path.home() / ".config" / "vulcan-sap-dashboard")


def env_file() -> Path:
    explicit = os.getenv("VULCAN_ENV_FILE")
    if explicit:
        return Path(explicit)
    inside = Path(__file__).resolve().parent.parent / ".env"
    return inside if inside.exists() else SECRETS_DIR / "backend.env"


load_dotenv(env_file())

def _flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    return default if raw is None or raw.strip() == "" else raw.strip().lower() in ("1", "true", "yes", "on")


SAP_API_KEY = os.getenv("SAP_API_KEY", "")
SAP_BASE_URL = os.getenv(
    "SAP_BASE_URL", "https://sandbox.api.sap.com/s4hanacloud/sap/opu/odata/sap"
)
# USE_MOCK=true locks the app to simulated data: it is no longer the only thing that decides the source.
USE_MOCK = os.getenv("USE_MOCK", "false").lower() == "true"

# Data sources a user may pick at login (design D1). `simulated` = built-in sample data, `sap` = the SAP connector.
KNOWN_DATA_SOURCES = ("simulated", "sap", "bigquery")
DATA_SOURCES = [s.strip().lower() for s in os.getenv("DATA_SOURCES", "simulated,sap").split(",") if s.strip()]
DEFAULT_DATA_SOURCE = (os.getenv("DEFAULT_DATA_SOURCE") or "simulated").strip().lower()
# BigQuery warehouse (design D2). Dataset names carry the environment, so QAS and production share one code path.
BQ_PROJECT = (os.getenv("BQ_PROJECT") or "").strip()
BQ_LOCATION = (os.getenv("BQ_LOCATION") or "").strip()
BQ_RAW_DATASET = (os.getenv("BQ_RAW_DATASET") or "").strip()
BQ_CORE_DATASET = (os.getenv("BQ_CORE_DATASET") or "").strip()
BQ_MART_DATASET = (os.getenv("BQ_MART_DATASET") or "").strip()
# Builds may read more than the app: default 5 GB for builds. App reads are capped separately at 100 MB.
BQ_MAX_BYTES_BILLED = int(os.getenv("BQ_MAX_BYTES_BILLED") or 5 * 1024**3)
# SCA-001 (10 Dec 2026): the most one dashboard read may scan (a guard against runaway cost), and the share of it at which
# a warning is logged ("bigquery_read_near_cap") so the cap is raised long before reads start failing. On 9 Dec the
# largest read (v_order_lines) scanned 6.7 MB.
BQ_APP_MAX_BYTES = int(os.getenv("BQ_APP_MAX_BYTES") or 100 * 1024**2)
BQ_APP_WARN_SHARE = float(os.getenv("BQ_APP_WARN_SHARE") or 0.5)
# App-owned dataset (not rebuilt by the pipeline): holds the department member table.
BQ_APP_DATASET = (os.getenv("BQ_APP_DATASET") or "vulcan_app").strip()
# Department member directory (BigQuery -> app users). Sync defaults to on when BigQuery is configured.
DIRECTORY_EMAILS_ENABLED = _flag("DIRECTORY_EMAILS_ENABLED", default=False)  # automatic emails to directory users
# Efficiency by value and quantity (Dharmesh, 30 Nov 2026). Off: the screens keep the current efficiency; the API still
# returns the new figures beside it so both can be compared. Employee: after Dharmesh signs off the comparison report.
EFFICIENCY_V2_EMPLOYEE = _flag("EFFICIENCY_V2_EMPLOYEE", default=False)
EFFICIENCY_V2_MANAGEMENT = _flag("EFFICIENCY_V2_MANAGEMENT", default=False)
# Which v2 measures the management efficiency table shows: both | qty | value (client, 1 Dec 2026: quantity for now)
EFFICIENCY_MANAGEMENT_SHOW = (os.getenv("EFFICIENCY_MANAGEMENT_SHOW") or "both").strip().lower()

# The efficiency rule on both portals (client, 2 Dec 2026): "invoice-ready" = (invoiced value of the month + ready stock
# added during the month) / frozen target value, by department. "v2" keeps the 30 Nov rule above (switches and SHOW).
EFFICIENCY_RULE = (os.getenv("EFFICIENCY_RULE") or "invoice-ready").strip().lower()

# Management "Refresh from SAP" button: the request goes to the VM's refresh agent over Pub/Sub (deploy/vm/README.md).
REFRESH_BUTTON = _flag("REFRESH_BUTTON", default=False)
# The VM that pulls SAP (the only machine SAP accepts) and the Pub/Sub topic its refresh agent listens to (9 Dec 2026):
# the button publishes a request there and starts the VM if it sleeps. See app/planning/data_refresh.py.
SAP_VM_NAME = (os.getenv("SAP_VM_NAME") or "sap-test").strip()
SAP_VM_ZONE = (os.getenv("SAP_VM_ZONE") or "asia-south1-a").strip()
SAP_REFRESH_TOPIC = (os.getenv("SAP_REFRESH_TOPIC") or "sap-refresh").strip()
SAP_TABLES = int(os.getenv("SAP_TABLES") or "23")  # tables one full pull loads (progress "n of 23")

# "Today" for simulated sessions, so every page shows the designs' W26 (23-29 Sep 2026).
DEMO_AS_OF = (os.getenv("DEMO_AS_OF") or "2026-09-24").strip()

# Phase 1 ships without the voice assistant. Set ASSISTANT_ENABLED=true to switch it on (phase 2).
ASSISTANT_ENABLED = _flag("ASSISTANT_ENABLED", default=False)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_VOICE = os.getenv("GEMINI_VOICE") or "Puck"
GEMINI_LIVE_MODEL = os.getenv("GEMINI_LIVE_MODEL") or "gemini-3.8-live"

FRONTEND_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").split(",") if o.strip()]
IP_ALLOWLIST = os.getenv("IP_ALLOWLIST", "")  # comma-separated IPs/CIDRs allowed to use the app; empty = everyone
# Role-aware rule: employees (non-management) only from these networks; management from anywhere. Empty = off.
EMPLOYEE_IP_ALLOWLIST = os.getenv("EMPLOYEE_IP_ALLOWLIST", "")
IP_TRUSTED_PROXIES = os.getenv("IP_TRUSTED_PROXIES", "")  # our own load balancer address(es), skipped in X-Forwarded-For
FRONTEND_ORIGIN = FRONTEND_ORIGINS[0]  # the address used in links (emails, credential file); FRONTEND_ORIGIN may list several


class ConfigError(RuntimeError):
    """Unsafe or inconsistent configuration. The server refuses to start."""


def sap_configured() -> bool:
    return bool(SAP_API_KEY) and SAP_API_KEY != "paste-your-key-here"


def bigquery_configured() -> bool:
    return bool(BQ_PROJECT and BQ_LOCATION and BQ_MART_DATASET and BQ_CORE_DATASET)


def directory_sync_enabled() -> bool:
    """DIRECTORY_SYNC=on|off; unset means on when BigQuery is configured (and the app is not locked to mock data)."""
    return _flag("DIRECTORY_SYNC", default=bigquery_configured() and not USE_MOCK)


def scheduled_sources() -> list[str]:
    """Sources the scheduled work (freeze on the 28th, efficiency snapshot, month-opening stock) runs for: the real
    warehouse data (bigquery) when it may be used (USE_MOCK removes it from the allowed sources). Simulated data ships
    with its own baselines; the SAP sandbox is a demo."""
    return [s for s in allowed_data_sources() if s == "bigquery"]


def freeze_sources() -> list[str]:
    """Sources the in-process thread works on. FREEZE_SCHEDULER=on|off; unset means on when BigQuery is configured and
    not locked to mock data. On Cloud Run it is off: Cloud Scheduler calls /api/internal/scheduled-run instead (REL-006)."""
    if not _flag("FREEZE_SCHEDULER", default=bigquery_configured() and not USE_MOCK):
        return []
    return scheduled_sources()


# REL-006 (9 Dec 2026): Cloud Scheduler runs the scheduled work through POST /api/internal/scheduled-run with a
# Google-signed ID token. Both must be set, or the endpoint answers 404.
SCHEDULER_INVOKER = (os.getenv("SCHEDULER_INVOKER") or "").strip().lower()  # the scheduler's service account email
SCHEDULER_AUDIENCE = (os.getenv("SCHEDULER_AUDIENCE") or "").strip().rstrip("/")  # the URL the token is minted for


def allowed_data_sources() -> list[str]:
    """Sources a login may select: DATA_SOURCES, minus `sap` and `bigquery` when USE_MOCK locks the app to simulated data."""
    return [s for s in DATA_SOURCES if not (USE_MOCK and s in ("sap", "bigquery"))]


def validate_data_sources() -> None:
    """Startup check (design D1)."""
    unknown = [s for s in DATA_SOURCES if s not in KNOWN_DATA_SOURCES]
    if unknown or not DATA_SOURCES:
        raise ConfigError(f"DATA_SOURCES must list {' and/or '.join(KNOWN_DATA_SOURCES)}, got "
                          f"'{','.join(DATA_SOURCES)}'.")
    if DEFAULT_DATA_SOURCE not in allowed_data_sources():
        raise ConfigError(f"DEFAULT_DATA_SOURCE={DEFAULT_DATA_SOURCE} is not allowed by DATA_SOURCES="
                          f"{','.join(DATA_SOURCES)}" + (" with USE_MOCK=true" if USE_MOCK else "") + ".")
    if DEFAULT_DATA_SOURCE == "bigquery" and not bigquery_configured():
        raise ConfigError("DEFAULT_DATA_SOURCE=bigquery needs BQ_PROJECT, BQ_LOCATION, BQ_CORE_DATASET and "
                          "BQ_MART_DATASET to be set.")
    try:
        from datetime import date
        date.fromisoformat(DEMO_AS_OF)
    except ValueError:
        raise ConfigError(f"DEMO_AS_OF must be a date like 2026-09-24, got '{DEMO_AS_OF}'.") from None


def data_mode() -> str:
    """Legacy: the label of the default source. Request code should use app.data_source.mode_label()."""
    return "simulated" if DEFAULT_DATA_SOURCE == "simulated" else "sap-sandbox"
