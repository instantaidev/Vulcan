#!/usr/bin/env bash
# Set up (or check) everything the SAP refresh chain needs in one project (DEP-009, 10 Dec 2026). Safe to re-run.
#
#   deploy/setup_refresh_chain.sh --project viecl-sap-dashboard [--vm sap-loader --zone asia-south1-a]
#                                 [--service-url https://sap-dashboard-<number>.asia-south1.run.app]
#
# Run after deploy/setup.sh (which creates the dashboard's service account) and after the VM exists. Creates or ensures:
#   - APIs: Compute, Pub/Sub, Cloud Scheduler, IAP, Secret Manager, BigQuery
#   - VM account sap-loader-vm: BigQuery Job User; Data Editor on the raw/core/mart datasets only; Data Editor on the one
#     app table it reports into (vulcan_app.data_refresh); reads the secret sap-password; Pub/Sub subscriber/publisher
#   - Pub/Sub topic sap-refresh + subscription sap-refresh-vm (ack 600 s, 7-day retention, never expires, retry 60-600 s)
#   - dashboard account vulcan-dashboard: publish to sap-refresh; view + start the VM only (custom role vulcanVmStarter);
#     read vulcan_sap_prd_raw.etl_load_log only (refresh progress)
#   - VM: OS Login on, start every day at 9:50 PM IST (instance schedule sap-vm-wake-2150)
#   - firewall: SSH only through IAP
#   - with --service-url: Cloud Scheduler jobs vulcan-scheduled-0015 / -2230 (freeze, efficiency snapshot, month-opening
#     stock) calling POST /api/internal/scheduled-run as sap-scheduler (OIDC, 3 retries 10 min apart)
# The SAP password itself is never handled here: deploy/vm-system/README.md says how to store it.
set -euo pipefail
PROJECT="" REGION="asia-south1" ZONE="asia-south1-a" VM="sap-loader" SERVICE_URL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="${2:?}"; shift 2 ;;
    --region) REGION="${2:?}"; shift 2 ;;
    --zone) ZONE="${2:?}"; shift 2 ;;
    --vm) VM="${2:?}"; shift 2 ;;
    --service-url) SERVICE_URL="${2%/}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
[ -n "$PROJECT" ] || { echo "No project: pass --project" >&2; exit 1; }
VM_SA="sap-loader-vm@${PROJECT}.iam.gserviceaccount.com"
DASH_SA="vulcan-dashboard@${PROJECT}.iam.gserviceaccount.com"
SCHED_SA="sap-scheduler@${PROJECT}.iam.gserviceaccount.com"
NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
G=(--project "$PROJECT" --quiet)
say() { printf '\n== %s\n' "$*"; }
sql() { bq --project_id="$PROJECT" --location="$REGION" query --use_legacy_sql=false --quiet "$1" >/dev/null; }
has_sa() { gcloud iam service-accounts describe "$1" "${G[@]}" >/dev/null 2>&1; }
ensure_sa() {  # a new account takes a little while before other services accept it
  has_sa "$1@${PROJECT}.iam.gserviceaccount.com" || { gcloud iam service-accounts create "$1" --display-name "$2" "${G[@]}" >/dev/null; sleep 20; }
}

say "Project $PROJECT, VM $VM ($ZONE)"
gcloud services enable compute.googleapis.com pubsub.googleapis.com cloudscheduler.googleapis.com iap.googleapis.com \
  secretmanager.googleapis.com bigquery.googleapis.com "${G[@]}"
has_sa "$DASH_SA" || { echo "The dashboard account $DASH_SA does not exist: run deploy/setup.sh first." >&2; exit 1; }
gcloud compute instances describe "$VM" --zone "$ZONE" "${G[@]}" >/dev/null || { echo "VM $VM not found." >&2; exit 1; }

