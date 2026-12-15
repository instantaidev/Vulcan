#!/usr/bin/env python3
"""
Vulcan SAP -> BigQuery: production order tables (sheet "FAB SERVICE", 14 Dec 2026).

Companion of vulcan_sap_raw_to_bigquery.py and needs that file in the same folder: the SAP access, key ranges,
column groups, retries and BigQuery rules are that script's own code, so both always read SAP the same way.
Same standards: values stored as SAP returns them (text), the three load columns (_sap_system, _sap_client,
_loaded_at), and a table is only replaced once its full extract succeeded.

What is different here:
  * Only the fields named in the sheet are read (plus each table's key fields), not every column.
  * JEST goes to `jest_production`. The table `jest` belongs to the dashboard (sales order items) and is never touched.
  * The load log is `etl_load_log_production`, so the dashboard's refresh progress (etl_load_log) is not disturbed.
  * Every table logs its start, finish and time taken, split into SAP and BigQuery time.

Run on the whitelisted VM (same SAP_PASSWORD and settings as the other script):
  python3 vulcan_sap_production_to_bigquery.py --check              only compare the field lists with SAP; loads nothing
  python3 vulcan_sap_production_to_bigquery.py --tables CRHD TJ02T  only some tables
  python3 vulcan_sap_production_to_bigquery.py --no-bq              extract to files only (test)
  python3 vulcan_sap_production_to_bigquery.py                      all tables in TABLES

Both scripts share one lock, so SAP never serves two pulls at once. The nightly dashboard pull (10 PM IST) does not
run while this one is busy: start it early enough.
"""

import argparse
import datetime as dt
import fcntl
import getpass
import os
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

try:
    import vulcan_sap_raw_to_bigquery as base
except ModuleNotFoundError as e:
    if e.name != "vulcan_sap_raw_to_bigquery":
        raise
    sys.exit("vulcan_sap_raw_to_bigquery.py must be in the same folder as this script.")

from vulcan_sap_raw_to_bigquery import log

# ============================== Settings ==============================
LOG_TABLE = "etl_load_log_production"         # one row per table per run

# SAP table -> fields from the sheet (Sheet1, plus the important fields of Sheet2). Key fields are always added.
# None = every field (the sheet names the table without fields). A field SAP does not have in the table is reported
# and left out; the rest of the table still loads.
TABLES = {
    # Production order header: general data. OBJNR links to JEST.
    "AUFK": "AUFNR AUART AUTYP ERNAM ERDAT AENAM KDAUF KDPOS OBJNR",
    # Production order header: PP data. AUFPL links to AFVC.
    "AFKO": """AUFNR FTRMS GLTRS GSTRS GSTRI AUFPL GETRI GLTRI RSNUM GAMNG GMEIN PLNBEZ STLNR STLST DISPO FEVOR APRIO
               RGEKZ RUECK IGMNG GLUZS GSUZS ARSNR ARSPS MAUFNR ABARB RMANR POSNR_RMA POSNV_RMA GSTRP GLTRP""",
    # Production order item (in the sheet as AFPO / AFPOD)
    "AFPO": """AUFNR POSNR PLNUM KDAUF KDPOS KDEIN PSMNG WEMNG IAMNG AMEIN MEINS MATNR TPAUF LTRMI WEPOS WEBAZ ELIKZ
               VERID SERNR DAUTY DAUAT DGLTP DGLTS SOBKZ KZVBR WEWRT WEUNB WEMPF ARSPS KRSPS GSBTR KZBWS XLOEK OBJTYPE
               BERID PWERK""",
    # Operations: the sheet's AFVC fields, then its AFVGD fields (AFVGD is the screen version of AFVC)
    "AFVC": """AUFPL PLNNR VORNR STEUS ARBID LTXA1 LAR01 APLZL OBJNR PREIS PEINH WAERS SAKTO EKGRP MATKL RUECK BEDID
               CHGNR
               VPLFL LIFNR PRZNT LARNT RMZHL BANFN BNFPO EBELN EBELP WEMPF LOEKZ VSTTXT FLG_RCK FLG_OFF FLG_FRE
               FLG_LOE FLG_FRD FLG_AWE AUFNRD WEMNG_OPR WEMEH_OPR FLG_DL IDENT""",
    "AFVV": "AUFPL APLZL VGW01 VGW02 ISMNW",                  # operation quantities and dates
    "AFRU": "AUFNR VORNR BUDAT GMNGA XMNGA",                  # confirmations
    "RESB": "AUFNR MATNR BDMNG ENMNG BDTER",                  # components / material requirements
    "CRHD": "OBJID BEGDA ENDDA AEDAT_GRND AENAM_VORA ARBPL VERAN STEUS KAPID HROID",  # work centers (AFVC-ARBID)
    "JEST": "OBJNR STAT INACT CHGNR",                         # current statuses of orders and operations
    "JCDS": None,                                             # status change history of every SAP object
    "TJ02T": None,                                            # system status texts
}
# In the sheet but not read here:
#   COAFPOINF  order/customer information shown on a screen; its data is in VBAK, VBAP, VBEP and KNA1 (loaded by the
#              other script), joined on AFPO-KDAUF + KDPOS
#   TJ30T      loaded in full by the other script
#   AFAB       the sheet itself says it is not a production order table
SCREEN_STRUCTURES = ["AFPOD", "AFVGD", "COAFPOINF"]           # --check asks SAP to confirm they hold no data

