import os
import sys
from pathlib import Path

os.environ["USE_MOCK"] = "true"  # must be set before the app imports its config
os.environ.setdefault("GEMINI_API_KEY", "")
os.environ["AUTH_DB_PATH"] = ":memory:"  # the app's auth store must never touch backend/data during tests
os.environ["AUTH_MODE"] = "demo"
os.environ["APP_ENV"] = "local"  # since DEP-001 a missing APP_ENV means production
os.environ.pop("K_SERVICE", None)
os.environ["OTP_CHANNEL"] = "console"  # tests never send real email, whatever backend/.env says
os.environ["EMAIL_SENDER"] = "console"
# The developer's backend/.env may point the app at BigQuery; the suite must never depend on it or reach it.
os.environ["DATA_SOURCES"] = "simulated,sap"
os.environ["DEFAULT_DATA_SOURCE"] = "simulated"
for _name in ("BQ_PROJECT", "BQ_LOCATION", "BQ_RAW_DATASET", "BQ_CORE_DATASET", "BQ_MART_DATASET", "BQ_MAX_BYTES_BILLED"):
    os.environ[_name] = ""
os.environ["APP_STORE"] = "sqlite"  # in-memory store; BigQuery-store tests use the fake (tests/fakes) explicitly
os.environ["ASSISTANT_ENABLED"] = "true"  # most tests cover the assistant; the off switch has its own tests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    return TestClient(app)


def as_persona(persona_id: str) -> dict:
    return {"X-Persona": persona_id}