say "VM account $VM_SA: BigQuery"
ensure_sa sap-loader-vm "SAP loader VM (pulls SAP into BigQuery)"
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$VM_SA" --role roles/bigquery.jobUser --condition=None "${G[@]}" >/dev/null
for ds in vulcan_sap_prd_raw vulcan_sap_prd_core vulcan_sap_prd_mart; do
  sql "GRANT \`roles/bigquery.dataEditor\` ON SCHEMA \`${PROJECT}.${ds}\` TO 'serviceAccount:${VM_SA}'" && echo "$ds: Data Editor"
done
if bq --project_id="$PROJECT" show --format=none "${PROJECT}:vulcan_app.data_refresh" >/dev/null 2>&1; then
  sql "GRANT \`roles/bigquery.dataEditor\` ON TABLE \`${PROJECT}.vulcan_app.data_refresh\` TO 'serviceAccount:${VM_SA}'" && echo "vulcan_app.data_refresh: Data Editor (table only)"
else
  echo "vulcan_app.data_refresh not found: re-run after the app data is in place."
fi
gcloud secrets describe sap-password "${G[@]}" >/dev/null 2>&1 \
  || gcloud secrets create sap-password --replication-policy=user-managed --locations="$REGION" "${G[@]}" >/dev/null
gcloud secrets add-iam-policy-binding sap-password --member "serviceAccount:$VM_SA" --role roles/secretmanager.secretAccessor "${G[@]}" >/dev/null
echo "sap-password: readable by the VM account only"

say "Pub/Sub"
gcloud pubsub topics describe sap-refresh "${G[@]}" >/dev/null 2>&1 \
  || gcloud pubsub topics create sap-refresh --message-retention-duration=7d "${G[@]}" >/dev/null
if gcloud pubsub subscriptions describe sap-refresh-vm "${G[@]}" >/dev/null 2>&1; then
  gcloud pubsub subscriptions update sap-refresh-vm --ack-deadline=600 --message-retention-duration=7d --expiration-period=never \
    --min-retry-delay=60s --max-retry-delay=600s "${G[@]}" >/dev/null
else
  gcloud pubsub subscriptions create sap-refresh-vm --topic sap-refresh --ack-deadline=600 --message-retention-duration=7d \
    --expiration-period=never --min-retry-delay=60s --max-retry-delay=600s "${G[@]}" >/dev/null
fi
gcloud pubsub subscriptions add-iam-policy-binding sap-refresh-vm --member "serviceAccount:$VM_SA" --role roles/pubsub.subscriber "${G[@]}" >/dev/null
gcloud pubsub topics add-iam-policy-binding sap-refresh --member "serviceAccount:$VM_SA" --role roles/pubsub.publisher "${G[@]}" >/dev/null
gcloud pubsub topics add-iam-policy-binding sap-refresh --member "serviceAccount:$DASH_SA" --role roles/pubsub.publisher "${G[@]}" >/dev/null
echo "topic sap-refresh, subscription sap-refresh-vm: VM receives and publishes; dashboard publishes"

say "Dashboard account $DASH_SA: the VM and the refresh progress"
gcloud iam roles describe vulcanVmStarter "${G[@]}" >/dev/null 2>&1 \
  || gcloud iam roles create vulcanVmStarter --title "Vulcan: view and start the SAP VM" \
       --permissions=compute.instances.get,compute.instances.start --stage=GA "${G[@]}" >/dev/null
for attempt in 1 2 3 4 5 6 7 8 9; do  # a role created a moment ago takes a little while to be usable
  gcloud compute instances add-iam-policy-binding "$VM" --zone "$ZONE" --member "serviceAccount:$DASH_SA" \
    --role "projects/$PROJECT/roles/vulcanVmStarter" "${G[@]}" >/dev/null 2>&1 && break
  [ "$attempt" = 9 ] && { echo "Could not bind vulcanVmStarter on $VM" >&2; exit 1; }
  sleep 10
done
echo "$VM: view + start only"
if bq --project_id="$PROJECT" show --format=none "${PROJECT}:vulcan_sap_prd_raw.etl_load_log" >/dev/null 2>&1; then
  sql "GRANT \`roles/bigquery.dataViewer\` ON TABLE \`${PROJECT}.vulcan_sap_prd_raw.etl_load_log\` TO 'serviceAccount:${DASH_SA}'" \
    && echo "vulcan_sap_prd_raw.etl_load_log: read (table only; raw also holds HR data)"
