#!/usr/bin/env bash
# Install or update the SAP refresh setup on the VM sap-test, from the laptop (9 Dec 2026). Safe to run again.
#
#   deploy/vm/install.sh              copy + install over SSH (host "sap-vm-iap" in ~/.ssh/config)
#   SSH_HOST=sap-vm deploy/vm/install.sh
#
# What it puts on the VM (in ~/touhid_workspace/vulcan_sap_application, the folder you run the loader from):
#   vulcan_sap_raw_to_bigquery.py   the loader (the previous copy is kept as .bak-<time>)
#   vulcan_refresh_agent.py         Pub/Sub listener: runs the loader with --build-views per request
#   dashboard_build/backend/        the dashboard's view build (pipeline code + planning.yaml + a .env of dataset
#                                   names; no secrets)
# and, with sudo: the systemd units vulcan-refresh-agent.service and vulcan-idle-shutdown.timer, and a crontab line
# that sends the nightly request at 10:00 PM IST (the VM wakes at 9:50 PM through the instance schedule).
# The SAP password stays where it is (.sap_env); this script never reads it.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HOST="${SSH_HOST:-sap-vm-iap}"
PROJECT="${PROJECT:-glossy-grin-512906-a8}"
APP='~/touhid_workspace/vulcan_sap_application'
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

B="$STAGE/dashboard_build/backend"
mkdir -p "$B/app/pipeline/sql" "$B/app/planning" "$B/config"
cp "$ROOT/backend/app/__init__.py" "$ROOT/backend/app/config.py" "$B/app/"
cp "$ROOT"/backend/app/pipeline/*.py "$B/app/pipeline/"
cp "$ROOT"/backend/app/pipeline/sql/*.sql "$B/app/pipeline/sql/"
cp "$ROOT/backend/app/planning/__init__.py" "$ROOT/backend/app/planning/config.py" "$B/app/planning/"
cp "$ROOT/backend/config/planning.yaml" "$B/config/"
cat > "$B/.env" <<EOF
# dataset names for the view build (no secrets)
BQ_PROJECT=$PROJECT
BQ_LOCATION=asia-south1
BQ_RAW_DATASET=vulcan_sap_prd_raw
BQ_CORE_DATASET=vulcan_sap_prd_core
BQ_MART_DATASET=vulcan_sap_prd_mart
BQ_MAX_BYTES_BILLED=5368709120
EOF
cp "$ROOT/vulcan_sap_raw_to_bigquery.py" "$ROOT/deploy/vm/vulcan_refresh_agent.py" "$ROOT/deploy/vm/vulcan_idle_shutdown.sh" \
   "$ROOT"/deploy/vm/vulcan-*.service "$ROOT"/deploy/vm/vulcan-*.timer "$STAGE/"
if find "$STAGE" \( -name "*.sap_env" -o -name "*credential*" -o -name "*.json" -o -name "*.db" \) | grep -q .; then
  echo "ERROR: a secret-looking file is staged; nothing was copied." >&2; exit 1
fi

echo "== Copying to $HOST"
ssh "$HOST" "mkdir -p /tmp/vulcan-install && rm -rf /tmp/vulcan-install/*"
scp -q -r "$STAGE"/. "$HOST:/tmp/vulcan-install/"

echo "== Installing on the VM"
ssh "$HOST" "PROJECT=$PROJECT bash -s" <<'REMOTE'
set -euo pipefail
APP=~/touhid_workspace/vulcan_sap_application
I=/tmp/vulcan-install
cd "$APP"
[ -f .sap_env ] || { echo "ERROR: $APP/.sap_env is missing (the SAP password file)"; exit 1; }
[ -x .venv/bin/python ] || { echo "ERROR: $APP/.venv is missing"; exit 1; }
if ! cmp -s vulcan_sap_raw_to_bigquery.py "$I/vulcan_sap_raw_to_bigquery.py"; then
  cp vulcan_sap_raw_to_bigquery.py "vulcan_sap_raw_to_bigquery.py.bak-$(date +%Y%m%d-%H%M%S)"
  cp "$I/vulcan_sap_raw_to_bigquery.py" .
fi
cp "$I/vulcan_refresh_agent.py" .
rm -rf dashboard_build && cp -r "$I/dashboard_build" .
.venv/bin/pip install -q --disable-pip-version-check google-cloud-pubsub "PyYAML>=6.0" python-dotenv==1.0.1 google-cloud-bigquery
sudo install -m 0755 "$I/vulcan_idle_shutdown.sh" /usr/local/bin/vulcan_idle_shutdown.sh
sudo install -m 0644 "$I"/vulcan-refresh-agent.service "$I"/vulcan-idle-shutdown.service "$I"/vulcan-idle-shutdown.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now vulcan-refresh-agent.service vulcan-idle-shutdown.timer
sudo systemctl restart vulcan-refresh-agent.service
# nightly request at 22:00 IST = 16:30 UTC (the VM clock is UTC); replaces any older line of ours
LINE="30 16 * * * gcloud pubsub topics publish sap-refresh --project $PROJECT --message '{\"requestedBy\":\"Nightly schedule (10 PM)\"}' >> \$HOME/refresh-logs/nightly-publish.log 2>&1"
mkdir -p ~/refresh-logs
{ { crontab -l 2>/dev/null || true; } | { grep -v "pubsub topics publish sap-refresh" || true; }; echo "$LINE"; } | crontab -
rm -rf "$I"
echo "-- agent: $(systemctl is-active vulcan-refresh-agent) | idle timer: $(systemctl is-active vulcan-idle-shutdown.timer)"
echo "-- crontab:"; crontab -l | grep sap-refresh
REMOTE
echo "== Done"
