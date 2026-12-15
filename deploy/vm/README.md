# SAP pull on the VM `sap-test` (9 Dec 2026)

SAP accepts calls only from **34.100.159.10**, the VM's own static IP. The VM therefore pulls SAP and rebuilds the
dashboard views. Cloud NAT and a Cloud Run job were tried on 7–8 Dec: through NAT a full pull took about 13 times as
long, so both were removed (see `deploy/archive/cloud-run-job/`).

```
9:50 PM IST   instance schedule sap-vm-wake-2150 starts the VM
10:00 PM IST  VM crontab publishes {"requestedBy":"Nightly schedule (10 PM)"} to Pub/Sub topic sap-refresh
Button        dashboard writes a 'queued' row in vulcan_app.data_refresh, publishes {id,...}, starts the VM if stopped
              ↓
VM            vulcan-refresh-agent.service (streaming pull on subscription sap-refresh-vm, one request at a time)
              runs: . ./.sap_env && python vulcan_sap_raw_to_bigquery.py --build-views
              → SAP pull (about 10 min) → view rebuild (about 30 s, only if every table succeeded)
              → data_refresh row: running → done | failed (the button shows it, with "n/23 tables")
Idle          vulcan-idle-shutdown.timer stops the VM after 60 min with no SSH connection and no refresh
```

## Pieces

| Where | What |
|---|---|
| VM `sap-test` (asia-south1-a) | Normal VM (not Spot), e2-standard-2, IP 34.100.159.10, instance schedule `sap-vm-wake-2150` |
| `~/touhid_workspace/vulcan_sap_application/` | the loader, `vulcan_refresh_agent.py`, `dashboard_build/backend/` (view build), `.sap_env` (SAP password, never copied) |
| systemd | `vulcan-refresh-agent.service` (always on), `vulcan-idle-shutdown.timer` (every 5 min) |
| crontab of `touhids` | `30 16 * * *` UTC = 10:00 PM IST: the nightly request |
| Pub/Sub | topic `sap-refresh`, subscription `sap-refresh-vm` (never expires, 7-day retention, retry 60–600 s) |
| IAM | dashboard SA: publish to `sap-refresh`; custom role `vulcanVmStarter` (view + start) on `sap-test` only |
| Logs | `~/refresh-logs/refresh-*.log` (one per request), `journalctl -u vulcan-refresh-agent`, `journalctl -t vulcan-idle` |

## Install or update (from the laptop)

```bash
deploy/vm/install.sh          # VM must be running; uses ssh host sap-vm-iap
```
Run it again after changing the loader, `backend/app/pipeline/` or `backend/config/planning.yaml` (the VM's view build
must match the dashboard). The previous loader is kept as `vulcan_sap_raw_to_bigquery.py.bak-<time>`.

## Everyday checks

```bash
ssh sap-vm-iap 'systemctl is-active vulcan-refresh-agent vulcan-idle-shutdown.timer; ls -t ~/refresh-logs | head -3'
ssh sap-vm-iap 'sudo DRY_RUN=1 /usr/local/bin/vulcan_idle_shutdown.sh'     # why the VM is (not) idle
bq query --use_legacy_sql=false 'SELECT * FROM vulcan_app.data_refresh ORDER BY requested_at DESC LIMIT 5'
```

## Test without a full pull

```bash
gcloud pubsub topics publish sap-refresh --message '{"requestedBy":"test","testTables":["TVM1T"]}'
```
The agent reads only those tables into files (`--no-bq`), rebuilds nothing and ends the row as `test-done`, which
never counts as a refresh. The dashboard never sends `testTables`.

## Trouble

- **Button says "The SAP machine did not start"**: check the VM in the console. The request stays in Pub/Sub for
  7 days and runs when the VM next starts.
- **A refresh failed**: open the newest `~/refresh-logs/refresh-*.log`. If a table failed, the dashboard kept its
  previous data. Retry from the button: a failed refresh has no cool-down.
- **VM never sleeps**: an SSH or VS Code session is still open (`DRY_RUN=1` above shows the reason).
- **Run by hand as before**: `python3 vulcan_sap_raw_to_bigquery.py` still works. Add `--build-views` to also rebuild
  the dashboard. If the agent is running a request at the same moment, the loader's lock stops the second run.
