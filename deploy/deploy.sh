#!/usr/bin/env bash
# Build the image in Cloud Build, push it to Artifact Registry and deploy it to Cloud Run.
#   deploy/deploy.sh [--tag TAG] [--no-traffic] [--skip-tests] [--project P] [--region R] [--env-file FILE]
# --env-file    the settings file (default deploy/cloudrun.env.yaml); one per project, e.g.
#               deploy/deploy.sh --project viecl-sap-dashboard --env-file deploy/cloudrun.env.viecl-sap-dashboard.yaml
# --no-traffic  deploy the revision under a test URL and print the command that moves traffic to it.
# Needs deploy/cloudrun.env.yaml (copy of cloudrun.env.example.yaml). Secrets come from Secret Manager.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$ROOT/deploy/cloudrun.env.yaml"
REGION="asia-south1"
PROJECT=""
TAG=""
NO_TRAFFIC=0
SKIP_TESTS=0
SERVICE="sap-dashboard"
REPO="vulcan"
SA_NAME="vulcan-dashboard"
SECRET_KEYS="AUTH_SECRET SESSION_SECRET SMTP_PASSWORD GEMINI_API_KEY SAP_API_KEY"   # injected when they exist in Secret Manager
FORBIDDEN_IN_ENV="AUTH_SECRET|SESSION_SECRET|SMTP_PASSWORD|GEMINI_API_KEY|SAP_API_KEY|DEMO_USER_PASSWORD"

die() { echo "ERROR: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --tag)        TAG="${2:?--tag needs a value}"; shift 2 ;;
    --no-traffic) NO_TRAFFIC=1; shift ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    --project)    PROJECT="${2:?--project needs a value}"; shift 2 ;;
    --region)     REGION="${2:?--region needs a value}"; shift 2 ;;
    --env-file)   ENV_FILE="$(cd "$(dirname "${2:?--env-file needs a value}")" && pwd)/$(basename "$2")"; shift 2 ;;
    -h|--help)    sed -n '2,6p' "$0"; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done

# ---- Preflight (nothing is built until all of this passes) ----
command -v gcloud >/dev/null || die "gcloud is not installed"
gcloud auth list --filter=status:ACTIVE --format='value(account)' | grep -q . || die "Not logged in. Run: gcloud auth login"
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
[ -n "$PROJECT" ] || die "No project. Pass --project or run: gcloud config set project <id>"

[ -f "$ENV_FILE" ] || die "$ENV_FILE is missing. Copy deploy/cloudrun.env.example.yaml and fill it in."
grep -qE "^BQ_PROJECT:[[:space:]]*\"$PROJECT\"" "$ENV_FILE" \
  || die "BQ_PROJECT in $ENV_FILE is not \"$PROJECT\": wrong settings file for this project? (use --env-file)"
if bad="$(sed -E 's/[[:space:]]+#.*$//' "$ENV_FILE" | grep -nE '^[A-Z_]+:.*<[A-Za-z0-9_-]+>')"; then
  echo "$bad" | sed -E 's/^([0-9]+):([A-Z_]+):.*/  line \1: \2 still has a <placeholder>/' >&2
  die "Replace the placeholders in deploy/cloudrun.env.yaml first."
fi
if bad="$(grep -E "^($FORBIDDEN_IN_ENV)[[:space:]]*:" "$ENV_FILE" | sed -E 's/^([A-Z_]+).*/\1/')"; then
  echo "$bad" | sed 's/^/  /' >&2
  die "Secrets must not be in deploy/cloudrun.env.yaml. Store them in Secret Manager (deploy/setup.sh)."
fi

SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1 || die "Service account $SA not found. Run deploy/setup.sh first."
SET_SECRETS=""
for key in $SECRET_KEYS; do
  if [ -n "$(gcloud secrets versions list "$key" --project "$PROJECT" --filter='state=ENABLED' --limit=1 --format='value(name)' 2>/dev/null)" ]; then
    SET_SECRETS="${SET_SECRETS:+$SET_SECRETS,}${key}=${key}:latest"
  fi
done
case ",$SET_SECRETS," in *,AUTH_SECRET=*) ;; *) die "AUTH_SECRET is not in Secret Manager. Run deploy/setup.sh." ;; esac
case ",$SET_SECRETS," in *,SESSION_SECRET=*) ;; *) die "SESSION_SECRET is not in Secret Manager (sessions are signed cookies now). Run deploy/setup.sh." ;; esac

if [ -z "$TAG" ]; then
  if git -C "$ROOT" rev-parse --short HEAD >/dev/null 2>&1; then
    TAG="$(git -C "$ROOT" rev-parse --short HEAD)"
    [ -z "$(git -C "$ROOT" status --porcelain 2>/dev/null)" ] || TAG="${TAG}-dirty-$(date +%Y%m%d%H%M%S)"
  else
    TAG="$(date +%Y%m%d-%H%M%S)"
  fi
fi
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/${SERVICE}:${TAG}"
echo "Project ${PROJECT} | region ${REGION} | image tag ${TAG}"

# ---- Tests (design D9) ----
if [ "$SKIP_TESTS" -eq 0 ]; then
  PY=""
  for c in "$ROOT/.venv/bin/python" "$ROOT/backend/venv/bin/python"; do [ -x "$c" ] && { PY="$c"; break; }; done
  [ -n "$PY" ] || die "No Python virtualenv with the dev requirements found (or pass --skip-tests)."
  echo "== backend tests"; (cd "$ROOT/backend" && "$PY" -m pytest -q)
  echo "== frontend tests"; (cd "$ROOT/frontend" && npx vitest run)
  echo "== frontend build"; (cd "$ROOT/frontend" && npm run build >/dev/null)
