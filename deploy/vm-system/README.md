# SAP loader on the client VM (viecl-sap-dashboard / sap-loader)

The VM `sap-loader` (asia-south1-a) is the only machine SAP accepts: its static IP **35.200.203.137** is whitelisted by
VIECL SAP Basis. The loader runs as a **system service** under the system user `vulcan`, so it does not depend on any
person's account (review finding DEP-008).

| What | Where |
|---|---|
| Code (read-only for the job) | `/opt/vulcan/` (loader, `dashboard_build/` view build, `.venv/`) |
| Run script | `/opt/vulcan/bin/sap-pull` (reads the SAP password from Secret Manager at run time) |
| Settings, no secrets | `/etc/vulcan/vulcan.env` |
| SAP password | Secret Manager `viecl-sap-dashboard/sap-password` (only the VM's service account can read it) |
| Work folder | `/var/lib/vulcan/` |
| Refresh agent | `vulcan-refresh-agent.service`: listens on Pub/Sub `sap-refresh-vm`; runs the pull for the dashboard's **Refresh from SAP** button and the nightly request, and writes their status to `vulcan_app.data_refresh` |
| Nightly pull | `vulcan-nightly-request.timer` publishes the request at **10:00 PM IST**; the VM starts itself at **9:50 PM** (instance schedule `sap-vm-wake-2150`) |
| Sleep | `vulcan-idle-shutdown.timer` stops the VM after **60 minutes** with no SSH connection and no pull |
| A pull by hand | `vulcan-sap-pull.service` (no status on the dashboard) |
| Cloud setup (topic, schedule, permissions) | `deploy/setup_refresh_chain.sh --project viecl-sap-dashboard` (safe to re-run) |

## Access

Sign in with your VIECL Google account (OS Login, through IAP; no SSH keys or Linux accounts to manage):
```bash
gcloud compute ssh sap-loader --project viecl-sap-dashboard --zone asia-south1-a --tunnel-through-iap
```
`sudo` needs the IAM role **Compute OS Admin Login** (project owners have it). Removing a person's Google access removes
their VM access; the job keeps running.

## Start, stop, check

```bash
sudo -u vulcan /opt/vulcan/bin/request-refresh "Your name"   # ask for a pull like the dashboard button (status shows on the dashboard)
sudo systemctl start vulcan-sap-pull        # or run a full pull directly (about 10 min)
sudo systemctl stop vulcan-sap-pull         # stop a running pull (no partial tables: each table is replaced whole)
systemctl status vulcan-sap-pull            # running / last result
journalctl -u vulcan-sap-pull -n 100        # the log
systemctl status vulcan-refresh-agent       # the agent; journalctl -u vulcan-refresh-agent for its log
ls -t /var/lib/vulcan/refresh-logs | head    # one log per requested pull
sudo systemctl disable --now vulcan-nightly-request.timer   # stop the nightly pull (enable --now to restore)
sudo DRY_RUN=1 /usr/local/bin/vulcan_idle_shutdown.sh       # why the VM is (not) going to sleep
gcloud pubsub topics publish sap-refresh --project viecl-sap-dashboard --message '{"requestedBy":"test","testTables":["TVM1T"]}'   # test, nothing written
sudo -u vulcan /opt/vulcan/bin/sap-pull --tables TVM1T --no-bq   # small test, nothing written
```

## Install or update (from a laptop with gcloud)

```bash
deploy/vm-system/install.sh
```
Run again after changing the loader, `backend/app/pipeline/` or `backend/config/planning.yaml`.

## Change the SAP password

```bash
read -rsp "SAP password: " P; echo; printf '%s' "$P" | gcloud secrets versions add sap-password --project viecl-sap-dashboard --data-file=-; unset P
```
The next run uses it; nothing on the VM changes.
