"""python -m app.pipeline.cli build [--dry-run] | summary | reconcile"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from .. import config  # noqa: F401  (loads backend/.env)
from ..planning import config as planning_config
from . import build as build_mod
from .settings import PipelineSettings, SettingsError
from .warehouse import BigQueryWarehouse, make_client

AUTH_HINT = ("Google credentials are missing or expired. Run: gcloud auth application-default login "
             "(then run this again).")


def _warehouse(settings: PipelineSettings):
    return BigQueryWarehouse(make_client(settings), settings)


def _settings(command: str):
    try:
        return PipelineSettings.from_env(os.environ)
    except SettingsError as exc:
        print(f"{command}: {exc}", file=sys.stderr)
        return None


def _explain(exc: Exception) -> str:
    text = str(exc)
    if type(exc).__name__ in ("DefaultCredentialsError", "RefreshError") or "credentials" in text.lower():
        return AUTH_HINT
    return text


def cmd_build(args, wh=None) -> int:
    settings = _settings("build")
    if settings is None:
        return 2
    cfg = planning_config.get()
    try:
        wh = wh or _warehouse(settings)
        if getattr(args, "dry_run", False):
            steps = build_mod.dry_run(wh, settings, cfg)
            for name, n in steps:
                print(f"  ok  {name:<32} would read {n / 1e9:.2f} GB")
            print(f"dry run ok: {len(steps)} statements valid, about {sum(n for _, n in steps) / 1e9:.2f} GB per build. "
                  "Nothing was changed.")
            return 0
        result = build_mod.build(wh, settings, cfg, allow_shrink=getattr(args, "allow_shrink", False))
    except Exception as exc:
        check = getattr(exc, "check", None)
        what = "dry run FAILED" if getattr(args, "dry_run", False) else f"build FAILED{f' at check «{check}»' if check else ''}"
        print(f"{what}: {_explain(exc)}. Published data is unchanged.", file=sys.stderr)
        return 1
    print(f"build ok (run {result.run_id}): {result.order_rows} order lines, {result.billing_rows} billing lines.")
    if result.empty_departments:
        print(f"note: no order lines for {', '.join(result.empty_departments)} (check their MRP controller codes).")
    return 0


def cmd_summary(args, wh=None) -> int:
    settings = _settings("summary")
    if settings is None:
        return 2
    mapped = [r.department for r in planning_config.get().department_map]
    try:
        wh = wh or _warehouse(settings)
        rows = {r["department"]: r for r in wh.query(build_mod.summary_sql(settings))}
    except Exception as exc:
        print(f"summary FAILED: {_explain(exc)}", file=sys.stderr)
        return 1
    print(f"{'Department':<12}{'Lines':>8}{'Open':>8}{'Open value (Cr)':>18}")
    for dept in mapped:
        r = rows.get(dept)
        if r:
            print(f"{dept:<12}{r['lines']:>8}{r['open_lines']:>8}{(r['open_value_cr'] or 0):>18.2f}")
        else:
            print(f"{dept:<12}{'-':>8}{'-':>8}{'no lines':>18}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.pipeline.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    bld = sub.add_parser("build", help="Build core tables and dashboard views, publishing only if the checks pass.")
    bld.add_argument("--dry-run", action="store_true", help="Validate every statement and show its cost; change nothing.")
    bld.add_argument("--allow-shrink", action="store_true",
                     help="Publish even if a fact has under half the published rows (once, after changing what it holds).")
    sub.add_parser("summary", help="Lines per department in the dashboard view.")
    rec = sub.add_parser("reconcile", help="Compare the published facts with the client's two report files.")
    rec.add_argument("--orders", required=True)
    rec.add_argument("--billing", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.command == "build":
        return cmd_build(args)
    if args.command == "summary":
        return cmd_summary(args)
    from . import reconcile
    return reconcile.cmd_reconcile(args)


if __name__ == "__main__":
    sys.exit(main())
