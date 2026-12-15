"""The few BigQuery operations the build needs, behind one small class so tests can inject a fake.

`BigQueryWarehouse` wraps a `google.cloud.bigquery.Client` (authenticated with Application Default Credentials).
Every query is capped by `maximum_bytes_billed` and pinned to the configured location.
"""

from __future__ import annotations

from .settings import PipelineSettings


def make_client(settings: PipelineSettings):
    from google.cloud import bigquery
    return bigquery.Client(project=settings.project, location=settings.location)


class BigQueryWarehouse:
    def __init__(self, client, settings: PipelineSettings, max_bytes: int | None = None):
        self.client, self.settings = client, settings
        self.max_bytes = max_bytes or settings.max_bytes

    def _job(self, sql: str):
        from google.cloud import bigquery
        cfg = bigquery.QueryJobConfig(maximum_bytes_billed=self.max_bytes)
        return self.client.query(sql, job_config=cfg, location=self.settings.location)

    def ensure_dataset(self, dataset: str) -> None:
        """Create the dataset only when it is missing: a dataset-level editor (the Cloud Run job's account) may read it
        but not create datasets in the project, and create_dataset asks for that right even when it exists."""
        from google.api_core.exceptions import NotFound
        from google.cloud import bigquery
        try:
            self.client.get_dataset(f"{self.settings.project}.{dataset}")
            return
        except NotFound:
            pass
        ds = bigquery.Dataset(f"{self.settings.project}.{dataset}")
        ds.location = self.settings.location
        self.client.create_dataset(ds, exists_ok=True)

    def dry_run(self, sql: str) -> int:
        """BigQuery validates the statement and estimates the bytes it would read. Free; runs nothing."""
        from google.cloud import bigquery
        cfg = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)
        return int(self.client.query(sql, job_config=cfg, location=self.settings.location).total_bytes_processed or 0)

    def execute(self, sql: str) -> None:
        self._job(sql).result()

    def query(self, sql: str) -> list[dict]:
        return [dict(r.items()) for r in self._job(sql).result()]

    def row_count(self, table: str) -> int | None:
        """Rows in `dataset.table` from metadata (free), or None when the table does not exist."""
        from google.api_core.exceptions import NotFound
        try:
            return int(self.client.get_table(f"{self.settings.project}.{table}").num_rows or 0)
        except NotFound:
            return None

    def copy(self, source: str, destination: str) -> None:
        from google.cloud import bigquery
        p = self.settings.project
        cfg = bigquery.CopyJobConfig(write_disposition="WRITE_TRUNCATE")
        self.client.copy_table(f"{p}.{source}", f"{p}.{destination}", job_config=cfg,
                               location=self.settings.location).result()
