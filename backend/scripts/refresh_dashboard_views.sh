#!/usr/bin/env bash
# Create or update the dashboard's BigQuery tables and views from the latest SAP data in the raw dataset.
#
#   backend/scripts/refresh_dashboard_views.sh            check (free), build, then show lines per department
#   backend/scripts/refresh_dashboard_views.sh --dry-run  check only: validates the SQL and shows the cost, changes nothing
#   backend/scripts/refresh_dashboard_views.sh --allow-shrink  build even if the order lines shrink by half or more (once)
#
# Departments come from backend/config/planning.yaml (divisions + department_map). Datasets come from backend/.env (BQ_*).
# A build reads about 1.7 GB. It publishes only when its quality checks pass; otherwise the dashboard keeps its current data.
# The running app picks up a new build by itself within 5 minutes. After changing planning.yaml, also restart the backend.
# Needs Google credentials: gcloud auth application-default login
set -euo pipefail

cd "$(dirname "$0")/.."
PY="${PYTHON:-../.venv/bin/python}"
[ -x "$PY" ] || PY="python3"

case "${1:-}" in
  ""|--dry-run|--allow-shrink) ;;
  *) echo "usage: $0 [--dry-run | --allow-shrink]" >&2; exit 2 ;;
esac

echo "== 1/3 Checking the SQL against BigQuery (dry run, free)"
"$PY" -m app.pipeline.cli build --dry-run
[ "${1:-}" = "--dry-run" ] && exit 0

echo "== 2/3 Building tables and views"
# --allow-shrink: publish even when the order lines drop below half of the published ones (needed once after the
# switch to the client's R1 rules, which keep only lines SAP has not completed).
"$PY" -m app.pipeline.cli build ${1:+"$1"}

echo "== 3/3 What the dashboard view now holds"
"$PY" -m app.pipeline.cli summary
