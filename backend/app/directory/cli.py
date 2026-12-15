"""python -m app.directory.cli push [--file F] [--dry-run] [--deactivate-missing] | list | check   (run from backend/)

  push    create the dataset and table if missing, then merge the seed file (config/department_members.yaml) into
          the table on (email, department). Idempotent. Rows only in BigQuery are kept unless --deactivate-missing.
  list    every row of the table, flagging the ones the app will skip.
  check   what the next sync would do to the app's users (create, update, disable, re-enable). Changes nothing.

Exit codes: 0 ok, 1 BigQuery or credentials problem, 2 settings or usage problem. Passwords are not part of this table.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

from .. import config  # noqa: F401  (loads backend/.env)
from ..planning.config import get as planning_config
from ..pipeline.cli import AUTH_HINT
from . import seed as seed_mod
from .models import problem
from .repository import BigQueryDirectory, make_client
from .settings import DirectorySettings, DirectorySettingsError
from .sync import plan_sync


def _explain(exc: Exception) -> str:
    text = str(exc)
    if type(exc).__name__ in ("DefaultCredentialsError", "RefreshError") or "credentials" in text.lower():
        return AUTH_HINT
    return text


def _repo(repo=None):
    if repo is not None:
        return repo
    return BigQueryDirectory(make_client(s := DirectorySettings.from_env(os.environ)), s)


def cmd_push(args, repo=None, out=print, now: datetime | None = None) -> int:
    try:
        seed_rows = seed_mod.load_seed(args.file)
    except seed_mod.SeedError as exc:
        print(f"push: {exc}", file=sys.stderr)
        return 2
    valid = planning_config().division_ids()
    try:
        repo = _repo(repo)
        if not args.dry_run:
            repo.ensure_table()
            existing = repo.rows()
        else:
            existing = _existing_or_empty(repo)
        plan = seed_mod.plan_push(existing, seed_rows, valid, now or datetime.now(timezone.utc),
                                  deactivate_missing=args.deactivate_missing)
        for row, why in plan.invalid:
            out(f"  skipped   {row.email or '?'} {row.department or '?'}: {why}")
        for label, rows in (("insert", plan.inserts), ("update", plan.updates), ("deactivate", plan.deactivations)):
            for r in rows:
                out(f"  {label:<10}{r.email}  {r.department}  {r.display_name}")
        if not args.dry_run and plan.changed:
            repo.upsert(plan.writes)
    except DirectorySettingsError as exc:
        print(f"push: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"push FAILED: {_explain(exc)}", file=sys.stderr)
        return 1
    verb = "would be" if args.dry_run else ""
    out(f"push {'dry run ' if args.dry_run else ''}ok: {len(plan.inserts)} inserted, {len(plan.updates)} updated, "
        f"{len(plan.deactivations)} deactivated, {plan.unchanged} unchanged"
        + (f", {len(plan.invalid)} skipped" if plan.invalid else "") + (f". Nothing {verb} written." if args.dry_run else "."))
    return 0


def _existing_or_empty(repo):
    """A dry run must not create anything: a missing table reads as empty."""
    if repo.modified_at() is None:
        return []
    return repo.rows()


def cmd_list(args, repo=None, out=print) -> int:
    valid = planning_config().division_ids()
    try:
        rows = _repo(repo).rows()
    except DirectorySettingsError as exc:
        print(f"list: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"list FAILED: {_explain(exc)}", file=sys.stderr)
        return 1
    for r in rows:
        n = r.normalised()
        why = problem(n, valid)
        flag = f"skipped: {why}" if why else ("" if n.active else "inactive")
        out(f"{n.email:<34} {n.department:<5} {n.role:<8} {n.display_name:<18} {flag}")
    skipped = sum(1 for r in rows if problem(r.normalised(), valid))
    out(f"{len(rows)} rows, {skipped} skipped.")
    return 0


def cmd_check(args, repo=None, container=None, out=print) -> int:
    from ..auth.container import current_container
    valid = planning_config().division_ids()
    try:
        rows = _repo(repo).rows()
    except DirectorySettingsError as exc:
        print(f"check: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"check FAILED: {_explain(exc)}", file=sys.stderr)
        return 1
    c = container or current_container()
    actions = plan_sync(rows, c.store.users.list(), valid)
    for a in actions:
        out(f"  {a.describe()}")
    counts = {k: sum(1 for a in actions if a.kind == k) for k in ("create", "update", "disable", "enable", "skip")}
    out(f"check: {counts['create']} to create, {counts['update']} to update, {counts['disable']} to disable, "
        f"{counts['enable']} to re-enable, {counts['skip']} skipped. Nothing was changed.")
    return 0


def run(argv: list[str], repo=None, container=None, out=print) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.directory.cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("push")
    p.add_argument("--file", default=str(seed_mod.SEED_FILE))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--deactivate-missing", action="store_true")
    sub.add_parser("list")
    sub.add_parser("check")
    args = parser.parse_args(argv)
    if args.cmd == "push":
        return cmd_push(args, repo, out)
    if args.cmd == "list":
        return cmd_list(args, repo, out)
    return cmd_check(args, repo, container, out)


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
