"""The member table in BigQuery behind a small protocol, so the sync and the CLI are tested with a fake.

Every query sets `maximum_bytes_billed` and a location, and passes values as query parameters.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from .models import MemberRow
from .settings import DirectorySettings


class DirectoryRepository(Protocol):
    def ensure_table(self) -> None: ...
    def modified_at(self) -> datetime | None: ...
    def rows(self) -> list[MemberRow]: ...
    def upsert(self, rows: list[MemberRow]) -> None: ...
    def delete(self, email: str) -> None: ...


def make_client(settings: DirectorySettings):
    from google.cloud import bigquery
    return bigquery.Client(project=settings.project, location=settings.location)


class BigQueryDirectory:
    def __init__(self, client, settings: DirectorySettings):
        self.client, self.settings = client, settings

    def _config(self, **kw):
        from google.cloud import bigquery
        return bigquery.QueryJobConfig(maximum_bytes_billed=self.settings.max_bytes, **kw)

    def ensure_table(self) -> None:
        from google.cloud import bigquery
        s = self.settings
        ds = bigquery.Dataset(f"{s.project}.{s.dataset}")
        ds.location = s.location
        self.client.create_dataset(ds, exists_ok=True)
        schema = [bigquery.SchemaField("email", "STRING", mode="REQUIRED"),
                  bigquery.SchemaField("display_name", "STRING", mode="REQUIRED"),
                  bigquery.SchemaField("department", "STRING", mode="REQUIRED"),
                  bigquery.SchemaField("role", "STRING", mode="REQUIRED"),
                  bigquery.SchemaField("active", "BOOL", mode="REQUIRED"),
                  bigquery.SchemaField("updated_at", "TIMESTAMP", mode="REQUIRED"),
                  bigquery.SchemaField("updated_by", "STRING")]
        self.client.create_table(bigquery.Table(s.table_id, schema=schema), exists_ok=True)

    def modified_at(self) -> datetime | None:
        """The table's last modification, from metadata (free). None when the table does not exist yet."""
        from google.api_core.exceptions import NotFound
        try:
            return self.client.get_table(self.settings.table_id).modified
        except NotFound:
            return None

    def rows(self) -> list[MemberRow]:
        sql = (f"SELECT email, display_name, department, role, active, updated_at, updated_by "
               f"FROM `{self.settings.table_id}` ORDER BY email, department")
        job = self.client.query(sql, job_config=self._config(), location=self.settings.location)
        return [MemberRow(r["email"], r["display_name"], r["department"], r["role"], bool(r["active"]),
                          r["updated_at"], r["updated_by"]) for r in job.result()]

    def upsert(self, rows: list[MemberRow]) -> None:
        """Insert or update on (email, department). Only the given rows are touched. No secret is ever written here."""
        if not rows:
            return
        from google.cloud import bigquery
        S = bigquery.ScalarQueryParameter
        structs = [bigquery.StructQueryParameter(
            None, S("email", "STRING", r.email), S("display_name", "STRING", r.display_name),
            S("department", "STRING", r.department), S("role", "STRING", r.role), S("active", "BOOL", r.active),
            S("updated_at", "TIMESTAMP", r.updated_at), S("updated_by", "STRING", r.updated_by)) for r in rows]
        sql = (f"MERGE `{self.settings.table_id}` T USING (SELECT * FROM UNNEST(@rows)) S "
               "ON T.email = S.email AND T.department = S.department "
               "WHEN MATCHED THEN UPDATE SET display_name = S.display_name, role = S.role, active = S.active, "
               "updated_at = S.updated_at, updated_by = S.updated_by "
               "WHEN NOT MATCHED THEN INSERT (email, display_name, department, role, active, updated_at, updated_by) "
               "VALUES (S.email, S.display_name, S.department, S.role, S.active, S.updated_at, S.updated_by)")
        cfg = self._config(query_parameters=[bigquery.ArrayQueryParameter("rows", "STRUCT", structs)])
        self.client.query(sql, job_config=cfg, location=self.settings.location).result()

    def delete(self, email: str) -> None:
        """Remove every row of one user (management's Remove user, client 7 Dec 2026). The email is a query parameter."""
        from google.cloud import bigquery
        cfg = self._config(query_parameters=[bigquery.ScalarQueryParameter("email", "STRING", email)])
        self.client.query(f"DELETE FROM `{self.settings.table_id}` WHERE email = @email", job_config=cfg,
                          location=self.settings.location).result()
