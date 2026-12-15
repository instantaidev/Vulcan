#!/usr/bin/env bash
# Bring the client project's app data up to date from the old project (the old app is still the one in use).
#
#   deploy/migrate/sync_from_old.sh --dry-run     show which tables differ; nothing is written
#   deploy/migrate/sync_from_old.sh               sync (each replaced table is first backed up as <table>__before_sync)
#   deploy/migrate/sync_from_old.sh --tables plan_line_state,plan_line_audit
#
# Needs two logins:
#   gcloud auth application-default login   with the OLD project's account (reads glossy-grin-512906-a8)
#   gcloud auth login viecldashboard@viecl.com   the active gcloud account (writes viecl-sap-dashboard)
# Roles (personas) and the SAP pull log are not copied; see the notes in copy_app_data.py.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY=python3
gcloud auth application-default print-access-token >/dev/null 2>&1 \
  || { echo "Old project login missing: run  gcloud auth application-default login  (old project's account)" >&2; exit 1; }
TARGET_TOKEN="$(gcloud auth print-access-token --account viecldashboard@viecl.com 2>/dev/null)" \
  || { echo "Client login missing: run  gcloud auth login viecldashboard@viecl.com" >&2; exit 1; }
export TARGET_TOKEN
exec "$PY" "$ROOT/deploy/migrate/copy_app_data.py" "$@"
