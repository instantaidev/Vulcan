#!/usr/bin/env bash
# Stop this VM after IDLE_MINUTES with nothing going on (9 Dec 2026). Run by vulcan-idle-shutdown.timer every 5 minutes.
# "Something going on" = an SSH connection (VS Code Remote included), a refresh or SAP pull running, or the first
# IDLE_MINUTES after boot. The VM wakes again at 9:50 PM IST (instance schedule) or when the dashboard button starts it.
set -euo pipefail
IDLE_MINUTES="${IDLE_MINUTES:-60}"
STATE_DIR=/var/lib/vulcan-idle
STAMP="$STATE_DIR/last_active"
BUSY_FLAG=/run/vulcan-refresh/busy
mkdir -p "$STATE_DIR"
now=$(date +%s)
boot=$(( now - $(cut -d. -f1 /proc/uptime) ))

reason=""
if ss -Htn state established '( sport = :22 )' | grep -q .; then reason="ssh connection"
elif [ -e "$BUSY_FLAG" ]; then reason="refresh running"
elif systemctl is-active --quiet vulcan-sap-pull 2>/dev/null; then reason="SAP pull service running"
elif pgrep -f "python[0-9.]* .*vulcan_sap_raw_to_bigquery[.]py" >/dev/null; then reason="SAP pull running"
fi

# a stamp from before this boot does not count: the idle hour starts at boot at the earliest
last=$(cat "$STAMP" 2>/dev/null || echo 0)
[ "$last" -lt "$boot" ] && last=$boot
if [ -n "$reason" ]; then
  [ -z "${DRY_RUN:-}" ] && echo "$now" > "$STAMP"
  [ -n "${DRY_RUN:-}" ] && echo "active: $reason"
  exit 0
fi
[ -n "${DRY_RUN:-}" ] && echo "idle for $(( (now - last) / 60 )) min (stops at ${IDLE_MINUTES})"
idle=$(( (now - last) / 60 ))
if [ "$idle" -ge "$IDLE_MINUTES" ]; then
  if [ -n "${DRY_RUN:-}" ]; then echo "would stop: idle ${idle} min"; exit 0; fi
  logger -t vulcan-idle "idle for ${idle} min (no ssh, no refresh): stopping the VM"
  /sbin/shutdown -h now
fi
