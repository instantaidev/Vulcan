# VULCAN Sales Planning Dashboard

Sales planning, efficiency and delay tracking for **Vulcan Industrial Engineering (VIECL)**, built on the company's
**SAP ECC** sales data in **BigQuery**. Department planners plan order lines week by week and record delays; management
follows sales, the monthly frozen targets, efficiency and delays across departments.

```
SAP ECC (PRD, client 500) ──RFC_READ_TABLE over SOAP──▶ VM sap-loader (whitelisted IP)
                                                          │  nightly 10 PM IST + "Refresh from SAP" button
                                                          ▼
BigQuery: vulcan_sap_prd_raw ──view build──▶ _core (facts) ──▶ _mart (views the app reads)
                                                                     │
Browser ──HTTPS──▶ Cloud Run "sap-dashboard" (FastAPI + React) ◀─────┘
                        │ reads/writes app data: vulcan_app, vulcan_app_secure (users, plans, freezes, audit)
                        └ Cloud Scheduler 00:15 / 22:30 IST: freeze on the 28th, efficiency snapshot, month-opening stock
```

- **Data:** the SAP pull and the view build run on the VM ([deploy/vm-system/README.md](deploy/vm-system/README.md)). The app
  only reads the mart views and writes its own app datasets ([deploy/README.md](deploy/README.md)).
- **Freeze:** each month's plan is frozen automatically after 11:59 PM IST on the 28th of the month before; that is the target.
- **Efficiency:** (I − C + U) ÷ T for the month: invoiced (I) less what was invoiced from stock already ready before the
  month (C), plus stock made ready and not yet invoiced (U), over the frozen target (T). Screens, emails and PDFs use the same figure.
- **Login:** email + password with one-time-code reset (`AUTH_MODE=local`). Planners may sign in only from the office
  networks (`EMPLOYEE_IP_ALLOWLIST`); management from anywhere. Each role sees only its departments.

## Roles

| Role (persona) | Who | Sees |
|---|---|---|
| **department-planner** | Department planners; their departments come from the `department_member` table | Sales Summary, Planning Week update, Delay, Settings for **their departments only** (a planner with no department sees nothing) |
| **management** | Management | Sales Overview (sales plan, rolling plan, sales trend), Frozen Plan & Efficiency, Delays by Customer, Users & Departments, **Refresh from SAP** |
| department-admin, mmp-planner, gears-planner | Roles kept for setup and testing (no active users) | Planning pages of all / MMP / Gears departments |

`backend/config/personas.yaml` is the production role list (load it with `python -m app.auth.cli import-personas
config/personas.yaml`). The **SAP-sandbox demo roles** (Sales Manager, Finance Controller, Production Manager) and the
**voice assistant** come from an earlier prototype: they are **not part of the delivered product** (`personas.sandbox.yaml`
is used only by the automated tests and the laptop demo; `ASSISTANT_ENABLED` stays `false`).

## Setup (developer laptop)

Prerequisites: Python 3.12, Node 20.

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd frontend && npm install && cd ..
mkdir -p ~/.config/vulcan-sap-dashboard && chmod 700 ~/.config/vulcan-sap-dashboard
cp backend/.env.example ~/.config/vulcan-sap-dashboard/backend.env && chmod 600 ~/.config/vulcan-sap-dashboard/backend.env
```

> **Secrets stay outside the project (SEC-001).** The settings file is `~/.config/vulcan-sap-dashboard/backend.env`; the app
> reads it when there is no `backend/.env` (or set `VULCAN_ENV_FILE`). `issue-initial-passwords` writes `credential.md` to
> the same folder. Before copying or handing over the folder, run `deploy/check_handover.sh`: it fails if any credential
> or secret is in the tree. Hand credentials to people through a password manager, never as files.

### Start and stop

```bash
# safe local run: sample data, in-memory store, persona picker, no access to production
USE_MOCK=true DEFAULT_DATA_SOURCE=simulated APP_STORE=sqlite APP_ENV=local AUTH_MODE=demo \
  DIRECTORY_SYNC=off FREEZE_SCHEDULER=off ./start.sh
