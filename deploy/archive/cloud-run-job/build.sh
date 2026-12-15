#!/usr/bin/env bash
# Build the sap-raw-load image from a staged folder holding ONLY the files the job needs (no .env, no secrets).
#   deploy/loader/build.sh            stage, list, build and push with Cloud Build; prints the image tag
#   deploy/loader/build.sh --stage    stage and list only (nothing leaves the laptop)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT="${PROJECT:-glossy-grin-512906-a8}"
REPO="asia-south1-docker.pkg.dev/$PROJECT/vulcan"
JOB=sap-raw-load
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
B="$STAGE/backend"
mkdir -p "$B/app/pipeline/sql" "$B/app/planning" "$B/config"
cp "$ROOT/vulcan_sap_raw_to_bigquery.py" "$ROOT/deploy/loader/cloud_run_entry.py" "$ROOT/deploy/loader/Dockerfile" "$STAGE/"
cp "$ROOT/backend/app/__init__.py" "$ROOT/backend/app/config.py" "$B/app/"
cp "$ROOT"/backend/app/pipeline/*.py "$B/app/pipeline/"
cp "$ROOT"/backend/app/pipeline/sql/*.sql "$B/app/pipeline/sql/"
cp "$ROOT/backend/app/planning/__init__.py" "$ROOT/backend/app/planning/config.py" "$B/app/planning/"
cp "$ROOT/backend/config/planning.yaml" "$B/config/"
# refuse to build if anything secret-looking got in
if find "$STAGE" \( -name ".env*" -o -name "*.sap_env" -o -name "*.db" -o -name "*credential*" -o -name "*.json" \) | grep -q .; then
  echo "ERROR: a secret-looking file is in the build folder; nothing was built." >&2; exit 1
fi
echo "== Build folder ($(find "$STAGE" -type f | wc -l | tr -d ' ') files):"
(cd "$STAGE" && find . -type f | sort)
[ "${1:-}" = "--stage" ] && exit 0
TAG="$(date +%Y%m%d-%H%M%S)"
gcloud builds submit "$STAGE" --project "$PROJECT" --region asia-south1 --tag "$REPO/$JOB:$TAG" >/dev/null
echo "IMAGE=$REPO/$JOB:$TAG"