fi

# ---- Build and push (Cloud Build is linux/amd64; no local Docker needed) ----
echo "== Cloud Build"
gcloud builds submit "$ROOT" --tag "$IMAGE" --project "$PROJECT" --region "$REGION" --quiet

# ---- Deploy ----
EXISTS=0
gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" >/dev/null 2>&1 && EXISTS=1
TRAFFIC_ARGS=()
REV_TAG=""
if [ "$NO_TRAFFIC" -eq 1 ]; then
  if [ "$EXISTS" -eq 1 ]; then
    REV_TAG="t$(printf '%s' "$TAG" | tr 'A-Z_.' 'a-z--' | tr -cd 'a-z0-9-')"
    TRAFFIC_ARGS=(--no-traffic --tag "$REV_TAG")
  else
    echo "First deploy: --no-traffic does not apply, deploying normally."
  fi
fi

# ---- Allowed IPs: the live service is the source of truth (10 Dec 2026) ----
# The admin edits EMPLOYEE_IP_ALLOWLIST / IP_ALLOWLIST on the Cloud Run page (Edit & deploy new revision -> Variables).
# A deploy keeps those live values instead of replacing them with the settings file, and copies them into the file.
DEPLOY_ENV_FILE="$ENV_FILE"
if [ "$EXISTS" -eq 1 ]; then
  DEPLOY_ENV_FILE="$(mktemp "${TMPDIR:-/tmp}/cloudrun-env.XXXXXX")"
  trap 'rm -f "$DEPLOY_ENV_FILE"' EXIT
  LIVE_JSON="$(mktemp "${TMPDIR:-/tmp}/cloudrun-live.XXXXXX")"
  trap 'rm -f "$DEPLOY_ENV_FILE" "$LIVE_JSON"' EXIT
  gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format=json > "$LIVE_JSON"
  python3 - "$ENV_FILE" "$DEPLOY_ENV_FILE" "$LIVE_JSON" <<'PY'
import json, re, sys
src, dst, live = sys.argv[1], sys.argv[2], sys.argv[3]
env = {e["name"]: e.get("value", "") for e in json.load(open(live))["spec"]["template"]["spec"]["containers"][0].get("env", [])
       if "value" in e}
keys = ("EMPLOYEE_IP_ALLOWLIST", "IP_ALLOWLIST")
text = open(src).read()
changed = False
for key in keys:
    if key not in env:
        continue
    line = re.compile(rf'^{key}:[ \t]*"([^"]*)"(.*)$', re.M)
    m = line.search(text)
    if not m:
        sys.exit(f"ERROR: {key} is set on the live service but has no quoted line in {src}")
    if m.group(1) != env[key]:
        print(f"  {key}: keeping the live value (edited on the Cloud Run page); the settings file is updated to match")
        text = text[:m.start()] + f'{key}: "{env[key]}"  # synced from the live service by deploy.sh' + text[m.end():]
        changed = True
open(dst, "w").write(text)
if changed:
    open(src, "w").write(text)
PY
fi

echo "== Cloud Run deploy"
gcloud run deploy "$SERVICE" \
  --image "$IMAGE" \
  --region "$REGION" --project "$PROJECT" \
  --service-account "$SA" \
  --env-vars-file "$DEPLOY_ENV_FILE" \
  --set-secrets "$SET_SECRETS" \
  --min-instances=0 --max-instances=1 \
  --cpu-throttling --execution-environment=gen2 \
  --cpu=1 --memory=1Gi --concurrency=40 --timeout=3600 --port=8080 \
  --startup-probe=httpGet.path=/api/health,httpGet.port=8080,initialDelaySeconds=0,timeoutSeconds=5,periodSeconds=5,failureThreshold=12 \
  --allow-unauthenticated \
  ${TRAFFIC_ARGS[@]+"${TRAFFIC_ARGS[@]}"} \
  --quiet

# ---- Report ----
URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.url)')"
REVISION="$(gcloud run revisions list --service "$SERVICE" --region "$REGION" --project "$PROJECT" --sort-by=~metadata.creationTimestamp --limit=1 --format='value(metadata.name)')"
CHECK_URL="$URL"
if [ -n "$REV_TAG" ]; then
  CHECK_URL="$(printf '%s' "$URL" | sed -E "s#^https://#https://${REV_TAG}---#")"
fi
echo
echo "Service:  $URL"
echo "Revision: $REVISION"
echo "Image:    $IMAGE"
echo "== health (${CHECK_URL}/api/health)"
if curl -fsS --max-time 60 "${CHECK_URL}/api/health"; then echo; else echo "Health check did not answer 200. See: gcloud run services logs read $SERVICE --region $REGION" >&2; fi

if [ -n "$REV_TAG" ]; then
  echo
  echo "The new revision has no traffic yet. Test it at: $CHECK_URL"
  echo "Move traffic to it:"
  echo "  gcloud run services update-traffic $SERVICE --region $REGION --project $PROJECT --to-revisions=${REVISION}=100"
fi
if ! grep -q "^FRONTEND_ORIGIN: \".*$URL" "$ENV_FILE"; then
  echo
  echo "NOTE: FRONTEND_ORIGIN in deploy/cloudrun.env.yaml does not include $URL."
  echo "      Set it to that URL and run deploy/deploy.sh again, or sign-in will fail its origin check."
fi