./start.sh --reload        # restart the backend when its code changes
./stop.sh                  # stops both
```

`./start.sh` starts the backend (:8000) and the UI (:5173) and waits until both respond. Logs: `.run/backend.log`,
`.run/frontend.log`. **Never run a local server against the production BigQuery project with `FREEZE_SCHEDULER` or
`DIRECTORY_SYNC` on**: it would freeze months or change users in production.

A missing `APP_ENV` means `production` and a missing `AUTH_MODE` means `local` (DEP-001), so development always says
`APP_ENV=local`. With `AUTH_MODE=local`, create users with `python -m app.auth.cli seed-demo` (from `backend/`); reset codes
are printed in `.run/backend.log` while `OTP_CHANNEL=console`.

### Settings

`backend/.env.example` lists every setting with a comment. The ones that matter most:

| Variable | Purpose |
|---|---|
| `APP_ENV` / `AUTH_MODE` | `local` + `demo` on a laptop; `production` + `local` on Cloud Run |
| `APP_STORE` | `bigquery` in production (required); `sqlite` = in-memory store for tests and the laptop demo |
| `BQ_PROJECT`, `BQ_LOCATION`, `BQ_RAW_DATASET`, `BQ_CORE_DATASET`, `BQ_MART_DATASET` | The warehouse |
| `DATA_SOURCES`, `DEFAULT_DATA_SOURCE` | `bigquery` in production; `simulated` for the laptop demo |
| `USE_MOCK` | `true` = built-in sample data only (offline) |
| `EMPLOYEE_IP_ALLOWLIST` | Office networks planners may sign in from |
| `SCHEDULER_INVOKER`, `SCHEDULER_AUDIENCE` | Who may call `/api/internal/scheduled-run` (Cloud Scheduler) |

## Login and password reset

Built locally in swappable modules (`backend/app/auth/`, ports and adapters). Nothing external is required to run it.

**Modes** (`backend/.env`)

| `AUTH_MODE` | Behaviour |
|---|---|
| `demo` | The persona picker and `X-Persona`. Development only: must be set explicitly, and never starts with `APP_ENV=production` |
| `local` | **Default.** Email + password, Employee/Management selector, Remember me, session cookie `sid` (HttpOnly, SameSite=Lax), `X-Persona` ignored |

`APP_ENV=production` refuses to start with `AUTH_MODE=demo`, a missing `AUTH_SECRET`, `OTP_CHANNEL=console` or
`EMAIL_SENDER=console`. **A missing `APP_ENV` counts as `production`** and a missing `AUTH_MODE` as `local`, so a setting
left out never opens the app; on Cloud Run anything but `APP_ENV=production` refuses to start (DEP-001). Development
sets `APP_ENV=local` in `backend/.env`.

**Screens:** Login, Forgot Password, Verify OTP, Create New Password, Password Updated (`/login`, `/forgot-password`,
`/forgot-password/verify`, `/reset-password`, `/password-updated`), built from the `Login Pages` designs. "Forgot Password ?"
opens its own screen and carries over the email typed on Login; the code is sent when "Send OTP" is pressed. New users have no password: an administrator creates them and they set one with Forgot Password.

**Reset flow:** 6-digit code (10 min, 5 attempts, resend after 30 s, 5 sends per hour) → one-time reset token (10 min) →
new password (12+ characters, not common, not containing the email name, not one of the last 5). A reset signs the
user out everywhere and does not sign them in.

**OTP delivery: `OTP_CHANNEL`**

| Value | What happens |
|---|---|
| `console` | The code is printed in the backend log (`.run/backend.log`). Local only |
| `email` | Sent through `EMAIL_SENDER`: `console` (printed) or `smtp` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `SMTP_FROM`; any provider that offers SMTP) |
| `whatsapp` | Not built yet: the backend refuses to start with a clear message |

**Administration** (run from `backend/`)

```bash
../.venv/bin/python -m app.auth.cli create-user --email a@b.com --name "A B" --persona sales-manager [--scope plants=1010] [--admin]
../.venv/bin/python -m app.auth.cli seed-demo | list-users | disable-user EMAIL | enable-user EMAIL | clear-lockout EMAIL
../.venv/bin/python -m app.auth.cli export-personas [FILE] | import-personas FILE
```

Personas are data: seeded from `backend/config/personas.yaml`, validated against the catalog in
`backend/app/personas_catalog.py`, editable by an admin through `GET /api/admin/personas` and
`PUT /api/admin/personas/{id}` (no UI yet). A user can carry their own scope (for example their plant).

**Environment variables** (all optional; see `backend/.env.example`): `AUTH_MODE`, `APP_ENV`, `AUTH_SECRET`,
`AUTH_DB_PATH`, `COOKIE_SECURE`, `TRUST_PROXY_HEADERS`, `OTP_CHANNEL`, `OTP_TTL_SECONDS`, `OTP_MAX_ATTEMPTS`,
`OTP_RESEND_SECONDS`, `OTP_MAX_SENDS_PER_HOUR`, `EMAIL_SENDER`, `SMTP_*`, `ADMIN_CONTACT_EMAIL`,
`SESSION_IDLE_SECONDS`, `SESSION_ABSOLUTE_SECONDS`, `REMEMBER_IDLE_SECONDS`, `REMEMBER_ABSOLUTE_SECONDS`,
`LOCKOUT_MAX_FAILURES`, `LOCKOUT_WINDOW_SECONDS`, `LOCKOUT_SECONDS`, `PASSWORD_MIN_LENGTH`, `DEMO_USER_PASSWORD`.

**Where an open client decision plugs in**

| Decision | Change |
|---|---|
| Email provider | SMTP variables, or one new `EmailSender` in `adapters/email_senders/` |
| WhatsApp | Implement `adapters/channels/whatsapp.py` (and a phone field, once the client allows storing numbers) |
| Google Cloud storage | Firestore adapters for the four repositories (`adapters/`, `container.py`); `tests/test_auth_repository_contract.py` checks them |
| Several server instances | A store-backed `RateLimiter` (today per process) |
| Company single sign-on | A new login method beside the password one in `login_service` |

**Still to be decided by the client:** email provider and sender domain (SPF/DKIM/DMARC); WhatsApp Business account,
number and template; whether mobile numbers may be stored; password versus company SSO; what Employee / Management
means; the Password Updated wording; whether to show Employee login before employee personas exist.

## Planning pages (Sales Overview, Sales Plan, Delays, Customer delays, Reports)

Built from the client's five designs (the `Sales overview page/`, `Sales Plan page/`, `Delays Dashboard page/`,
`Delays by customer page/` and `Reports Page/` folders stay untouched as the reference). Every persona now sees the
VULCAN shell (blurred plant photo, sidebar, top bar, financial year and month strip); the older Sales, Finance and
Production views sit inside it unchanged.

**Data source at login.** The demo persona picker shows a "Data source" toggle: *Simulated data* or *SAP connector*.
The real login screen has none (the design has none): it uses `DEFAULT_DATA_SOURCE`, or the source named in the address,
for example `http://localhost:5173/login?dataSource=sap` (ignored when that source is not enabled). The choice belongs to the session (cookie session in `AUTH_MODE=local`; the
`X-Data-Source` header in demo mode), so two people can use different sources at the same time.

