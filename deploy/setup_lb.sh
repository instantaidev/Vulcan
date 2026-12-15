#!/usr/bin/env bash
# Put the Cloud Run service behind an external HTTPS load balancer with a Cloud Armor IP allowlist.
#   deploy/setup_lb.sh            create (or reuse) every piece and print the new address
#   deploy/setup_lb.sh --lockdown  then also set Cloud Run ingress to load-balancer-only (the run.app URL stops working)
# The address is <static-ip>.nip.io (no DNS work); a Google-managed certificate is issued for it (15-60 min).
# To change the allowlist later, edit ALLOWED below and run again: the rule is updated in place.
set -euo pipefail

PROJECT="${PROJECT:-glossy-grin-512906-a8}"
REGION="${REGION:-asia-south1}"
SERVICE="${SERVICE:-sap-dashboard}"
P="sap-dashboard"   # name prefix of the load balancer pieces

# Client offices (Sandip Mistry, 26 Nov 2026): Jio leased line and 136.233.168.34-37/29. They wrote 15.242.215.10 but the
# logs show 115.242.215.10 (27 Nov); both kept.
# EXTRA_IPS adds others, comma-separated (e.g. Digiplug support).
# Touhid (Digiplug support, home Jio line; may change): 223.233.84.182, added 27 Nov 2026.
ALLOWED="115.242.215.8/30,15.242.215.8/30,136.233.168.32/29,223.233.84.182/32${EXTRA_IPS:+,$EXTRA_IPS}"

g() { gcloud --project "$PROJECT" --quiet "$@"; }
exists() { g "$@" >/dev/null 2>&1; }

echo "== static IP"
exists compute addresses describe "$P-ip" --global || g compute addresses create "$P-ip" --global --ip-version=IPV4
IP=$(g compute addresses describe "$P-ip" --global --format='value(address)')
HOST="$IP.nip.io"
echo "   $IP  ->  https://$HOST"

echo "== serverless NEG and backend service"
exists compute network-endpoint-groups describe "$P-neg" --region "$REGION" || \
  g compute network-endpoint-groups create "$P-neg" --region "$REGION" --network-endpoint-type=serverless --cloud-run-service="$SERVICE"
exists compute backend-services describe "$P-backend" --global || {
  g compute backend-services create "$P-backend" --global --load-balancing-scheme=EXTERNAL_MANAGED --enable-logging --logging-sample-rate=1
  g compute backend-services add-backend "$P-backend" --global --network-endpoint-group="$P-neg" --network-endpoint-group-region="$REGION"
}

echo "== Cloud Armor allowlist: $ALLOWED"
exists compute security-policies describe "$P-allowlist" || \
  g compute security-policies create "$P-allowlist" --description="Only the client's offices may reach the dashboard"
g compute security-policies rules update 2147483647 --security-policy "$P-allowlist" --action=deny-403 \
  --description="everyone else"
if exists compute security-policies rules describe 1000 --security-policy "$P-allowlist"; then
  g compute security-policies rules update 1000 --security-policy "$P-allowlist" --src-ip-ranges="$ALLOWED" --action=allow
else
  g compute security-policies rules create 1000 --security-policy "$P-allowlist" --src-ip-ranges="$ALLOWED" --action=allow \
    --description="client offices"
fi
g compute backend-services update "$P-backend" --global --security-policy "$P-allowlist"

echo "== HTTPS front end for $HOST"
exists compute url-maps describe "$P-urlmap" --global || g compute url-maps create "$P-urlmap" --global --default-service "$P-backend"
exists compute ssl-certificates describe "$P-cert" --global || g compute ssl-certificates create "$P-cert" --global --domains "$HOST"
exists compute target-https-proxies describe "$P-https" --global || \
  g compute target-https-proxies create "$P-https" --global --url-map "$P-urlmap" --ssl-certificates "$P-cert"
exists compute forwarding-rules describe "$P-https-rule" --global || \
  g compute forwarding-rules create "$P-https-rule" --global --load-balancing-scheme=EXTERNAL_MANAGED --address "$P-ip" \
    --target-https-proxy "$P-https" --ports 443

echo "== HTTP -> HTTPS redirect"
if ! exists compute url-maps describe "$P-redirect" --global; then
  tmp=$(mktemp)
  printf 'name: %s-redirect\ndefaultUrlRedirect:\n  httpsRedirect: true\n  redirectResponseCode: MOVED_PERMANENTLY_DEFAULT\n' "$P" >"$tmp"
  g compute url-maps import "$P-redirect" --global --source "$tmp"
  rm -f "$tmp"
fi
exists compute target-http-proxies describe "$P-http" --global || g compute target-http-proxies create "$P-http" --global --url-map "$P-redirect"
exists compute forwarding-rules describe "$P-http-rule" --global || \
  g compute forwarding-rules create "$P-http-rule" --global --load-balancing-scheme=EXTERNAL_MANAGED --address "$P-ip" \
    --target-http-proxy "$P-http" --ports 80

echo "== certificate status: $(g compute ssl-certificates describe "$P-cert" --global --format='value(managed.status)')"
echo "   (PROVISIONING is normal for 15-60 minutes; it must say ACTIVE before the address works)"

if [[ "${1:-}" == "--lockdown" ]]; then
  echo "== Cloud Run ingress: internal-and-cloud-load-balancing (the run.app URL stops answering)"
  g run services update "$SERVICE" --region "$REGION" --ingress internal-and-cloud-load-balancing
fi
echo "Done. Address: https://$HOST"
