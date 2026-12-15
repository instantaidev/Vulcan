#!/usr/bin/env bash
# One-time (and safe to re-run) setup of the GCP resources the Cloud Run service needs.
#   deploy/setup.sh [--project PROJECT] [--region asia-south1]
# Creates: APIs, Artifact Registry repo, service account + roles, BigQuery datasets, Secret Manager secrets.
# Secret values are read from a hidden prompt (or stdin) and never printed. backend/.env is never read.
set -euo pipefail

REGION="asia-south1"
PROJECT=""
SERVICE_ACCOUNT_NAME="vulcan-dashboard"
REPO="vulcan"
BQ_DATASETS=("vulcan_sap_prd_core" "vulcan_sap_prd_mart" "vulcan_sap_qas_core" "vulcan_sap_qas_mart" "vulcan_sap_qas_app")  # read-only for the app; never raw
# The app's own data (change move-app-store-to-bigquery): the app reads AND writes these two.
APP_DATA_DATASET="vulcan_app"            # users, roles, planning edits, audit
APP_SECURE_DATASET="vulcan_app_secure"   # password hashes: only this service account (and project owners) can read it

while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="${2:?--project needs a value}"; shift 2 ;;
    --region)  REGION="${2:?--region needs a value}"; shift 2 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
[ -n "$PROJECT" ] || { echo "No project. Pass --project or run: gcloud config set project <id>" >&2; exit 1; }
gcloud auth list --filter=status:ACTIVE --format='value(account)' | grep -q . \
  || { echo "Not logged in. Run: gcloud auth login" >&2; exit 1; }

SA="${SERVICE_ACCOUNT_NAME}@${PROJECT}.iam.gserviceaccount.com"
say() { printf '\n== %s\n' "$*"; }

say "Project ${PROJECT}, region ${REGION}"
echo "Service account: ${SA}"

say "Enabling APIs"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  secretmanager.googleapis.com storage.googleapis.com bigquery.googleapis.com iam.googleapis.com \
  --project "$PROJECT"

say "Artifact Registry repository '${REPO}'"
if gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
  echo "exists, skipping"
else
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location "$REGION" \
    --description="VULCAN dashboard images" --project "$PROJECT"
fi

say "Service account"
if gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1; then
  echo "exists, skipping creation"
else
  gcloud iam service-accounts create "$SERVICE_ACCOUNT_NAME" --display-name="VULCAN dashboard (Cloud Run)" --project "$PROJECT"
  sleep 5  # let IAM see the new account before granting roles
fi

say "BigQuery: Job User on the project (runs queries)"
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:${SA}" \
  --role="roles/bigquery.jobUser" --condition=None --quiet >/dev/null
echo "granted"

say "BigQuery: Data Viewer on core, mart and app datasets only"
for ds in "${BQ_DATASETS[@]}"; do
  if bq --project_id="$PROJECT" --location="$REGION" show --format=none "${PROJECT}:${ds}" >/dev/null 2>&1; then
    bq --project_id="$PROJECT" --location="$REGION" query --use_legacy_sql=false --quiet \
      "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`${PROJECT}.${ds}\` TO 'serviceAccount:${SA}'" >/dev/null
    echo "${ds}: granted"
  else
    echo "${ds}: dataset not found, skipped. Re-run setup.sh after it exists."
  fi
done

say "BigQuery: the app's own datasets (created here, writable by the app's service account only)"
for ds in "$APP_DATA_DATASET" "$APP_SECURE_DATASET"; do
  if bq --project_id="$PROJECT" --location="$REGION" show --format=none "${PROJECT}:${ds}" >/dev/null 2>&1; then
    echo "${ds}: exists"
  else
    bq --project_id="$PROJECT" --location="$REGION" mk --dataset --location="$REGION" "${PROJECT}:${ds}" >/dev/null
    echo "${ds}: created"
  fi
  bq --project_id="$PROJECT" --location="$REGION" query --use_legacy_sql=false --quiet \
    "GRANT \`roles/bigquery.dataEditor\` ON SCHEMA \`${PROJECT}.${ds}\` TO 'serviceAccount:${SA}'" >/dev/null
  echo "${ds}: Data Editor granted to the service account"
done
echo "Grant analysts access to ${APP_DATA_DATASET} only. Never grant anyone but the service account (and owners) access to ${APP_SECURE_DATASET}."

ensure_secret() {  # name
  local name="$1"
  if ! gcloud secrets describe "$name" --project "$PROJECT" >/dev/null 2>&1; then
    gcloud secrets create "$name" --replication-policy=automatic --project "$PROJECT" >/dev/null
  fi
}
grant_secret() {  # name
  gcloud secrets add-iam-policy-binding "$1" --member="serviceAccount:${SA}" \
    --role="roles/secretmanager.secretAccessor" --project "$PROJECT" >/dev/null
}
has_version() { [ -n "$(gcloud secrets versions list "$1" --project "$PROJECT" --filter='state=ENABLED' --limit=1 --format='value(name)' 2>/dev/null)" ]; }

say "Secrets (values are never printed)"
# AUTH_SECRET: generated here, only once. Changing it signs everyone out, so an existing one is kept.
ensure_secret AUTH_SECRET
if has_version AUTH_SECRET; then
  echo "AUTH_SECRET: already has a value, kept"
else
  openssl rand -base64 48 | tr -d '\n' | gcloud secrets versions add AUTH_SECRET --data-file=- --project "$PROJECT" >/dev/null
  echo "AUTH_SECRET: generated"
fi
grant_secret AUTH_SECRET

# SESSION_SECRET signs the session cookie. Generated once; changing it signs everyone out, so an existing one is kept.
ensure_secret SESSION_SECRET
if has_version SESSION_SECRET; then
  echo "SESSION_SECRET: already has a value, kept"
else
  openssl rand -base64 48 | tr -d '\n' | gcloud secrets versions add SESSION_SECRET --data-file=- --project "$PROJECT" >/dev/null
  echo "SESSION_SECRET: generated"
fi
grant_secret SESSION_SECRET

for name in SMTP_PASSWORD GEMINI_API_KEY SAP_API_KEY; do
  if has_version "$name"; then
    echo "${name}: already has a value, kept"
    ensure_secret "$name"; grant_secret "$name"
    continue
  fi
  if [ -t 0 ]; then
    read -r -s -p "${name} (press Enter to skip): " value; echo
  else
    IFS= read -r value || value=""  # piped input: one line per secret, in the order above
  fi
  if [ -z "$value" ]; then
    echo "${name}: skipped"
    continue
  fi
  ensure_secret "$name"
  printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- --project "$PROJECT" >/dev/null
  grant_secret "$name"
  unset value
  echo "${name}: stored"
done

say "Done"
cat <<EOM
Next:
  1. cp deploy/cloudrun.env.example.yaml deploy/cloudrun.env.yaml and fill it in
     (BQ_PROJECT=${PROJECT}).
  2. deploy/deploy.sh
EOM
