#!/usr/bin/env python3
"""
Vulcan SAP -> BigQuery: full, as-is copy of SAP tables.

Every row and every column of each SAP table is copied into a BigQuery table of the same name
(lower case) in the dataset BQ_DATASET (default `vulcan_sap_prd_raw`). Values are stored exactly as SAP returns
them (as text: dates stay 20261017, numbers keep SAP's format), plus three columns describing the load.
Each run replaces each table completely; a table is only replaced once its full extract succeeded.
JEST, JSTO and KONV are read with row filters (TABLE_FILTERS): only the rows the dashboard uses.

How it reads SAP (SOAP RFC over HTTP, function RFC_READ_TABLE - no SAP SDK needed):
  * Columns: RFC_READ_TABLE returns max 512 characters per row, so wide tables are read in column
    groups (each with the key fields) and joined back on the key. Groups are sized from the SAP data
    dictionary (DD03L) and split automatically if SAP still reports DATA_BUFFER_EXCEEDED.
  * Rows: tables are cut into key ranges (first key field LIKE '<prefix>%') of max SEGMENT_ROWS rows,
    avoiding RFC_READ_TABLE's slow row skipping on big tables. Ranges are read in parallel.

Run on the whitelisted VM:
  python3 vulcan_sap_raw_to_bigquery.py                    all tables in TABLES
  python3 vulcan_sap_raw_to_bigquery.py --tables VBAK VBAP only some tables
  python3 vulcan_sap_raw_to_bigquery.py --no-bq            extract to files only (test)
  python3 vulcan_sap_raw_to_bigquery.py --no-filters       read JEST, JSTO and KONV in full

Password: env var SAP_PASSWORD (required under cron), else a hidden prompt. Never write it in this file.
Settings: SAP_URL, SAP_SYSTEM, SAP_CLIENT, SAP_USER and BQ_DATASET can be overridden by environment variables.
BigQuery: the VM's service account (cloud-platform scope + BigQuery Data Editor + Job User).
"""

import argparse
import base64
import datetime as dt
import fcntl
import getpass
import gzip
import json
import os
import re
import sys
import textwrap
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from xml.sax.saxutils import escape

# ============================== Settings ==============================
SAP_URL = os.environ.get("SAP_URL", "http://136.233.168.35:8000/sap/bc/soap/rfc")  # https://...:44300 once HTTPS is on
SAP_SYSTEM = os.environ.get("SAP_SYSTEM", "PRD")
SAP_CLIENT = os.environ.get("SAP_CLIENT", "500")
SAP_USER = os.environ.get("SAP_USER", "VIEMDM")

GCP_PROJECT = os.environ.get("GCP_PROJECT", "")         # "" = the VM's own project
BQ_DATASET = os.environ.get("BQ_DATASET", "vulcan_sap_prd_raw")  # <customer>_<source>_<system>_<layer>
BQ_LOCATION = "asia-south1"
LOG_TABLE = "etl_load_log"                              # one row per table per run

TABLES = [
    # Sheet 1 - ZSO sales order report
    "VBAK", "VBAP", "VBEP", "VBBE", "VBKD", "VBUP", "MARA", "MARC", "KNA1",
    "EBEW",                                   # R1 "Ready Qty" (LBKUM): sales order stock valuation
    # Sheet 2 - ZSALESINFO billing report
    "VBRK", "VBRP", "KONV",
    # Database tables behind the screen structures named in the sheets
    "VBPA",                                   # SDPARTNERLIST, KUWEV, KUAGV: order partners
    "JEST", "JSTO", "TJ30T",                  # RV45A-ASTTX: order user status
    "TKUKT", "T179T", "TVM1T", "TVM2T", "TVV5T",  # texts: KAM, product hierarchy, material/customer groups
    "PA0001",                                 # sales employee names (HR data, may need extra authorization)
]
# KUAGV, KUWEV, RV45A, KOMP, KOMV, SDPARTNERLIST and FORMULA in the sheets are screen structures or
# formulas: SAP stores no data in them, so their data comes from the tables above.

