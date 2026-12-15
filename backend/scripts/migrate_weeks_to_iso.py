"""Convert stored planned weeks from financial-year weeks (W1 = the week of 1 April) to ISO calendar weeks.

    cd backend && ../.venv/bin/python scripts/migrate_weeks_to_iso.py [--source bigquery] --dry-run
    cd backend && ../.venv/bin/python scripts/migrate_weeks_to_iso.py [--source bigquery]

The app switched to ISO 8601 weeks on 26 Nov 2026. A week a planner picked keeps its dates: the old week is mapped to
the ISO week holding its middle day (start + 3 days), so "W35 FY26-27" (25 Nov - 1 Dec) becomes W48 2026.
Converts, for one data source, in BigQuery `BQ_APP_DATASET` (one transaction):
  - plan_line_state: planned_fy/planned_week and communicated_fy/communicated_week;
  - plan_line_audit: the "W35" values of planned_week / communicated_week entries, using the line's year then;
  - plan_baselines: planned_fy/planned_week.
It records the run in store_meta (key `weeks_iso`) and refuses to run twice. Simulated demo data is reseeded instead:
    python -m app.planning.cli reset-demo
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config  # noqa: E402  (loads backend/.env)

MARK = "weeks_iso"


def iso_of_fy_week(fy: int, week: int) -> tuple[int, int]:
    """The ISO (year, week) holding the middle day of an old financial-year week."""
    mid = date(fy, 4, 1) + timedelta(days=7 * (week - 1) + 3)
    iso = mid.isocalendar()
    return iso[0], iso[1]


def _wk(text):
    t = (text or "").strip()
    return int(t[1:]) if t[:1] in ("W", "w") and t[1:].isdigit() else None


def plan(client, ds: str, source: str) -> dict[str, list]:
    """The changes, without writing anything."""
    from google.cloud import bigquery
    cfg = bigquery.QueryJobConfig(maximum_bytes_billed=200_000_000,
                                  query_parameters=[bigquery.ScalarQueryParameter("s", "STRING", source)])
    q = lambda sql: [dict(r) for r in client.query(sql, job_config=cfg).result()]  # noqa: E731
    states = q(f"SELECT line_id, planned_fy, planned_week, communicated_fy, communicated_week FROM `{ds}.plan_line_state` "
               "WHERE source = @s AND (planned_week IS NOT NULL OR communicated_week IS NOT NULL)")
    audit = q(f"SELECT `id`, line_id, `at`, `field`, `old`, `new` FROM `{ds}.plan_line_audit` WHERE source = @s "
              "AND `field` IN ('planned_fy', 'planned_week', 'communicated_fy', 'communicated_week') ORDER BY `at`, `id`")
    base = q(f"SELECT month, line_id, planned_fy, planned_week FROM `{ds}.plan_baselines` WHERE source = @s")
    out = {"state": [], "audit": [], "baseline": []}
    for r in states:
        new = dict(r)
        if r["planned_week"] is not None and r["planned_fy"] is not None:
            new["planned_fy"], new["planned_week"] = iso_of_fy_week(r["planned_fy"], r["planned_week"])
        if r["communicated_week"] is not None and r["communicated_fy"] is not None:
            new["communicated_fy"], new["communicated_week"] = iso_of_fy_week(r["communicated_fy"], r["communicated_week"])
        out["state"].append((r, new))
    # audit week values need the FY they were entered in: the line's planned_fy / communicated_fy at that moment
    year: dict[tuple[str, str], int | None] = {}
    for e in audit:
        kind = "planned" if e["field"].startswith("planned") else "communicated"
        key = (e["line_id"], kind)
        if e["field"].endswith("_fy"):
            year[key] = int(e["new"]) if (e["new"] or "").isdigit() else None
            continue
        fy = year.get(key) or (int(e["at"][:4]) if int(e["at"][5:7]) >= 4 else int(e["at"][:4]) - 1)
        conv = {}
        for side in ("old", "new"):
            w = _wk(e[side])
            conv[side] = f"W{iso_of_fy_week(fy, w)[1]}" if w else e[side]
        if (conv["old"], conv["new"]) != (e["old"], e["new"]):
            out["audit"].append((e, conv))
    for b in base:
        y, w = iso_of_fy_week(b["planned_fy"], b["planned_week"])
        out["baseline"].append((b, (y, w)))
    return out


def apply(client, ds: str, source: str, changes: dict) -> None:
    from google.cloud import bigquery
    S, I = "STRING", "INT64"
    stmts, params = ["BEGIN TRANSACTION;"], [bigquery.ScalarQueryParameter("s", S, source)]
    for i, (old, new) in enumerate(changes["state"]):
        stmts.append(f"UPDATE `{ds}.plan_line_state` SET planned_fy = @pf{i}, planned_week = @pw{i}, communicated_fy = @cf{i}, "
                     f"communicated_week = @cw{i} WHERE source = @s AND line_id = @l{i};")
        params += [bigquery.ScalarQueryParameter(f"l{i}", S, old["line_id"]),
                   bigquery.ScalarQueryParameter(f"pf{i}", I, new["planned_fy"]), bigquery.ScalarQueryParameter(f"pw{i}", I, new["planned_week"]),
                   bigquery.ScalarQueryParameter(f"cf{i}", I, new["communicated_fy"]), bigquery.ScalarQueryParameter(f"cw{i}", I, new["communicated_week"])]
    for i, (e, conv) in enumerate(changes["audit"]):
        stmts.append(f"UPDATE `{ds}.plan_line_audit` SET `old` = @ao{i}, `new` = @an{i} WHERE source = @s AND `id` = @ai{i};")
        params += [bigquery.ScalarQueryParameter(f"ai{i}", S, str(e["id"])), bigquery.ScalarQueryParameter(f"ao{i}", S, conv["old"]),
                   bigquery.ScalarQueryParameter(f"an{i}", S, conv["new"])]
    for i, (b, (y, w)) in enumerate(changes["baseline"]):
        stmts.append(f"UPDATE `{ds}.plan_baselines` SET planned_fy = @by{i}, planned_week = @bw{i} "
                     f"WHERE source = @s AND month = @bm{i} AND line_id = @bl{i};")
        params += [bigquery.ScalarQueryParameter(f"bm{i}", S, b["month"]), bigquery.ScalarQueryParameter(f"bl{i}", S, b["line_id"]),
                   bigquery.ScalarQueryParameter(f"by{i}", I, y), bigquery.ScalarQueryParameter(f"bw{i}", I, w)]
    stmts.append(f"INSERT `{ds}.store_meta` (key, value, updated_at) VALUES (@mk, @mv, CURRENT_TIMESTAMP());")
    params += [bigquery.ScalarQueryParameter("mk", S, f"{MARK}:{source}"),
               bigquery.ScalarQueryParameter("mv", S, datetime.now(timezone.utc).isoformat())]
    stmts.append("COMMIT TRANSACTION;")
    client.query("\n".join(stmts), job_config=bigquery.QueryJobConfig(query_parameters=params,
                                                                      maximum_bytes_billed=500_000_000)).result()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default="bigquery")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    from google.cloud import bigquery
    import os
    dataset = os.getenv("BQ_APP_DATASET") or "vulcan_app"
    client = bigquery.Client(project=config.BQ_PROJECT, location=config.BQ_LOCATION)
    ds = f"{config.BQ_PROJECT}.{dataset}"
    done = list(client.query(f"SELECT value FROM `{ds}.store_meta` WHERE key = @k", job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("k", "STRING", f"{MARK}:{args.source}")])).result())
    if done:
        print(f"Already converted on {done[0]['value']}; nothing to do.")
        return 0
    changes = plan(client, ds, args.source)
    for old, new in changes["state"]:
        print(f"state  {old['line_id']}: planned {old['planned_fy']}/W{old['planned_week']} -> {new['planned_fy']}/W{new['planned_week']}"
              + (f", communicated W{old['communicated_week']} -> W{new['communicated_week']}" if old["communicated_week"] else ""))
    for e, conv in changes["audit"]:
        print(f"audit  {e['line_id']} {e['field']} at {e['at'][:16]}: {e['old']}->{e['new']}  becomes  {conv['old']}->{conv['new']}")
    print(f"baselines: {len(changes['baseline'])} rows")
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    apply(client, ds, args.source, changes)
    print(f"converted {len(changes['state'])} states, {len(changes['audit'])} audit entries, {len(changes['baseline'])} baseline rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
