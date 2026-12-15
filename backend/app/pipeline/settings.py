"""Pipeline settings from the environment. Every dataset name carries the environment (QAS or PRD), so no SQL changes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

REQUIRED = ("BQ_PROJECT", "BQ_LOCATION", "BQ_RAW_DATASET", "BQ_CORE_DATASET", "BQ_MART_DATASET")
DEFAULT_MAX_BYTES = 5 * 1024**3
_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")


class SettingsError(RuntimeError):
    """A required setting is missing or malformed. Nothing has been created."""


@dataclass(frozen=True)
class PipelineSettings:
    project: str
    location: str
    raw: str
    core: str
    mart: str
    max_bytes: int = DEFAULT_MAX_BYTES

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "PipelineSettings":
        values = {k: (env.get(k) or "").strip() for k in REQUIRED}
        missing = [k for k, v in values.items() if not v]
        if missing:
            raise SettingsError(f"Missing setting{'s' if len(missing) > 1 else ''}: {', '.join(missing)}. "
                                "Set them in backend/.env (see .env.example).")
        for k, v in values.items():
            if not _NAME.match(v):
                raise SettingsError(f"{k} has characters that are not allowed in a BigQuery name.")
        raw_cap = (env.get("BQ_MAX_BYTES_BILLED") or "").strip()
        try:
            cap = int(raw_cap) if raw_cap else DEFAULT_MAX_BYTES
        except ValueError:
            raise SettingsError("BQ_MAX_BYTES_BILLED must be a whole number of bytes.") from None
        if cap <= 0:
            raise SettingsError("BQ_MAX_BYTES_BILLED must be above zero.")
        return cls(values["BQ_PROJECT"], values["BQ_LOCATION"], values["BQ_RAW_DATASET"],
                   values["BQ_CORE_DATASET"], values["BQ_MART_DATASET"], cap)

    @property
    def tokens(self) -> dict[str, str]:
        """Dataset tokens as `project.dataset`, ready for use inside backticks."""
        return {"{raw}": f"{self.project}.{self.raw}", "{core}": f"{self.project}.{self.core}",
                "{mart}": f"{self.project}.{self.mart}"}

    def render(self, sql: str) -> str:
        for token, value in self.tokens.items():
            sql = sql.replace(token, value)
        return sql
