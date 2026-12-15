#!/usr/bin/env bash
# Install or update the SAP loader on the client VM as a system service (DEP-008, 9 Dec 2026). Safe to run again.
#
#   deploy/vm-system/install.sh                     installs on VM sap-loader in viecl-sap-dashboard (over IAP)
#   PROJECT=... VM=... ZONE=... deploy/vm-system/install.sh
#
# Result on the VM (no personal account involved):
#   /opt/vulcan/                 code (root-owned, read-only for the job): loader, dashboard view build, .venv
#   /opt/vulcan/bin/sap-pull     runs the loader; reads the SAP password from Secret Manager at run time
#   /etc/vulcan/vulcan.env       settings, no secrets
#   /var/lib/vulcan/             the job's work folder (temporary SAP extracts)
#   user `vulcan`                system user, no login; the service runs as it
#   vulcan-sap-pull.service      a pull run by hand: sudo systemctl start|stop|status vulcan-sap-pull
#   vulcan-refresh-agent.service Pub/Sub listener: the dashboard's Refresh button and the nightly request
#   vulcan-nightly-request.timer 10:00 PM IST: publishes the nightly request (the VM wakes at 9:50 PM)
#   vulcan-idle-shutdown.timer   stops the VM after 60 idle minutes (no SSH, no pull)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT="${PROJECT:-viecl-sap-dashboard}"
VM="${VM:-sap-loader}"
ZONE="${ZONE:-asia-south1-a}"
SSH=(gcloud compute ssh "$VM" --project "$PROJECT" --zone "$ZONE" --tunnel-through-iap --quiet)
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
# dataset names for the dashboard view build (no secrets)
BQ_PROJECT=$PROJECT
BQ_LOCATION=asia-south1
BQ_RAW_DATASET=vulcan_sap_prd_raw
BQ_CORE_DATASET=vulcan_sap_prd_core
BQ_MART_DATASET=vulcan_sap_prd_mart
BQ_MAX_BYTES_BILLED=5368709120
EOF
cat > "$STAGE/vulcan.env" <<EOF
# VULCAN SAP loader settings (no secrets). The SAP password is in Secret Manager: $PROJECT / sap-password.
GCP_PROJECT=$PROJECT
BQ_DATASET=vulcan_sap_prd_raw
SAP_PASSWORD_SECRET=sap-password
VIEWS_BUILD_DIR=/opt/vulcan/dashboard_build/backend
# refresh agent (Pub/Sub) and its status rows in vulcan_app.data_refresh
SAP_REFRESH_CMD=/opt/vulcan/bin/sap-pull
SAP_APP_DIR=/opt/vulcan
SAP_REFRESH_LOG_DIR=/var/lib/vulcan/refresh-logs
SAP_REFRESH_TOPIC=sap-refresh
SAP_REFRESH_SUBSCRIPTION=sap-refresh-vm
BQ_APP_DATASET=vulcan_app
BQ_LOCATION=asia-south1
EOF
cp "$ROOT/vulcan_sap_raw_to_bigquery.py" "$ROOT"/deploy/vm-system/sap-pull "$ROOT"/deploy/vm-system/request-refresh \
   "$ROOT"/deploy/vm-system/vulcan-sap-pull.service "$ROOT"/deploy/vm-system/vulcan-refresh-agent.service \
   "$ROOT"/deploy/vm-system/vulcan-nightly-request.* "$ROOT/deploy/vm/vulcan_refresh_agent.py" \
   "$ROOT/deploy/vm/vulcan_idle_shutdown.sh" "$ROOT"/deploy/vm/vulcan-idle-shutdown.* "$STAGE/"
if find "$STAGE" \( -name "*.sap_env" -o -name "*credential*" -o -name "*.json" -o -name "*.db" \) | grep -q .; then
  echo "ERROR: a secret-looking file is staged; nothing was copied." >&2; exit 1
fi

echo "== Copying to $VM ($PROJECT)"
"${SSH[@]}" --command "rm -rf /tmp/vulcan-install && mkdir -p /tmp/vulcan-install" >/dev/null
gcloud compute scp --recurse "$STAGE"/. "$VM:/tmp/vulcan-install/" --project "$PROJECT" --zone "$ZONE" --tunnel-through-iap --quiet >/dev/null

echo "== Installing (sudo)"
"${SSH[@]}" --command "sudo bash -s" <<'REMOTE'
set -euo pipefail
I=/tmp/vulcan-install
export DEBIAN_FRONTEND=noninteractive
command -v python3 >/dev/null && python3 -c "import venv, ensurepip" 2>/dev/null || { apt-get update -qq && apt-get install -y -qq python3-venv >/dev/null; }
id vulcan >/dev/null 2>&1 || useradd --system --home-dir /var/lib/vulcan --shell /usr/sbin/nologin vulcan
install -d -o root -g root -m 0755 /opt/vulcan /opt/vulcan/bin
install -d -o root -g vulcan -m 0750 /etc/vulcan
install -d -o vulcan -g vulcan -m 0750 /var/lib/vulcan
install -o root -g root -m 0644 "$I/vulcan_sap_raw_to_bigquery.py" /opt/vulcan/
install -o root -g root -m 0755 "$I/sap-pull" /opt/vulcan/bin/sap-pull
install -o root -g root -m 0755 "$I/request-refresh" /opt/vulcan/bin/request-refresh
install -o root -g root -m 0644 "$I/vulcan_refresh_agent.py" /opt/vulcan/
install -o root -g root -m 0755 "$I/vulcan_idle_shutdown.sh" /usr/local/bin/vulcan_idle_shutdown.sh
install -o root -g vulcan -m 0640 "$I/vulcan.env" /etc/vulcan/vulcan.env
rm -rf /opt/vulcan/dashboard_build && cp -r "$I/dashboard_build" /opt/vulcan/ && chown -R root:root /opt/vulcan/dashboard_build && chmod -R go-w,o+rX /opt/vulcan/dashboard_build
[ -x /opt/vulcan/.venv/bin/python ] || python3 -m venv /opt/vulcan/.venv
/opt/vulcan/.venv/bin/pip install -q --disable-pip-version-check google-cloud-bigquery==3.47.0 google-cloud-pubsub "PyYAML>=6.0" python-dotenv==1.0.1
install -o root -g root -m 0644 "$I"/vulcan-sap-pull.service "$I"/vulcan-refresh-agent.service "$I"/vulcan-nightly-request.service \
  "$I"/vulcan-nightly-request.timer "$I"/vulcan-idle-shutdown.service "$I"/vulcan-idle-shutdown.timer /etc/systemd/system/
# the nightly pull goes through the agent now: the old direct timer is retired (one nightly pull only)
systemctl disable --now vulcan-sap-pull.timer 2>/dev/null || true
rm -f /etc/systemd/system/vulcan-sap-pull.timer
systemctl daemon-reload
systemctl enable --now vulcan-refresh-agent.service vulcan-nightly-request.timer vulcan-idle-shutdown.timer
systemctl restart vulcan-refresh-agent.service
rm -rf "$I"
echo "-- agent: $(systemctl is-active vulcan-refresh-agent) | nightly request: $(systemctl is-enabled vulcan-nightly-request.timer) | idle check: $(systemctl is-active vulcan-idle-shutdown.timer)"
REMOTE
echo "== Done. Test (Pub/Sub path, nothing written):  gcloud pubsub topics publish sap-refresh --project $PROJECT --message '{\"requestedBy\":\"test\",\"testTables\":[\"TVM1T\"]}'"
