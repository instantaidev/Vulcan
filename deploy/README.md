# Deploying VULCAN to Cloud Run

One container serves the React app and the API. Images live in Artifact Registry. **All app data is in BigQuery**
(`vulcan_app`, `vulcan_app_secure`): users, roles, departments, planner edits, freezes, efficiency inputs and audit. The
container keeps no state, so it can be replaced at any time. The service scales to zero and never runs more than one
instance. (SQLite exists only as the in-memory store of the automated tests and the laptop demo; production refuses it.)

| File | Purpose |
|---|---|
| `../Dockerfile`, `../.dockerignore` | Multi-stage image; the whitelist `.dockerignore` keeps secrets and client files out |
| `cloudrun.env.example.yaml` | Non-secret settings. Copy to `cloudrun.env.yaml` (git-ignored) |
| `setup.sh` | One-time GCP setup (safe to re-run) |
| `deploy.sh` | Test, build in Cloud Build, deploy |

## Prerequisites

- `gcloud` and `bq` installed, and `gcloud auth login` done.
- Your account needs, on the project: Owner, or Cloud Run Admin, Artifact Registry Admin, Cloud Build Editor,
  Service Account Admin, Secret Manager Admin, Storage Admin, Project IAM Admin and BigQuery Admin.
- Node and a Python virtualenv with `backend/requirements-dev.txt` (the deploy runs the tests first).
- If Cloud Build fails with a permission error on a new project, grant the build's service account
  (`gcloud builds submit` names it in the error) the Artifact Registry Writer and Storage Object Viewer roles.

## First-time setup

```bash
gcloud config set project <project>      # the BigQuery project is the default choice
deploy/setup.sh                          # or: deploy/setup.sh --project <project> --region asia-south1
```

It enables the APIs and creates: the `vulcan` Artifact Registry repository, the `vulcan-dashboard` service account,
the app datasets, and the secrets. `AUTH_SECRET` is generated. `SMTP_PASSWORD`, `GEMINI_API_KEY` and `SAP_API_KEY` are asked
for with a hidden prompt; press Enter to skip one. Nothing is printed and `backend/.env` is never read.

The service account gets: BigQuery Job User on the project, BigQuery Data Viewer on the core, mart and app datasets
only (never raw), and Secret Accessor on each secret. If a dataset does
not exist yet, setup says so; re-run it after the warehouse build.

Then configure the service:

```bash
cp deploy/cloudrun.env.example.yaml deploy/cloudrun.env.yaml
# edit it: BQ_PROJECT, SMTP_*, ADMIN_CONTACT_EMAIL, SCHEDULER_*, ...
```

`deploy.sh` refuses to run while a `<placeholder>` is left, or if a secret key (`AUTH_SECRET`, `SMTP_PASSWORD`,
`GEMINI_API_KEY`, `SAP_API_KEY`, `DEMO_USER_PASSWORD`) appears in the file.

## The FRONTEND_ORIGIN two-step

The service URL is only known after the first deploy, and sign-in checks the request origin against
`FRONTEND_ORIGIN`.

1. Set `FRONTEND_ORIGIN` to any `https://` value and run `deploy/deploy.sh`. The script prints the service URL.
2. Put that URL in `FRONTEND_ORIGIN` and run `deploy/deploy.sh` again. The script reminds you if it does not match.

## Deploying

One settings file per project (git-ignored): `deploy/cloudrun.env.yaml` for the original project,
`deploy/cloudrun.env.viecl-sap-dashboard.yaml` for the client's. `deploy.sh` refuses a file whose `BQ_PROJECT` is not the
target project:

```bash
deploy/deploy.sh --project viecl-sap-dashboard --env-file deploy/cloudrun.env.viecl-sap-dashboard.yaml
deploy/setup_refresh_chain.sh --project viecl-sap-dashboard --service-url https://sap-dashboard-188729131953.asia-south1.run.app
```

```bash
deploy/deploy.sh                 # tests, Cloud Build, deploy, health check
deploy/deploy.sh --skip-tests    # only if you have just run them
deploy/deploy.sh --tag v12       # image tag; default is the git commit, or a timestamp
```