| Setting (`backend/.env`) | Meaning |
|---|---|
| `DATA_SOURCES` | `simulated,sap` (default). Which sources may be chosen |
| `DEFAULT_DATA_SOURCE` | Preselected source. Must be one of `DATA_SOURCES`, or the server refuses to start |
| `USE_MOCK=true` | Locks the app to simulated data: `sap` is listed disabled with the reason. A missing `SAP_API_KEY` disables `sap` too |
| `DEMO_AS_OF` | "Today" for simulated sessions (default `2026-09-24`, the designs' W26). SAP sessions use the real date in India |

The top bar always shows the source: amber "Simulated data · as of 24 Sep 2026" or green "SAP Sync: 2 min ago".

**Simulated data.** Deterministic (same on every start): the rows of the five designs, about 1,300 generated lines for
FY 25-26 and FY 26-27, and pre-frozen plans for Apr 2025 to Sep 2026. At the default date the Sales Overview headline
numbers equal the design: quarter plans 10.80 / 15.16 / 12.25 / 7.73 Cr (FY 45.94 Cr), dispatched 10.79 and 10.98 Cr
(YTD 21.77 Cr, +12.4% on last year), efficiency 99% and 72%. Edits made in the demo are shared by everyone who uses it;
reset them with `python -m app.planning.cli reset-demo`.

**SAP sandbox connector (prototype, not in production).** The `sap` data source reads the public S/4HANA sandbox
(`API_SALES_ORDER_SRV`), which has none of the client's planning fields. Production uses only `bigquery`
(`DATA_SOURCES: "bigquery"`); the field mapping of the sandbox is in `backend/app/planning/sap_source.py`.

**Weeks and months.** The fiscal year runs 1 April to 31 March; week *n* starts on 1 April + 7(*n*-1) days (W26 = 23-29 Sep
2026, W53 holds the last day). A line's planned month is the month of its planned week's **start** date.

**What a planner can do** (personas with the `plan-edit` and `delay-edit` capabilities): change the planned week, status and
remarks on the Sales Plan; set delay reasons, remarks and "Mark as sent" on Delays. Edits save at once, are audited and use
an optimistic version: if a colleague changed the line first the row reloads with their value and says so. A line is
*locked* (week and status read-only) once dispatched or once its week has ended; reasons and remarks stay editable.

**Configuration: `backend/config/planning.yaml`** (validated at startup): divisions (MMP and GEARS), the SAP
division map, statuses and their colours, delay reasons and categories (customer clearance and missing customer data are
*not* counted as production delays), `delay_grace_weeks` (1), `dispatch_tag_label` (SL10) and `notify_emails`.

**The monthly freeze.** On the 28th the next month's plan is copied into a baseline; efficiency is judged against it and
later re-planning does not change it. Run it from `backend/`:

```bash
../.venv/bin/python -m app.planning.cli freeze-due          # freezes next month if today is the 28th or later
../.venv/bin/python -m app.planning.cli freeze --month 2026-10 [--force]
../.venv/bin/python -m app.planning.cli reset-demo
```

An admin can also `POST /api/planning/freeze`. Summaries go through the email sender (printed in the console while
`OTP_CHANNEL=console`). On Google Cloud, call `freeze-due` daily from Cloud Scheduler; it is idempotent.

**Department personas: the three sheets.** `mmp-planner` and `gears-planner` (employees, one division each) see exactly
the three sheets of the client's spreadsheet in the sidebar, with no groups: **Sales Summary** (the sheet's "Opening Sheet"), **Planning Week update**
(the Sales Plan page) and **Delay** (the Delays page). `department-admin` ("Admin", management, read-only planning) has the
capability `all-departments`: its sidebar lists every department (one group each: MMP and Gears) with the same
three sheets, and each page opens for one department (`?division=GEARS`). Only that capability gives the department view.
The demo admin user from `seed-demo` (`admin@example.com`) uses this persona.

