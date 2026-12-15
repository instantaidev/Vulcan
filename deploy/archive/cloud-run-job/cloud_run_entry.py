#!/usr/bin/env python3
"""Cloud Run job `sap-raw-load` (CLOUD_RUN_MIGRATION.md): pull SAP into the raw dataset, then rebuild the dashboard views.

1. Overlap guard: an older unfinished execution of this job wins; this one exits at once (code 0, "SKIPPED:").
2. The loader, unchanged (`vulcan_sap_raw_to_bigquery.py`), with the arguments the execution was given.
3. The dashboard table/view build (`python -m app.pipeline.cli build`), only after a FULL pull that succeeded: a test run
   (--tables / --no-bq) or a failed pull leaves the published tables as they are.
`--views-only` skips SAP and only rebuilds the views. No secret is read or printed here (SAP_PASSWORD reaches the
loader through the environment, from Secret Manager).
"""
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.request

LOADER = "/app/vulcan_sap_raw_to_bigquery.py"
BACKEND = "/app/backend"


def _token():
    req = urllib.request.Request(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={"Metadata-Flavor": "Google"})
    return json.load(urllib.request.urlopen(req, timeout=10))["access_token"]


def _executions(project, region, job):
    base = f"https://run.googleapis.com/v2/projects/{project}/locations/{region}/jobs/{job}/executions"
    headers, out, page = {"Authorization": f"Bearer {_token()}"}, [], ""
    for _ in range(5):  # recent executions are enough
        url = base + "?pageSize=100" + (f"&pageToken={page}" if page else "")
        data = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20))
        out += data.get("executions", [])
        page = data.get("nextPageToken")
        if not page:
            break
    return out


def _ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def older_running(executions, me):
    """The unfinished execution created before `me`, if any (the oldest wins)."""
    mine = next((e for e in executions if e["name"].rsplit("/", 1)[-1] == me), None)
    if not mine:
        return None
    key = lambda e: (_ts(e["createTime"]), e["name"])
    older = sorted((e for e in executions if not e.get("completionTime") and e is not mine and key(e) < key(mine)), key=key)
    return older[0] if older else None


def guard():
    job, me = os.environ.get("CLOUD_RUN_JOB"), os.environ.get("CLOUD_RUN_EXECUTION")
    project, region = os.environ.get("GCP_PROJECT"), os.environ.get("CLOUD_RUN_REGION", "asia-south1")
    if not (job and me and project):
        return
    try:
        other = older_running(_executions(project, region, job), me)
    except Exception as e:  # never block the load because the check itself failed
        print(f"[WARN] overlap check failed, running anyway: {e}", flush=True)
        return
    if other:
        print(f"SKIPPED: execution {other['name'].rsplit('/', 1)[-1]} is still running (started {other['createTime']}). "
              "Nothing loaded.", flush=True)
        sys.exit(0)


def plan(args):
    """(loader args or None to skip SAP, rebuild views?)"""
    args = list(args)
    if "--views-only" in args:
        return None, True
    full = "--tables" not in args and "--no-bq" not in args
    return args, full


def rebuild_views():
    print("== Rebuilding the dashboard tables and views", flush=True)
    return subprocess.call([sys.executable, "-m", "app.pipeline.cli", "build"], cwd=BACKEND)


def main(argv=None):
    guard()
    loader_args, views = plan(sys.argv[1:] if argv is None else argv)
    if loader_args is not None:
        code = subprocess.call([sys.executable, LOADER, *loader_args])
        if code != 0:
            print(f"SAP pull finished with errors (exit {code}): the dashboard views were NOT rebuilt.", flush=True)
            sys.exit(code)
        if not views:
            print("Test run (--tables / --no-bq): the dashboard views were not rebuilt.", flush=True)
            sys.exit(0)
    sys.exit(rebuild_views())


if __name__ == "__main__":
    main()