# Rows the dashboard never uses are not fetched (26 Nov 2026). JEST holds the status of every SAP object (48M rows on
# PRD), but only sales-document items (OBJNR 'VB...') with active statuses are used; JSTO likewise only object type
# VBP; KONV only the four conditions the order lines read. About 58M rows fewer, the same dashboard figures.
TABLE_FILTERS = {
    "JEST": "OBJNR LIKE 'VB%' AND INACT = ' '",
    "JSTO": "OBTYP = 'VBP'",
    "KONV": "KSCHL IN ( 'ZR00' , 'ZP&F' , 'ZCOM' , 'EK02' , 'ZZFP' )",
}
_filters_off = set()    # tables whose filter SAP rejected: read in full (logged)

SAP_PARALLEL = 4        # max simultaneous calls to SAP (each uses an SAP work process - agree with Basis)
TABLE_PARALLEL = 3      # tables extracted at the same time
SEGMENT_ROWS = 5000     # rows per key range for wide tables (narrow tables get more, see below)
MAX_SEGMENT_ROWS = 50000  # upper limit of rows per key range for narrow tables
CALL_CHARS = 2500000    # target characters per SAP response; sets rows per range from the row width
PAGE = 10000            # rows per call when a range must be paged
ROW_BUDGET = 480        # target characters per column group (SAP limit is 512)
RETRIES = 3             # retries for connection errors / SAP timeouts
CALL_TIMEOUT = 900      # seconds per SAP call
OUT_DIR = os.path.expanduser("~/sap_extracts/raw")
LOCK_FILE = "/tmp/vulcan_sap_raw.lock"
# ======================================================================

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
FIELD_ERRORS = {"DATA_BUFFER_EXCEEDED", "FIELD_NOT_VALID"}
FATAL_ERRORS = {"NOT_AUTHORIZED", "TABLE_NOT_AVAILABLE", "TABLE_WITHOUT_DATA", "OPTION_NOT_VALID",
                "SAPSQL_INVALID_FIELDNAME"}
NUMERIC_TYPES = set("PIFbs8")
UNSUPPORTED_TYPES = set("gyhvur")            # strings, tables, structures: not readable by RFC_READ_TABLE

PASSWORD = None
_sap_slots = threading.BoundedSemaphore(SAP_PARALLEL)
_print_lock = threading.Lock()


def log(msg, table=None):
    with _print_lock:
        print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {f'[{table}] ' if table else ''}{msg}", flush=True)


# ============================== SAP access ==============================
class SAPError(Exception):
    def __init__(self, message, code=""):
        super().__init__(message)
        self.code = code


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _lit(v):
    return "'" + v.replace("'", "''") + "'"


def _fault(status, raw):
    """(code, readable text) from a SOAP fault or an HTML error page."""
    try:
        root = ET.fromstring(raw)
        texts = {_local(e.tag): e.text.strip() for e in root.iter() if e.text and e.text.strip()}
        code = texts.get("Name") or texts.get("faultstring") or f"HTTP{status}"
        return code, f"HTTP {status} | " + " | ".join(f"{k}: {v}" for k, v in texts.items())
    except ET.ParseError:
        text = raw.decode("utf-8", errors="ignore")
        text = re.sub(r"<style.*?</style>", "", text, flags=re.S)
        return f"HTTP{status}", f"HTTP {status} | " + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()[:400]


def _call(table, fields, where, skip, count):
    """One RFC_READ_TABLE call, with the table's TABLE_FILTERS condition added. If SAP rejects the filter (for example
    on a cluster table), the table is read without it from then on, and a warning is logged."""
    flt = TABLE_FILTERS.get(table)
    if not flt or table in _filters_off:
        return _call_raw(table, fields, where, skip, count)
    combined = f"( {flt} )" + (f" AND ( {where} )" if where else "")
    try:
        return _call_raw(table, fields, combined, skip, count)
    except SAPError as e:
        if e.code not in ("OPTION_NOT_VALID", "SAPSQL_INVALID_FIELDNAME"):
            raise
        if table not in _filters_off:
            _filters_off.add(table)
            log(f"[WARN] SAP rejected the row filter ({e.code}); reading the whole table", table)
        return _call_raw(table, fields, where, skip, count)