The **Sales Summary** page follows the spreadsheet's "Opening Sheet" block for block (`GET /api/planning/opening`):
- monthly value from the current month to March
- quarterly sales Q1–Q4
- total sales till date and total pending sales for the year
- frozen target for the current and next month
- the number of delay orders, which opens the Delay sheet
- monthly efficiency with a month dropdown

Sales Overview, Reports and Customer delays still exist in the catalog for personas that list them.

The rolling window (Sales Overview) and the analysis window (Reports) start with the current month.

**Adding the client's own personas needs no code:**
1. Copy one entry in `backend/config/personas.yaml`.
2. Change `id`, `role`, `default_scope: {divisions: [GEARS]}` (a new department must first be added under `divisions` in `planning.yaml`) and `capabilities`.
3. Run `python -m app.auth.cli import-personas backend/config/personas.yaml`, or use `PUT /api/admin/personas/{id}`.

A user can also carry their own `divisions` scope.

**Deliberate differences from the designs**

| Design | Build | Why |
|---|---|---|
| "FY 27-26" | "FY 26-27" | Typo |
| "MPP", "Mining / Division 2 / 3", "ISS", "FAB" | MMP and Gears only; customers the designs list under ISS / FAB belong to Gears / MMP | Typo, placeholders, and the client has two departments |
| Muted text `#89939d`, `#9ca3af` on white | `#64748b` | Contrast (3:1 fails) |
| Month tabs highlight "Apr" | As-of month, kept in the URL (`fy`, `m`) | Placeholder |
| Employee Portal in the top bar | User menu (name, role, portal, source, Sign out) | Needed for sign-out and the source |
| (none) | Data source toggle on the demo persona picker; the real login uses `?dataSource=` | The brief; the new Login design has none |
| "Login as Employee / Management" | Removed: the audience comes from the account | Client request |
| Over View, Non-Conformity, Sales/Delays accordions | Three sheets per department | Client request |
| Sales Plan weeks W27-W30 under "Oct 26" | W28-W30 | With "month of the week's start" W27 (30 Sep) is September |
| Delay register planned dates that are not week ends | Planned week containing that date | "Late by" is computed, so a row can differ by a week |
| Dispatch dates of 25/26 Sep with a 24 Sep "today" | Clipped to 24 Sep | Cannot ship in the future |