else
  echo "etl_load_log not found yet: re-run after the first SAP pull."
fi

say "VM: OS Login, 9:50 PM IST start, SSH through IAP only"
gcloud compute instances add-metadata "$VM" --zone "$ZONE" --metadata enable-oslogin=TRUE "${G[@]}" >/dev/null
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:service-${NUMBER}@compute-system.iam.gserviceaccount.com" \
  --role roles/compute.instanceAdmin.v1 --condition=None "${G[@]}" >/dev/null  # instance schedules start VMs as this agent
gcloud compute resource-policies describe sap-vm-wake-2150 --region "$REGION" "${G[@]}" >/dev/null 2>&1 \
  || gcloud compute resource-policies create instance-schedule sap-vm-wake-2150 --region "$REGION" \
       --description "Start the SAP VM at 9:50 PM IST for the 10 PM pull" --vm-start-schedule="50 21 * * *" --timezone="Asia/Kolkata" "${G[@]}" >/dev/null
if ! gcloud compute instances describe "$VM" --zone "$ZONE" --format="value(resourcePolicies)" "${G[@]}" | grep -q sap-vm-wake-2150; then
  gcloud compute instances add-resource-policies "$VM" --zone "$ZONE" --resource-policies=sap-vm-wake-2150 "${G[@]}" >/dev/null
fi
echo "$VM starts daily at 9:50 PM IST"
gcloud compute firewall-rules describe allow-iap-ssh "${G[@]}" >/dev/null 2>&1 \
  || gcloud compute firewall-rules create allow-iap-ssh --network default --direction INGRESS --allow tcp:22 \
       --source-ranges 35.235.240.0/20 --description "SSH only through Identity-Aware Proxy" "${G[@]}" >/dev/null
for rule in default-allow-ssh default-allow-rdp; do
  gcloud compute firewall-rules describe "$rule" "${G[@]}" >/dev/null 2>&1 && echo "WARNING: $rule (open to the internet) exists; delete it: gcloud compute firewall-rules delete $rule --project $PROJECT"
done
echo "firewall: SSH only through IAP"

if [ -n "$SERVICE_URL" ]; then
  say "Cloud Scheduler: scheduled work at 00:15 and 22:30 IST"
  ensure_sa sap-scheduler "Calls the dashboard's scheduled work (Cloud Scheduler)"
  for spec in "vulcan-scheduled-0015|15 0 * * *|Freeze next month (on the 29th), month-opening ready stock (on the 1st), efficiency snapshot" \
              "vulcan-scheduled-2230|30 22 * * *|Efficiency snapshot after the 10 PM SAP pull (also re-checks freeze and opening; idempotent)"; do
    IFS='|' read -r name cron desc <<< "$spec"
    verb=create; gcloud scheduler jobs describe "$name" --location "$REGION" "${G[@]}" >/dev/null 2>&1 && verb=update
    gcloud scheduler jobs "$verb" http "$name" --location "$REGION" --schedule "$cron" --time-zone "Asia/Kolkata" \
      --uri "$SERVICE_URL/api/internal/scheduled-run" --http-method POST \
      $([ "$verb" = create ] && echo --headers || echo --update-headers) "X-Requested-With=fetch,Content-Type=application/json" \
      --message-body '{}' --oidc-service-account-email "$SCHED_SA" --oidc-token-audience "$SERVICE_URL" \
      --attempt-deadline 900s --max-retry-attempts 3 --min-backoff 600s --max-backoff 600s --description "$desc" "${G[@]}" >/dev/null
    echo "$name ($cron IST): ${verb}d"
  done
  echo "The service needs SCHEDULER_INVOKER=$SCHED_SA and SCHEDULER_AUDIENCE=$SERVICE_URL"
else
  say "Cloud Scheduler skipped (no --service-url): re-run with the service URL after the first deploy"
fi
say "Done"