def _call_raw(table, fields, where, skip, count):
    """One RFC_READ_TABLE call. Rows are cut by SAP's OFFSET/LENGTH, so no delimiter can break columns."""
    fields_xml = "".join(f"<item><FIELDNAME>{escape(f)}</FIELDNAME></item>" for f in fields)
    options_xml = "".join(f"<item><TEXT>{escape(l)}</TEXT></item>" for l in textwrap.wrap(where, 72))
    body = f"""<?xml version="1.0" encoding="utf-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"
                  xmlns:urn="urn:sap-com:document:sap:rfc:functions">
 <soapenv:Body><urn:RFC_READ_TABLE>
  <QUERY_TABLE>{escape(table)}</QUERY_TABLE><ROWSKIPS>{skip}</ROWSKIPS><ROWCOUNT>{count}</ROWCOUNT>
  <DATA/><FIELDS>{fields_xml}</FIELDS><OPTIONS>{options_xml}</OPTIONS>
 </urn:RFC_READ_TABLE></soapenv:Body>
</soapenv:Envelope>""".encode("utf-8")
    token = base64.b64encode(f"{SAP_USER}:{PASSWORD}".encode("utf-8")).decode()
    headers = {"Content-Type": "text/xml; charset=utf-8",
               "SOAPAction": "urn:sap-com:document:sap:rfc:functions",
               "Authorization": f"Basic {token}"}

    for attempt in range(RETRIES + 1):
        req = urllib.request.Request(f"{SAP_URL}?sap-client={SAP_CLIENT}", data=body, method="POST",
                                     headers=headers)
        try:
            with _sap_slots, urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except OSError as e:
            if attempt < RETRIES:
                time.sleep(15 * (attempt + 1))
                continue
            raise SAPError(f"{table}: connection failed: {e}", "CONNECTION")
        if status == 200 and b"Fault>" not in raw:
            break
        code, text = _fault(status, raw)
        if (status in (502, 503, 504) or "TIME_OUT" in text or "timed out" in text.lower()) \
                and attempt < RETRIES:
            time.sleep(15 * (attempt + 1))
            continue
        raise SAPError(f"{table}: {text}" + (f" [WHERE {where}]" if where else ""), code)

    root = ET.fromstring(raw)
    elements = list(root.iter())
    layout, rows = [], []
    for el in elements:
        if _local(el.tag) == "FIELDS":
            for item in el:
                f = {_local(c.tag): (c.text or "").strip() for c in item}
                layout.append((f["FIELDNAME"], int(f["OFFSET"]), int(f["LENGTH"])))
    for el in elements:
        if _local(el.tag) == "DATA":
            for item in el:
                for c in item:
                    if _local(c.tag) == "WA":
                        wa = c.text or ""
                        rows.append({n: wa[o:o + l] for n, o, l in layout})
    return rows


def read_all(table, fields, where="", page=PAGE):
    out, skip = [], 0
    while True:
        rows = _call(table, fields, where, skip, page)
        out += rows
        if len(rows) < page:
            return out
        skip += len(rows)