# Only the production rows of JEST: OR = order, OV = operation of an order. The whole table has 48M rows on PRD.
# JCDS is read in full (14 Dec 2026): SAP keeps status history for one production order only, so its other rows matter.
# Inactive statuses are kept, because the sheet asks for INACT: current statuses are the rows where inact is empty.
ORDER_OBJECTS = "OBJNR LIKE 'OR%' OR OBJNR LIKE 'OV%'"
TABLE_FILTERS = {"JEST": ORDER_OBJECTS}

TARGET_NAMES = {"JEST": "jest_production"}                    # BigQuery name where it is not the SAP name
# ======================================================================

_times = {}     # table -> (seconds reading SAP, seconds loading BigQuery)


def wanted_fields(table):
    return None if TABLES[table] is None else list(dict.fromkeys(TABLES[table].split()))


def took(seconds):
    return str(dt.timedelta(seconds=round(seconds)))


class FieldListJob(base.TableJob):
    """A table read with the sheet's fields and the key fields only."""

    def load_metadata(self):
        super().load_metadata()
        wanted = wanted_fields(self.table)
        self.missing = []
        if wanted is None:
            return
        known = {f["FIELDNAME"] for f in self.fields}
        self.missing = [n for n in wanted if n not in known]
        dropped = {f["FIELDNAME"] for f in self.fields if f["FIELDNAME"] not in wanted and f["KEYFLAG"] != "X"}
        self.fields = [f for f in self.fields if f["FIELDNAME"] not in dropped]
        # fields nobody asked for do not count as skipped
        self.warnings = [w for w in self.warnings if not any(w.startswith(f"field {n} ") for n in dropped)]
        self.skipped = [n for n in self.skipped if n not in dropped]
        if self.missing:
            self.warn(f"in the sheet but not a field of {self.table}: {', '.join(self.missing)}")

        # column groups again, for the shorter field list (same rules as the base script)
        readable = [f for f in self.fields if f["FIELDNAME"] not in self.skipped]
        key_width = sum(f["out"] for f in readable if f["KEYFLAG"] == "X")
        budget = max(base.ROW_BUDGET - key_width, 40)
        groups, size = [[]], 0
        for f in readable:
            if f["KEYFLAG"] == "X":
                continue
            if groups[-1] and size + f["out"] > budget:
                groups.append([])
                size = 0
            groups[-1].append(f)
            size += f["out"]
        self.chunks = [[f["FIELDNAME"] for f in g] for g in groups]
        width = key_width + max(sum(f["out"] for f in g) for g in groups)
        self.seg_rows = max(base.SEGMENT_ROWS, min(base.MAX_SEGMENT_ROWS, base.CALL_CHARS // (width + 20)))
        log(f"reading {len(readable)} of them in {len(groups)} column group(s), {self.seg_rows} rows per range", self.table)

    def build_segments(self, emit=None):
        """Key ranges for tables whose first key field is a SAP number field (NUMC: AUFPL, RUECK, RSNUM). Splitting by
        digit covers every value. The base script's extra ranges for other characters must not be used here: SAP drops
        the non-digits, so "RUECK >= '['" means "RUECK >= 0" and would read the whole table again."""
        field = next((f for f in self.fields if f["FIELDNAME"] == self.seg_field), None)
        if field is None or field["INTTYPE"] != "N":
            return super().build_segments(emit)
        fields = [self.seg_field]
        if emit is not None and len(self.chunks) == 1:
            try:
                base._call(self.table, self.keys + self.chunks[0], "", 0, 1)
                fields = self.keys + self.chunks[0]
            except base.SAPError as e:
                if e.code not in base.FIELD_ERRORS:
                    raise
        with_data, segs = len(fields) > 1, []

        def visit(prefix):
            where = f"{self.seg_field} LIKE '{prefix}%'" if prefix else ""
            rows = base._call(self.table, fields, where, 0, self.seg_rows + 1)
            if len(rows) > self.seg_rows and len(prefix) < self.seg_len:
                return [prefix + d for d in "0123456789"]
            if rows:
                with self.lock:
                    self.segments += 1
                    if self.segments % 100 == 0:
                        log(f"{self.segments} key ranges found, {self.rows} rows read", self.table)
                if with_data and len(rows) <= self.seg_rows:
                    emit(rows)
                else:
                    segs.append((where, len(rows) > self.seg_rows))
            return []

        prefixes = [""]
        with ThreadPoolExecutor(max_workers=base.SAP_PARALLEL) as pool:
            while prefixes:
                prefixes = [p for children in pool.map(visit, prefixes) for p in children]
        return segs


def call_filtered(table, fields, where, skip, count):
    """One SAP call with the table's filter. Unlike the base script, a rejected filter fails the table: JEST must
    never be read in full."""
    flt = TABLE_FILTERS.get(table)
    if flt:
        where = f"( {flt} )" + (f" AND ( {where} )" if where else "")
    return base._call_raw(table, fields, where, skip, count)


def load_to_bigquery(job, path):
    from google.cloud import bigquery
    sap_seconds = (dt.datetime.now(dt.timezone.utc) - job.started).total_seconds()
    _times[job.table] = (sap_seconds, 0.0)
    began = time.monotonic()
    client = base.bq()
    target = f"{client.project}.{base.BQ_DATASET}.{TARGET_NAMES.get(job.table, job.table.lower())}"
    scope = "selected fields" if TABLES[job.table] else "all fields"
    if job.table in TABLE_FILTERS:
        scope += f", rows where {TABLE_FILTERS[job.table]}"
    cfg = bigquery.LoadJobConfig(schema=base.bq_schema(job), write_disposition="WRITE_TRUNCATE",
                                 source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON)
    with open(path, "rb") as fh:
        client.load_table_from_file(fh, target, job_config=cfg).result()
    # Set after the load: BigQuery refuses a load whose description differs from the existing table's.
    try:
        info = client.get_table(target)
        info.description = f"SAP table {job.table} - {scope} - from {base.SAP_SYSTEM} client {base.SAP_CLIENT}"
        client.update_table(info, ["description"])
    except Exception as e:
        log(f"[WARN] rows loaded, but the table description could not be set: {e}", job.table)
    _times[job.table] = (sap_seconds, time.monotonic() - began)
    log(f"BigQuery {target}: {job.rows} rows", job.table)


# The base script's run_table() and its helpers use these names: give them this script's versions.
base.TableJob = FieldListJob
base._call = call_filtered
base.load_to_bigquery = load_to_bigquery
base.TABLE_FILTERS = TABLE_FILTERS
base.LOG_TABLE = LOG_TABLE


def check(tables):
    """Compare the field lists with SAP's data dictionary. Reads no table data and writes nothing."""
    failed = []
    for table in tables:
        job = FieldListJob(table, "check", "")
        try:
            job.load_metadata()
        except base.SAPError as e:
            failed.append(table)
            log(f"[FAIL] {e}", table)
            continue
        log(f"OK: {', '.join(f['FIELDNAME'] for f in job.fields)}", table)
    for name in SCREEN_STRUCTURES:
        try:
            rows = base.read_all("DD02L", ["TABCLASS"], f"TABNAME = '{name}' AND AS4LOCAL = 'A'")
            kind = rows[0]["TABCLASS"].strip() if rows else "not found in SAP"
            log({"INTTAB": "screen structure, holds no data"}.get(kind, f"type in SAP: {kind}"), name)
        except base.SAPError as e:
            log(f"[WARN] type not known: {e}", name)
    return failed


def main():
    p = argparse.ArgumentParser(description="Production order tables (sheet FAB SERVICE) from SAP into BigQuery")
    p.add_argument("--tables", nargs="+", metavar="TABLE", help=f"only these: {' '.join(TABLES)}")
    p.add_argument("--check", action="store_true", help="only compare the field lists with SAP; loads nothing")
    p.add_argument("--sap-parallel", type=int, default=base.SAP_PARALLEL, help="max simultaneous SAP calls")
    p.add_argument("--table-parallel", type=int, default=base.TABLE_PARALLEL, help="tables extracted at the same time")
    p.add_argument("--segment-rows", type=int, default=base.SEGMENT_ROWS,
                   help="max rows per key range (lower = less memory, more SAP calls)")
    p.add_argument("--no-bq", action="store_true", help="extract to files only, skip BigQuery")
    args = p.parse_args()
    tables = list(dict.fromkeys(t.upper() for t in (args.tables or TABLES)))
    unknown = [t for t in tables if t not in TABLES]
    if unknown:
        p.error(f"not in this script's TABLES: {', '.join(unknown)}")

    lock = open(base.LOCK_FILE, "a")    # shared with the base script: one pull at a time
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Another SAP pull is still in progress - nothing was started.")

    base.SAP_PARALLEL, base.SEGMENT_ROWS = args.sap_parallel, args.segment_rows
    base._sap_slots = threading.BoundedSemaphore(args.sap_parallel)
    base.PASSWORD = os.environ.get("SAP_PASSWORD")    # never give it a default here
    if not base.PASSWORD:
        if not sys.stdin.isatty():
            sys.exit("SAP_PASSWORD is not set (required when running from cron).")
        base.PASSWORD = getpass.getpass(f"Password for {base.SAP_USER} (hidden): ")

    if args.check:
        sys.exit(1 if check(tables) else 0)

    run_started, began = dt.datetime.now(), time.monotonic()
    run_id = f"{run_started:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
    loaded_at = dt.datetime.now(dt.timezone.utc).isoformat()
    run_dir = os.path.join(base.OUT_DIR, run_id)
    os.makedirs(run_dir, exist_ok=True)
    use_bq = not args.no_bq
    log(f"Run {run_id}: {len(tables)} tables from {base.SAP_SYSTEM}/{base.SAP_CLIENT} -> "
        f"{base.BQ_DATASET if use_bq else run_dir}")
    if use_bq:
        base.bq()   # fail fast if BigQuery access is missing

    log_lock = threading.Lock()

    def one(table):
        """One table, with its times logged. Its LOG_TABLE row is written at once, so a stopped run keeps its log."""
        log("started", table)
        r = base.run_table(table, run_id, loaded_at, run_dir, use_bq)
        sap, load = _times.get(table, (r["seconds"], 0.0))
        r["split"] = f"SAP {took(sap)}, BigQuery {took(load)}"
        log(f"finished: {r['status']}, {r['rows_loaded']} rows, time taken {took(r['seconds'])} ({r['split']})", table)
        if use_bq:
            try:
                with log_lock:
                    base.write_log([{k: v for k, v in r.items() if k != "split"}])
            except Exception as e:
                log(f"[WARN] could not write {LOG_TABLE}: {e}", table)
        return r

    with ThreadPoolExecutor(max_workers=args.table_parallel) as pool:
        results = list(pool.map(one, tables))

    if use_bq and not os.listdir(run_dir):
        os.rmdir(run_dir)

    def clock(iso):
        return f"{dt.datetime.fromisoformat(iso).astimezone():%H:%M:%S}"    # same clock as the log lines

    log("Summary:")
    log(f"  {'table':<6} {'status':<22} {'rows':>10}  {'started':<8}  {'finished':<8}  time taken")
    for r in results:
        log(f"  {r['sap_table']:<6} {r['status']:<22} {r['rows_loaded']:>10}  {clock(r['started_at'])}  "
            f"{clock(r['finished_at'])}  {took(r['seconds'])} ({r['split']})"
            + (f"  skipped: {r['skipped_fields']}" if r["skipped_fields"] else "")
            + (f"  error: {r['error'][:150]}" if r["error"] else ""))
    log(f"Run {run_id}: started {run_started:%Y-%m-%d %H:%M:%S}, total time {took(time.monotonic() - began)}")
    failed = [r["sap_table"] for r in results if r["status"] == "FAILED"]
    if failed:
        log(f"{len(failed)} table(s) failed: {', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