**Numbers on the designs that cannot all be true** (so the pages compute them from the same data instead): the Rolling
Sales Plan grand total (39.66) is larger than the whole of Q3 (12.25); open delays are "04" on one page and "12" on another;
Reports shows Oct-Dec as 5.44 Cr; Deadlines risk is "12 issues" while the four rows listed total 2.40 Cr.

## Employee portal (MMP and Gears planners)

Users whose persona has audience `employee` get their own shell and four pages, built from `Vulcan Design Folder ( Employee )`:
Opening Sheet, Planning Week Update, Delay Report and Settings (`frontend/src/employee/`). Management users keep the VULCAN shell and
the pages described above, unchanged. The routes are the same (`/planning/sales-summary`, `/planning/sales-plan`, `/planning/delays`,
plus `/settings`); the audience picks the design.

- **Editing follows our data.** Planning Week Update edits planned week, release status and remarks; Delay Report edits the delay
  reason. Customer and Planned Month are drawn as in the design but are read-only.
- **Column filters and Excel.** Every column of the two tables has a filter (`col.<name>=value`, applied by the server across all rows)
  and "Export to Excel" downloads an `.xlsx` of the same rows (`?format=xlsx`, at most 20,000 rows).
- **Settings.** Live: name and designation, change password (through the OTP reset flow), the three notification switches (stored per
  user, no other effect yet), contact support and logout. Drawn but inactive: phone number (not stored: the client has not allowed it),
  Two-Factor Authentication and Active Sessions ("Coming soon").
- **After pulling this change** run `cd backend && ../.venv/bin/python -m app.auth.cli import-personas config/personas.yaml` once, so the
  stored employee personas get the new `settings` view, and restart. The database adds two nullable columns by itself.
- **New dependencies:** `@fontsource/poppins` (frontend), `openpyxl` (backend, Excel export), `reportlab` and `pypdf` from the report-email change.
- **Design conformance.** A script renders each page at 1440 px against the design's own numbers and diffs it with the design PNG
  (`pixelmatch`, threshold 0.3): Opening Sheet 1.4%, Planning Week Update 1.1%, Delay Report 1.6%, Settings 1.3% of pixels differ,
  mostly text anti-aliasing. The charts' plotted shapes are compared only for their frame, because the design draws them from
  placeholder numbers.

## BigQuery data (the client's SAP tables)

The client's SAP tables are loaded into BigQuery (project `glossy-grin-512906-a8`, location `asia-south1`). The app reads
them through a third data source, `bigquery`, next to `simulated` and `sap`. The simulated source stays as the demo fallback
(`/login?dataSource=simulated`).

**Layers** (names carry the environment, so QAS and production use the same code):

| Dataset (QAS) | Holds | Written by |
|---|---|---|
| `vulcan_sap_qas_raw` | SAP tables, every column text | the client's cron load (not this app) |
| `vulcan_sap_qas_core` | `fct_order_line`, `fct_billing_line`, `dim_department` | `app.pipeline.cli build` |
| `vulcan_sap_qas_mart` | views `v_order_lines`, `v_sales_daily`, table `refresh_log` | `app.pipeline.cli build` |

**Settings** (`backend/.env`, see `.env.example`): `BQ_PROJECT`, `BQ_LOCATION`, `BQ_RAW_DATASET`, `BQ_CORE_DATASET`,
`BQ_MART_DATASET`, `BQ_MAX_BYTES_BILLED` (default 5 GB for builds; the app itself reads with a 100 MB cap). To use it:
`DATA_SOURCES=simulated,sap,bigquery` and `DEFAULT_DATA_SOURCE=bigquery`. Rollback: `DEFAULT_DATA_SOURCE=simulated`, restart.

**Login to Google (developers):** `gcloud auth application-default login`. The code uses Application Default Credentials only.
Production uses workload identity, or `GOOGLE_APPLICATION_CREDENTIALS` pointing at a key kept outside the repository.

**Build** (from `backend/`): `python -m app.pipeline.cli build`. It creates the datasets, writes `dim_department` from
`config/planning.yaml`, builds both facts into `__staging` tables, runs the checks, and only then copies them over the published
tables, replaces the views and logs the run. Checks: keys unique, rows above zero and at least 50% of the published table, every
mapped department has lines. On a failed check it exits non-zero, names the check, records a failed run and leaves published data
untouched. The SQL is in `backend/app/pipeline/sql/` and uses `{raw}`, `{core}`, `{mart}` tokens only. A build reads about 1.7 GB.