# ============================== Table metadata ==============================
def out_len(f):
    """Estimated characters a field takes in RFC_READ_TABLE output."""
    t, n = f["INTTYPE"], int(f["LENG"] or 0)
    return {"D": 8, "T": 6, "I": 11, "b": 3, "s": 6, "8": 20, "F": 24}.get(t) or \
        (n + n // 3 + 2 if t == "P" else 2 * n if t == "X" else max(n, 1))


def col_name(sap_field, used):
    name = re.sub(r"[^0-9A-Za-z_]+", "_", sap_field).strip("_").lower() or "field"
    if name[0].isdigit():
        name = "f_" + name
    base, i = name, 2
    while name in used:
        name, i = f"{base}_{i}", i + 1
    used.add(name)
    return name


class TableJob:
    def __init__(self, table, run_id, loaded_at):
        self.table, self.run_id, self.loaded_at = table, run_id, loaded_at
        self.rows, self.segments, self.warnings, self.skipped = 0, 0, [], []
        self.lock = threading.Lock()
        self.started = dt.datetime.now(dt.timezone.utc)

    def warn(self, msg):
        self.warnings.append(msg)
        log(f"[WARN] {msg}", self.table)

    def load_metadata(self):
        dd = read_all("DD03L", ["FIELDNAME", "POSITION", "KEYFLAG", "ROLLNAME", "DATATYPE", "INTTYPE", "LENG"],
                      f"TABNAME = {_lit(self.table)} AND AS4LOCAL = 'A' AND AS4VERS = '0000'")
        seen, fields = set(), []
        for f in sorted(dd, key=lambda r: int(r["POSITION"] or 0)):
            f = {k: v.strip() for k, v in f.items()}
            if not f["FIELDNAME"] or f["FIELDNAME"].startswith(".") or f["FIELDNAME"] in seen:
                continue
            seen.add(f["FIELDNAME"])
            fields.append(f)
        if not fields:
            raise SAPError(f"{self.table}: not found in the SAP data dictionary (DD03L)", "TABLE_NOT_AVAILABLE")

        texts = {}
        rollnames = sorted({f["ROLLNAME"] for f in fields if f["ROLLNAME"]})
        try:
            for i in range(0, len(rollnames), 100):
                where = "ROLLNAME IN ( " + " , ".join(_lit(r) for r in rollnames[i:i + 100]) + \
                        " ) AND DDLANGUAGE = 'E' AND AS4LOCAL = 'A'"
                for r in read_all("DD04T", ["ROLLNAME", "DDTEXT"], where):
                    texts[r["ROLLNAME"].strip()] = r["DDTEXT"].strip()
        except SAPError as e:
            self.warn(f"field descriptions unavailable: {e}")

        self.fields, used = [], set()
        for f in fields:
            if f["INTTYPE"] in UNSUPPORTED_TYPES:
                self.warn(f"field {f['FIELDNAME']} (type {f['INTTYPE']}) cannot be read via RFC_READ_TABLE - left empty")
                self.skipped.append(f["FIELDNAME"])
            f["out"] = out_len(f)
            f["col"] = col_name(f["FIELDNAME"], used)
            f["text"] = texts.get(f["ROLLNAME"], "")
            self.fields.append(f)
        readable = [f for f in self.fields if f["FIELDNAME"] not in self.skipped]
        self.keys = [f["FIELDNAME"] for f in readable if f["KEYFLAG"] == "X"]
        nonkey = [f for f in readable if f["KEYFLAG"] != "X"]
        seg = next((f for f in readable if f["KEYFLAG"] == "X" and f["DATATYPE"] != "CLNT"), None)
        self.seg_field, self.seg_len = (seg["FIELDNAME"], int(seg["LENG"] or 0)) if seg else (None, 0)

        budget = max(ROW_BUDGET - sum(f["out"] for f in readable if f["KEYFLAG"] == "X"), 40)
        self.chunks, cur, size = [], [], 0
        for f in nonkey:
            if cur and size + f["out"] > budget:
                self.chunks.append(cur)
                cur, size = [], 0
            cur.append(f["FIELDNAME"])
            size += f["out"]
        self.chunks.append(cur)          # [] = key fields only
        width = sum(f["out"] for f in readable if f["KEYFLAG"] == "X") + \
            max(sum(next(f["out"] for f in nonkey if f["FIELDNAME"] == n) for n in c) for c in self.chunks)
        self.seg_rows = max(SEGMENT_ROWS, min(MAX_SEGMENT_ROWS, CALL_CHARS // (width + 20)))
        log(f"{len(self.fields)} fields, key {'+'.join(self.keys) or '-'}, "
            f"{len(self.chunks)} column group(s), {self.seg_rows} rows per range"
            + (f", rows filtered: {TABLE_FILTERS[self.table]}" if self.table in TABLE_FILTERS else ""), self.table)

    # ---------------- row ranges ----------------
    def build_segments(self, emit=None):
        """Key ranges of max seg_rows rows, found with parallel probes: [(where, needs_paging)].
        Tables read in one column group are read by the probes themselves: their rows go straight to
        emit(rows) and only ranges that still need paging are returned."""
        if not self.seg_field:
            self.segments = 1
            return [("", True)]
        fields = [self.seg_field]
        if emit is not None and len(self.chunks) == 1:
            try:
                _call(self.table, self.keys + self.chunks[0], "", 0, 1)
                fields = self.keys + self.chunks[0]
            except SAPError as e:
                if e.code not in FIELD_ERRORS:
                    raise
        with_data = len(fields) > 1
        segs, errors, state = [], [], {"pending": 0, "leaves": 0, "emitted": 0}
        cond = threading.Condition()
        pool = ThreadPoolExecutor(max_workers=SAP_PARALLEL)

        def submit(*args):
            with cond:
                state["pending"] += 1
            pool.submit(run, *args)

        def run(*args):
            try:
                if not errors:
                    visit(*args)
            except Exception as e:
                errors.append(e)
            finally:
                with cond:
                    state["pending"] -= 1
                    cond.notify_all()

        def leaf(seg=None, rows=None):
            with cond:
                state["leaves"] += 1
                if state["leaves"] % 100 == 0:
                    log(f"{state['leaves']} key ranges found, {self.rows} rows read", self.table)
            if rows is not None:
                state["emitted"] += 1
                emit(rows)
            else:
                with cond:
                    segs.append(seg)

        def visit(prefix, where, is_rest):
            rows = _call(self.table, fields, where, 0, self.seg_rows + 1)
            if not rows:
                return
            if len(rows) <= self.seg_rows:
                leaf(rows=rows) if with_data else leaf((where, False))
                return
            if is_rest or len(prefix) >= self.seg_len:
                leaf((where, True))
                return
            for ch in ALPHABET:
                submit(prefix + ch, f"{self.seg_field} LIKE '{prefix}{ch}%'", False)
            # values whose next character is not 0-9/A-Z (or that end at this prefix), as key ranges so
            # the database can use the index (a NOT ( ... LIKE ... ) condition scans the whole table)
            fld = self.seg_field
            upper = (prefix[:-1] + chr(ord(prefix[-1]) + 1)) if prefix else None
            for lo, hi in ((prefix, prefix + ALPHABET[0]),                    # end of value, or below '0'
                           (prefix + chr(ord("9") + 1), prefix + "A"),        # between '9' and 'A'
                           (prefix + chr(ord("Z") + 1), upper)):              # above 'Z'
                cond = " AND ".join(c for c in ((f"{fld} >= {_lit(lo)}" if lo else ""),
                                                (f"{fld} < {_lit(hi)}" if hi else "")) if c)
                submit(prefix, cond, True)

        submit("", "", False)
        with cond:
            cond.wait_for(lambda: state["pending"] == 0)
        pool.shutdown()
        self.segments = state["leaves"]
        if errors:
            e = errors[0]
            if not isinstance(e, SAPError) or e.code in FATAL_ERRORS or \
                    e.code.startswith(("HTTP", "CONNECTION")) or state["emitted"]:
                raise e
            self.warn(f"key ranges not possible ({e.code}); reading the table page by page")
            return [("", True)]
        return segs

    # ---------------- reading one range ----------------
    def _fetch(self, chunk, where, paged, calibrate):
        """Rows for key fields + chunk. Splits the column group if SAP rejects it. Returns (rows, groups used)."""
        fields = self.keys + chunk
        try:
            rows = read_all(self.table, fields, where, max(PAGE, self.seg_rows)) if paged else \
                _call(self.table, fields, where, 0, self.seg_rows + 1)
            return rows, [chunk]
        except SAPError as e:
            splittable = e.code in FIELD_ERRORS or (
                calibrate and e.code not in FATAL_ERRORS and not e.code.startswith(("HTTP", "CONNECTION")))
            if not splittable or not chunk:
                raise
            if len(chunk) == 1:
                with self.lock:
                    if chunk[0] not in self.skipped:
                        self.skipped.append(chunk[0])
                        self.warn(f"field {chunk[0]} skipped - SAP returned: {e}")
                return None, []
            mid = len(chunk) // 2
            r1, g1 = self._fetch(chunk[:mid], where, paged, calibrate)
            r2, g2 = self._fetch(chunk[mid:], where, paged, calibrate)
            return merge([r for r in (r1, r2) if r is not None], self.keys), g1 + g2

    def read_segment(self, where, paged, calibrate=False):
        parts, groups = [], []
        for chunk in list(self.chunks):
            rows, used = self._fetch(chunk, where, paged, calibrate)
            groups += used
            if rows is not None:
                parts.append(rows)
        if calibrate:
            self.chunks = groups or [[]]
        return merge(parts, self.keys)


def merge(parts, keys):
    """Join column groups row by row on the key fields."""
    merged, order = {}, []
    for part in parts:
        count = {}
        for r in part:
            k = tuple(r.get(f, "") for f in keys)
            n = count.get(k, 0)
            count[k] = n + 1
            if (k, n) not in merged:
                merged[(k, n)] = {}
                order.append((k, n))
            merged[(k, n)].update(r)
    return [merged[k] for k in order]


# ============================== BigQuery ==============================
_bq = None


def bq():
    global _bq
    if _bq is None:
        from google.cloud import bigquery
        _bq = bigquery.Client(project=GCP_PROJECT or None, location=BQ_LOCATION)
        ds = bigquery.Dataset(f"{_bq.project}.{BQ_DATASET}")
        ds.location = BQ_LOCATION
        ds.description = f"Vulcan SAP {SAP_SYSTEM} client {SAP_CLIENT}: as-is copies of SAP tables"
        _bq.create_dataset(ds, exists_ok=True)
    return _bq


def bq_schema(job):
    from google.cloud import bigquery
    schema = [bigquery.SchemaField(
        f["col"], "STRING",
        description=(f"SAP {job.table}-{f['FIELDNAME']}" + (" (key)" if f["KEYFLAG"] == "X" else "") +
                     (f": {f['text']}" if f["text"] else ""))[:1024]) for f in job.fields]
    schema += [bigquery.SchemaField("_sap_system", "STRING", description="Source SAP system"),
               bigquery.SchemaField("_sap_client", "STRING", description="Source SAP client"),
               bigquery.SchemaField("_loaded_at", "TIMESTAMP", description="When this copy was loaded")]
    return schema


def load_to_bigquery(job, path):
    from google.cloud import bigquery
    client = bq()
    target = f"{client.project}.{BQ_DATASET}.{job.table.lower().replace('/', '_').strip('_')}"
    scope = (f"rows where {TABLE_FILTERS[job.table]}" if job.table in TABLE_FILTERS and job.table not in _filters_off
             else "full copy")
    cfg = bigquery.LoadJobConfig(schema=bq_schema(job), write_disposition="WRITE_TRUNCATE",
                                 source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                                 destination_table_description=(
                                     f"SAP table {job.table} - {scope} from {SAP_SYSTEM} client {SAP_CLIENT}"))
    with open(path, "rb") as fh:
        client.load_table_from_file(fh, target, job_config=cfg).result()
    log(f"BigQuery {target}: {job.rows} rows", job.table)


def write_log(entries):
    from google.cloud import bigquery
    client = bq()
    schema = [bigquery.SchemaField(n, t) for n, t in (
        ("run_id", "STRING"), ("sap_table", "STRING"), ("status", "STRING"), ("rows_loaded", "INT64"),
        ("key_ranges", "INT64"), ("skipped_fields", "STRING"), ("warnings", "STRING"), ("error", "STRING"),
        ("started_at", "TIMESTAMP"), ("finished_at", "TIMESTAMP"), ("seconds", "FLOAT64"))]
    cfg = bigquery.LoadJobConfig(schema=schema, write_disposition="WRITE_APPEND")
    client.load_table_from_json(entries, f"{client.project}.{BQ_DATASET}.{LOG_TABLE}", job_config=cfg).result()


# ============================== One table ==============================
def run_table(table, run_id, loaded_at, run_dir, use_bq):
    job = TableJob(table, run_id, loaded_at)
    status, error, path = "SUCCESS", "", os.path.join(run_dir, f"{table.lower()}.ndjson.gz")
    try:
        job.load_metadata()
        numeric = {f["FIELDNAME"] for f in job.fields if f["INTTYPE"] in NUMERIC_TYPES}

        with gzip.open(path, "wt", encoding="utf-8") as fh:
            def write(rows):
                lines = []
                for r in rows:
                    o = {}
                    for f in job.fields:
                        v = r.get(f["FIELDNAME"])
                        o[f["col"]] = None if v is None else (v.strip() if f["FIELDNAME"] in numeric else v.rstrip())
                    o.update(_sap_system=SAP_SYSTEM, _sap_client=SAP_CLIENT, _loaded_at=loaded_at)
                    lines.append(json.dumps(o, ensure_ascii=False))
                with job.lock:
                    if lines:
                        fh.write("\n".join(lines) + "\n")
                    job.rows += len(rows)

            segs = job.build_segments(emit=write)
            log(f"{job.segments} key range(s); {job.rows} rows read while finding them, "
                f"{len(segs)} range(s) left to read", table)
            if segs:
                write(job.read_segment(*segs[0], calibrate=True))    # first range fixes the column groups
                done = [1]

                def work(seg):
                    write(job.read_segment(*seg))
                    with job.lock:
                        done[0] += 1
                        if done[0] % 50 == 0:
                            log(f"{done[0]}/{len(segs)} ranges, {job.rows} rows", table)

                with ThreadPoolExecutor(max_workers=SAP_PARALLEL) as pool:
                    list(pool.map(work, segs[1:]))
        log(f"extracted {job.rows} rows", table)
        if use_bq:
            load_to_bigquery(job, path)
            os.remove(path)
        if job.skipped:
            status = "SUCCESS_WITH_WARNINGS"
    except Exception as e:
        status, error = "FAILED", str(e)
        log(f"[FAIL] {e}", table)
        if not isinstance(e, SAPError):
            traceback.print_exc()
    finished = dt.datetime.now(dt.timezone.utc)
    return {"run_id": run_id, "sap_table": table, "status": status, "rows_loaded": job.rows,
            "key_ranges": job.segments, "skipped_fields": ", ".join(job.skipped),
            "warnings": " | ".join(job.warnings)[:10000], "error": error[:10000],
            "started_at": job.started.isoformat(), "finished_at": finished.isoformat(),
            "seconds": round((finished - job.started).total_seconds(), 1)}


# ============================== main ==============================
def main():
    global PASSWORD, SAP_PARALLEL, TABLE_PARALLEL, SEGMENT_ROWS, _sap_slots
    p = argparse.ArgumentParser(description="Full as-is copy of SAP tables into BigQuery")
    p.add_argument("--tables", nargs="+", help="only these SAP tables (default: all in TABLES)")
    p.add_argument("--sap-parallel", type=int, default=SAP_PARALLEL, help="max simultaneous SAP calls")
    p.add_argument("--table-parallel", type=int, default=TABLE_PARALLEL, help="tables extracted at the same time")
    p.add_argument("--segment-rows", type=int, default=SEGMENT_ROWS,
                   help="max rows per key range (lower = less memory, more SAP calls)")
    p.add_argument("--no-bq", action="store_true", help="extract to files only, skip BigQuery")
    p.add_argument("--no-filters", action="store_true", help="read JEST, JSTO and KONV in full (no TABLE_FILTERS)")
    p.add_argument("--build-views", action="store_true",
                   help="after a full run where every table succeeded, rebuild the dashboard tables and views "
                        "(VIEWS_BUILD_DIR, default ./dashboard_build/backend). Exit 3 if another run holds the lock.")
    args = p.parse_args()
    if args.no_filters:
        TABLE_FILTERS.clear()

    lock = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("Another run is still in progress - exiting.")
        if args.build_views:
            sys.exit(3)  # the refresh agent reports "already running" instead of "done"
        return

    SAP_PARALLEL, TABLE_PARALLEL, SEGMENT_ROWS = args.sap_parallel, args.table_parallel, args.segment_rows
    _sap_slots = threading.BoundedSemaphore(SAP_PARALLEL)
    PASSWORD = os.environ.get("SAP_PASSWORD")    # never give it a default here: the file is copied around
    if not PASSWORD:
        if not sys.stdin.isatty():
            sys.exit("SAP_PASSWORD is not set (required when running from cron).")
        PASSWORD = getpass.getpass(f"Password for {SAP_USER} (hidden): ")

    tables = [t.upper() for t in (args.tables or TABLES)]
    run_id = f"{dt.datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
    loaded_at = dt.datetime.now(dt.timezone.utc).isoformat()
    run_dir = os.path.join(OUT_DIR, run_id)
    os.makedirs(run_dir, exist_ok=True)
    use_bq = not args.no_bq
    filtered = sorted(t for t in TABLE_FILTERS if t in tables)
    log(f"Run {run_id}: {len(tables)} tables from {SAP_SYSTEM}/{SAP_CLIENT} -> "
        f"{BQ_DATASET if use_bq else run_dir}" + (f"; row filters on {', '.join(filtered)}" if filtered else ""))
    if use_bq:
        bq()   # fail fast if BigQuery access is missing

    log_lock = threading.Lock()

    def one(table):
        """Extract one table and log its result to LOG_TABLE at once, so a run that is stopped part-way still
        records every table it finished (the log used to be written only at the very end of the run)."""
        result = run_table(table, run_id, loaded_at, run_dir, use_bq)
        if use_bq:
            try:
                with log_lock:
                    write_log([result])
            except Exception as e:
                log(f"[WARN] could not write {LOG_TABLE}: {e}", table)
        return result

    with ThreadPoolExecutor(max_workers=TABLE_PARALLEL) as pool:
        results = list(pool.map(one, tables))

    if use_bq and not os.listdir(run_dir):
        os.rmdir(run_dir)

    log("Summary:")
    for r in results:
        log(f"  {r['sap_table']:<8} {r['status']:<22} {r['rows_loaded']:>10} rows  {r['seconds']:>8}s"
            + (f"  skipped: {r['skipped_fields']}" if r["skipped_fields"] else "")
            + (f"  error: {r['error'][:150]}" if r["error"] else ""))
    failed = [r["sap_table"] for r in results if r["status"] == "FAILED"]
    if failed:
        log(f"{len(failed)} table(s) failed: {', '.join(failed)}")
        if args.build_views:
            log("The dashboard views were NOT rebuilt (a table failed): the dashboard keeps its previous data.")
        sys.exit(1)
    if args.build_views:
        if args.tables or not use_bq:
            log("--build-views needs a full run into BigQuery (no --tables / --no-bq): the views were not rebuilt.")
        else:
            sys.exit(build_views())


def build_views():
    """Rebuild the dashboard tables and views from the raw tables just loaded (the dashboard's own pipeline, copied
    next to this script). 0 = done; the dashboard picks the new build up within 5 minutes."""
    import subprocess
    where = os.environ.get("VIEWS_BUILD_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard_build", "backend")
    log(f"Rebuilding the dashboard tables and views ({where})")
    code = subprocess.call([sys.executable, "-m", "app.pipeline.cli", "build"], cwd=where)
    log("Dashboard views rebuilt." if code == 0 else f"[FAIL] rebuilding the dashboard views failed (exit {code}).")
    return code


if __name__ == "__main__":
    main()
