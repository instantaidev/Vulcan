"""Directory settings from the environment. The member table lives in its own app-owned dataset."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

DEFAULT_APP_DATASET = "vulcan_app"
TABLE = "department_member"
MAX_BYTES = 100 * 1024**2  # the table is a few KB; a query may never bill more than this
_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")


class DirectorySettingsError(RuntimeError):
    """A required setting is missing or malformed."""


@dataclass(frozen=True)
class DirectorySettings:
    project: str
    location: str
    dataset: str = DEFAULT_APP_DATASET
    max_bytes: int = MAX_BYTES

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "DirectorySettings":
        project, location = (env.get("BQ_PROJECT") or "").strip(), (env.get("BQ_LOCATION") or "").strip()
        dataset = (env.get("BQ_APP_DATASET") or "").strip() or DEFAULT_APP_DATASET
        missing = [k for k, v in (("BQ_PROJECT", project), ("BQ_LOCATION", location)) if not v]
        if missing:
            raise DirectorySettingsError(f"Missing setting{'s' if len(missing) > 1 else ''}: {', '.join(missing)}. "
                                         "Set them in backend/.env (see .env.example).")
        for k, v in (("BQ_PROJECT", project), ("BQ_LOCATION", location), ("BQ_APP_DATASET", dataset)):
            if not _NAME.match(v):
                raise DirectorySettingsError(f"{k} has characters that are not allowed in a BigQuery name.")
        return cls(project, location, dataset)

    @property
    def table_id(self) -> str:
        return f"{self.project}.{self.dataset}.{TABLE}"