**Reconcile:** `python -m app.pipeline.cli reconcile --orders "ZSO_Table Field.xlsx" --billing "ZSALESINFO_Table fields.xlsx"`
compares the published facts with the client's two reports (quantity, open quantity, delivery date, rupee value; bill totals) and
never prints customer names. QAS result: 60 of 60 order lines, 115 of 115 bills, release status 60 of 60.

**Adding a department** (for example Gears): add one entry under `department_map` in `config/planning.yaml`
(`{department: GEARS, mrp_controllers: [...], sap_divisions: [...]}`; entries must not overlap), run `build`, restart. No SQL or code change.
`sap_release_status_map` turns SAP's release status into the line's starting status (a planner's status wins), and
`sales_value_basis` (`total_basic` or `net`) picks which billing value the Sales figures add up; changing it needs a restart, not a rebuild.

**Freeze the first month:** `python -m app.planning.cli freeze --month 2026-11 --source bigquery --no-email` stores the baseline without
emailing anyone. Months that were never frozen show no efficiency.

**Behaviour:** the app reads `v_order_lines` and `v_sales_daily` once, then reloads only when a newer build is published (it checks
table metadata at most every 5 minutes, which costs nothing). If a refresh fails the last good data stays in use and the top bar keeps
the true "built" time; with nothing loaded yet, requests answer 502 with a readable message. Planning edits are stored under the
`bigquery` source and survive rebuilds.

**Going to production:** create the PRD datasets and run `build` and `reconcile` there. Create two service accounts: a *build* account
(BigQuery Data Viewer on raw, Data Editor on core and mart, Job User on the project) and an *app* account (Data Viewer on core and
mart, Job User on the project). Trigger `build` after the cron load finishes (for example a Cloud Scheduler job or a step at the end
of the load). The raw load mode (replace or append) is an open question: if it appends, the facts need a latest-row filter on `_loaded_at`.

**Interim assumptions the client has not confirmed:** MMP means MRP controller `MMP`; Sales means Total Basic Price; dispatch date
means the last billing date (until the delivery tables are loaded).

## Department members (who sees which department)

The client's people, their email and their department(s) live in **one BigQuery table**, `{BQ_APP_DATASET}.department_member`
(default dataset `vulcan_sap_qas_app`; the SAP build never touches it). The backend turns each email into a login and scopes it to
that person's departments. No password is stored in BigQuery.

| Setting (`backend/.env`) | Meaning |
|---|---|
| `BQ_APP_DATASET` | Dataset of the member table (default `vulcan_sap_qas_app`). |
| `DIRECTORY_SYNC` | `on` / `off`. Default: on when BigQuery is configured. Users are synced at startup and then when the table changes (checked every 5 minutes, metadata only). |
| `DIRECTORY_EMAILS_ENABLED` | Default `false`: freeze notices do **not** go to directory users (they are real client staff). Password-reset codes they ask for, and "email me this report", still work. |

Commands (run from `backend/`; sign in once with `gcloud auth application-default login`):

```
python -m app.directory.cli push --dry-run       # what the seed file would change; writes nothing
python -m app.directory.cli push                 # create dataset/table, merge config/department_members.yaml (idempotent)
python -m app.directory.cli push --deactivate-missing   # also set rows that are not in the file to inactive
python -m app.directory.cli list                 # every row; flags those the app will skip
python -m app.directory.cli check                # what the next sync would create / update / disable (changes nothing)
```

- **Adding a member later:** insert a row in BigQuery (email, display_name, department, role, active, updated_at, updated_by) or add a
  line to `config/department_members.yaml` and run `push`. Within 5 minutes the login exists, with no restart and no password.
  The department must be a `planning.yaml` division. A member in several departments has one row per department.
- **Removing:** set `active = false` (or delete the rows). The user is disabled and signed out, never deleted; an active row re-enables them.
- **Users the directory did not create** (demo users, the CLI admin) are never touched.
- **Persona:** `department-planner` (the three sheets and Settings), which *fails closed*: a planner with no departments sees nothing.
  On an existing database add it once (personas are only seeded into an empty database): either
  `python -m app.auth.cli import-personas config/personas.yaml` (this replaces the stored definition of every persona in the file, so
  it also discards any edits made through the admin API) or save just that one persona with the admin API.
- **Empty departments:** MPD and FDR have no SAP MRP controller code and BHT has no sales orders; their pages show the `data_note` of
  `planning.yaml` (or "No order lines for this department yet.") instead of an empty table.
- **Initial passwords for the demo:** `python -m app.auth.cli issue-initial-passwords` gives each enabled directory user without a
  password a random one and writes name, email, departments and password to `~/.config/vulcan-sap-dashboard/credential.md` (outside the project,
  mode 0600, never printed, never overwritten without `--force`). At handoff run `python -m app.auth.cli expire-initial-passwords`: it
  clears only the passwords it issued, ends those sessions and deletes the file; each member then uses **Forgot password**. Passwords
  members chose themselves are kept.
- **Rollback:** `DIRECTORY_SYNC=off`; the synced users stay but stop changing (`disable-user` removes one).

## Voice assistant (not in use)

A Gemini Live voice assistant from the earlier prototype is still in the code (`backend/app/live.py`,
`frontend/src/live/`, `frontend/src/agent/`) but is **off** (`ASSISTANT_ENABLED=false`) and is not part of the delivered
product: no button appears, no Gemini code is loaded and no data leaves for Gemini.

## Backend endpoints

All except health, personas, `auth/*` and `live/status` need a session (or, in demo mode, the `X-Persona` header).

| Endpoint | Returns |
|---|---|
| `GET /api/health` | Data mode (`bigquery` in production, `simulated` on a laptop) |
| `GET /api/personas` | Public persona cards for the login page |
| `GET /api/me` | Logged-in persona: views, allowed tools, scope |
| `GET /api/dashboard?view=<id>` | KPIs and chart data for a dashboard view |
| `POST /api/query/{sales-plan,…}` | Filtered, sorted rows within the caller's departments. Body: `{filters, top, orderBy}` |
| `GET /api/kpi?name=<kpi>&filters=<json>` | One KPI value |
| `GET /api/records/{order,billing-document,production-order}/{id}` | One record (404 outside scope) |
| `GET/POST /api/planning/*` | The planning pages (lines, opening, overview, frozen plan, delays, Refresh from SAP, Excel/PDF/email) |
| `POST /api/internal/scheduled-run` | Freeze / efficiency snapshot / month-opening stock; Cloud Scheduler only (Google-signed token) |
| `GET /api/management/members` … | Users & Departments (management) |

Filters are `{field, op, value}` with `op` in `eq ne gt ge lt le contains between`. Interactive docs:
http://localhost:8000/docs

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q tests   # about 1,000 tests; never touch BigQuery or SAP
cd frontend && npx vitest run                         # about 400 tests
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| A planner sees "Planning pages are available only from the Vulcan office network" | Their public IP is not in `EMPLOYEE_IP_ALLOWLIST` (deploy settings); add the office or the person's network and redeploy |
| A planner sees no lines | They have no department in `department_member`, or the department has no open lines |
| The data is a day old | Check the nightly pull on the VM: `journalctl -u vulcan-sap-pull -n 100` ([deploy/vm-system/README.md](deploy/vm-system/README.md)) |
| "Refresh from SAP" says the machine did not start | The VM could not be started; start it in the console and click again (the request waits up to 7 days) |
| A month is not frozen on the 29th | Check the Cloud Scheduler job `vulcan-scheduled-0015` runs; it calls `/api/internal/scheduled-run` |
| The app does not start on Cloud Run | The startup safety checks name the setting at fault (for example `APP_STORE=sqlite` or a missing secret) |

## Deploy

| What | Where |
|---|---|
| Dashboard (Cloud Run, one container, app data in BigQuery) | [deploy/README.md](deploy/README.md): `deploy/setup.sh`, `deploy/deploy.sh`, rollback, restore |
| SAP pull on the VM (system service, nightly 10 PM IST, Refresh button) | [deploy/vm-system/README.md](deploy/vm-system/README.md) |
| Scheduled work (freeze on the 28th, efficiency snapshot, month-opening stock) | Cloud Scheduler 00:15 and 22:30 IST calling `/api/internal/scheduled-run` |
| Moving the app data between projects | `deploy/migrate/copy_app_data.py` (verifies every table) |
| Before any handover | `deploy/check_handover.sh` (no secrets in the tree) |

Developers install `backend/requirements-dev.txt`; the image installs `backend/requirements.txt` (runtime only).