Images are tagged `asia-south1-docker.pkg.dev/<project>/vulcan/sap-dashboard:<tag>`, never only `latest`.

### Safe rollout

```bash
deploy/deploy.sh --no-traffic
```

The new revision is deployed under its own test URL (printed, with a health check) and receives no traffic.
Log in there, then move traffic with the command the script prints.

Keep the deploy-overlap risk in mind: the new revision's startup check starts one instance, which restores the
database and begins replicating while an older instance may still be awake (an instance lingers for up to about
15 minutes after its last request). Two writers to one replica can lose the last few seconds of edits. Deploy at a
quiet time, and wait out the idle period first if edits matter.

### Rollback

```bash
gcloud run services update-traffic sap-dashboard --region asia-south1 --to-revisions=<previous-revision>=100
```

List revisions with `gcloud run revisions list --service sap-dashboard --region asia-south1`. The database is not
touched by a rollback.

## App data in BigQuery

| Dataset | Holds | Who can read it |
|---|---|---|
| `vulcan_app` | users (no hashes), personas, `department_member`, audit, codes, planner state, freezes, baselines, efficiency inputs | the service account; give analysts access here |
| `vulcan_app_secure` | `user_secrets` (password hashes, session version), `password_history` | the service account and project owners only |

Sessions are signed cookies (nothing stored). Roles (personas) are read from BigQuery; `config/personas.yaml` is only the
seed: load or update it with `python -m app.auth.cli import-personas config/personas.yaml`. If no valid role can be read at
startup, sign-in answers 503 rather than guessing. To move the app data to another project, use
`deploy/migrate/copy_app_data.py` (it verifies every table after copying).

## Manual "Refresh from SAP" and the nightly pull (9 Dec 2026)

The VM `sap-test` (the one machine SAP accepts, IP 34.100.159.10) pulls SAP and rebuilds the dashboard views. It wakes
at 9:50 PM IST, pulls at 10 PM, and stops itself after an idle hour. The management **Refresh from SAP** button
publishes a request to Pub/Sub and starts the VM if it sleeps. Setup, operation and troubleshooting:
[`deploy/vm/README.md`](vm/README.md).

## Logs

```bash
gcloud run services logs read sap-dashboard --region asia-south1 --limit 100
```

A revision that fails its checks (for example `AUTH_MODE=demo` or no `AUTH_SECRET`) never receives traffic; the
reason is in these logs.

## Restore

The app datasets keep 7 days of BigQuery time travel. To look at a table as it was, or copy it back:

```sql
SELECT * FROM `<project>.vulcan_app.plan_line_state` FOR SYSTEM_TIME AS OF TIMESTAMP('2026-12-09 09:30:00+05:30');
CREATE OR REPLACE TABLE `<project>.vulcan_app.plan_line_state_restored` AS
  SELECT * FROM `<project>.vulcan_app.plan_line_state` FOR SYSTEM_TIME AS OF TIMESTAMP('2026-12-09 09:30:00+05:30');
```

Check the restored copy, then swap it in during a quiet moment. Scheduled backups beyond 7 days are not set up yet
(review finding REC-001).

## Users and one-off admin commands

- **Members** come from the BigQuery `department_member` table. The directory sync creates them at start and every
  5 minutes while the service is awake, so a new member appears at the next visit.
- **Passwords:** members set their own with **Forgot password** (the code is emailed). Nothing is sent to staff until
  you decide to run the handoff.
- **`python -m app.auth.cli ...` commands** (for example `issue-initial-passwords`) run from a laptop against BigQuery
  (`APP_STORE=bigquery` in the settings file). They write `credential.md` to `~/.config/vulcan-sap-dashboard/`, never into
  the project. Prefer Forgot password.

## Costs and cold starts

Nothing is billed while the service is idle, apart from small Cloud Storage and Artifact Registry charges. The first
visit after an idle period waits about 5–10 seconds for the container to start and restore the database. If that is
too slow, set `--min-instances=1` for business hours, or move the app to a small always-on VM (a separate change).
