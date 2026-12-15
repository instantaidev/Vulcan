"""Planning configuration (config/planning.yaml): divisions, statuses, delay reasons, grace. Validated at startup."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

CONFIG_FILE = Path(__file__).resolve().parent.parent.parent / "config" / "planning.yaml"
TONES = ("slate", "yellow", "indigo", "purple", "green", "blue", "red")
SYSTEM_STATUS = "dispatched"
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,30}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class PlanningConfigError(RuntimeError):
    """planning.yaml is invalid. The message names the entry."""


REASON_SEP = ","


def reason_ids(value: str | None) -> list[str]:
    """The reason ids in a stored delay_reason value ("rm" or "rm,design"), without blanks or repeats."""
    out: list[str] = []
    for part in (value or "").split(REASON_SEP):
        p = part.strip()
        if p and p not in out:
            out.append(p)
    return out


@dataclass(frozen=True)
class Division:
    id: str
    label: str
    data_note: str | None = None  # shown instead of an empty table when the department has no lines


@dataclass(frozen=True)
class Status:
    id: str
    label: str
    tone: str
    hidden: bool = False  # an old id that still loads but is not offered to planners


@dataclass(frozen=True)
class Category:
    id: str
    label: str


@dataclass(frozen=True)
class Reason:
    id: str
    label: str
    category: str
    counts: bool  # counts as a production delay


@dataclass(frozen=True)
class DepartmentRule:
    department: str
    mrp_controllers: tuple[str, ...]
    sap_divisions: tuple[str, ...] = ()


SALES_BASES = ("total_basic", "net")


@dataclass(frozen=True)
class PlanningConfig:
    divisions: tuple[Division, ...]
    sap_division_map: dict[str, str]
    statuses: tuple[Status, ...]
    sap_status_map: dict[str, str]
    categories: tuple[Category, ...]
    reasons: tuple[Reason, ...]
    grace_weeks: float
    dispatch_tag: str
    notify_emails: tuple[str, ...]
    department_map: tuple[DepartmentRule, ...] = ()
    sap_release_status_map: dict[str, str] = field(default_factory=dict)
    sales_value_basis: str = "total_basic"
    achievement_on_track_percent: float = 95.0
    stock_customers: tuple[str, ...] = ()  # Vulcan's own stock customer ids, left out of Oldest Open Delays
    remark_options: tuple[str, ...] = ()  # the fixed values of the Remarks dropdown (empty: free text, as before)
    material_controller_map: dict[str, str] = field(default_factory=dict)  # material -> MRP controller set by us (SER)
    excluded_billing_types: tuple[str, ...] = ()  # invoice types (VBRK.FKART) that are not sales (FOC, captive, asset)
    _by: dict = field(default_factory=dict, repr=False, compare=False)

    def division_ids(self) -> list[str]:
        return [d.id for d in self.divisions]

    def status(self, status_id: str) -> Status | None:
        return next((s for s in self.statuses if s.id == status_id), None)

    def reason(self, reason_id: str) -> Reason | None:
        return next((r for r in self.reasons if r.id == reason_id), None)

    def reasons_of(self, value: str | None) -> list[Reason]:
        """The delay reasons stored on a line: one id or several, comma-separated (client, 3 Dec 2026: a line can have
        several reasons). Unknown ids are skipped; the order is the order they were picked."""
        out: list[Reason] = []
        for rid in reason_ids(value):
            r = self.reason(rid)
            if r and r not in out:
                out.append(r)
        return out

    def category(self, category_id: str) -> Category | None:
        return next((c for c in self.categories if c.id == category_id), None)

    def division_label(self, division_id: str) -> str:
        return next((d.label for d in self.divisions if d.id == division_id), division_id)

    def sap_status_label(self, status_id: str) -> str:
        if status_id in self.sap_status_map:
            return self.sap_status_map[status_id]
        s = self.status(status_id)
        return s.label if s else status_id

    def public(self) -> dict:
        """What the frontend needs to render selects and pills."""
        return {
            "divisions": [{"id": d.id, "label": d.label, "dataNote": d.data_note} for d in self.divisions],
            "statuses": [{"id": s.id, "label": s.label, "tone": s.tone, **({"hidden": True} if s.hidden else {})} for s in self.statuses]
                        + [{"id": SYSTEM_STATUS, "label": "DISPATCHED", "tone": "green", "system": True}],
            "categories": [{"id": c.id, "label": c.label} for c in self.categories],
            "reasons": [{"id": r.id, "label": r.label, "category": r.category, "counts": r.counts}
                        for r in self.reasons],
            "graceWeeks": self.grace_weeks, "dispatchTag": self.dispatch_tag,
            "remarkOptions": list(self.remark_options),
        }


def _entries(doc: dict, key: str, required: tuple[str, ...]) -> list[dict]:
    items = doc.get(key)
    if not isinstance(items, list) or not items:
        raise PlanningConfigError(f"planning.yaml: '{key}' must be a non-empty list.")
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise PlanningConfigError(f"planning.yaml: {key}[{i}] must be an object.")
        for r in required:
            if item.get(r) in (None, ""):
                raise PlanningConfigError(f"planning.yaml: {key}[{i}] ('{item.get('id', '?')}') needs '{r}'.")
        if not isinstance(item["id"], str) or not _ID.match(item["id"]):
            raise PlanningConfigError(f"planning.yaml: {key}[{i}] id '{item['id']}' must be letters, digits and dashes.")
    ids = [i["id"] for i in items]
    for dup in {x for x in ids if ids.count(x) > 1}:
        raise PlanningConfigError(f"planning.yaml: {key} lists '{dup}' twice.")
    return items


def _codes(entry: dict, key: str, i: int) -> tuple[str, ...]:
    raw = entry.get(key) or []
    if not isinstance(raw, list) or any(not isinstance(c, (str, int)) or str(c).strip() == "" for c in raw):
        raise PlanningConfigError(f"planning.yaml: department_map[{i}] '{key}' must be a list of codes.")
    return tuple(str(c).strip() for c in raw)


def _department_map(doc: dict, division_ids: set[str]) -> tuple[DepartmentRule, ...]:
    """Entries need a known department and MRP controllers; two entries must never claim the same line."""
    raw = doc.get("department_map") or []
    if not isinstance(raw, list):
        raise PlanningConfigError("planning.yaml: department_map must be a list.")
    rules = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            raise PlanningConfigError(f"planning.yaml: department_map[{i}] must be an object.")
        dept = e.get("department")
        if dept not in division_ids:
            raise PlanningConfigError(f"planning.yaml: department_map[{i}] names unknown department '{dept}'. "
                                      f"Valid: {', '.join(sorted(division_ids))}.")
        mrp = _codes(e, "mrp_controllers", i)
        if not mrp:
            raise PlanningConfigError(f"planning.yaml: department_map[{i}] ('{dept}') needs 'mrp_controllers'.")
        rules.append(DepartmentRule(dept, mrp, _codes(e, "sap_divisions", i)))
    for i, a in enumerate(rules):
        for j in range(i + 1, len(rules)):
            b = rules[j]
            shared = set(a.mrp_controllers) & set(b.mrp_controllers)
            # An entry without sap_divisions matches every division, so it overlaps with any entry on the same controller.
            div_overlap = not a.sap_divisions or not b.sap_divisions or set(a.sap_divisions) & set(b.sap_divisions)
            if shared and div_overlap:
                raise PlanningConfigError(f"planning.yaml: department_map[{i}] and [{j}] both match MRP controller "
                                          f"{', '.join(sorted(shared))}; a line would get two departments.")
    return tuple(rules)


def parse(doc) -> PlanningConfig:
    if not isinstance(doc, dict):
        raise PlanningConfigError("planning.yaml must be a mapping.")
    for d in _entries(doc, "divisions", ("id", "label")):
        note = d.get("data_note")
        if note is not None and (not isinstance(note, str) or not note.strip()):
            raise PlanningConfigError(f"planning.yaml: divisions entry '{d['id']}': data_note must be non-empty text.")
    divisions = tuple(Division(d["id"], str(d["label"]), str(d["data_note"]).strip() if d.get("data_note") else None)
                      for d in _entries(doc, "divisions", ("id", "label")))
    division_ids = {d.id for d in divisions}

    division_map = doc.get("sap_division_map") or {}
    if not isinstance(division_map, dict):
        raise PlanningConfigError("planning.yaml: sap_division_map must be a mapping of SAP code to division id.")
    for code, div in division_map.items():
        if div not in division_ids:
            raise PlanningConfigError(f"planning.yaml: sap_division_map '{code}' points to unknown division '{div}'. "
                                      f"Valid: {', '.join(sorted(division_ids))}.")

    statuses = []
    for s in _entries(doc, "statuses", ("id", "label", "tone")):
        if s["id"] == SYSTEM_STATUS:
            raise PlanningConfigError(f"planning.yaml: status '{SYSTEM_STATUS}' is reserved for shipped lines.")
        if s["tone"] not in TONES:
            raise PlanningConfigError(f"planning.yaml: status '{s['id']}' has tone '{s['tone']}'. Valid: {', '.join(TONES)}.")
        statuses.append(Status(s["id"], str(s["label"]), s["tone"], bool(s.get("hidden", False))))
    if "planned" not in {s.id for s in statuses}:
        raise PlanningConfigError("planning.yaml: statuses must include 'planned' (the default status of a line).")

    status_ids = {s.id for s in statuses} | {SYSTEM_STATUS}
    sap_map = doc.get("sap_status_map") or {}
    for key in sap_map:
        if key not in status_ids:
            raise PlanningConfigError(f"planning.yaml: sap_status_map names unknown status '{key}'.")

    categories = tuple(Category(c["id"], str(c["label"])) for c in _entries(doc, "delay_categories", ("id", "label")))
    category_ids = {c.id for c in categories}
    reasons = []
    for r in _entries(doc, "delay_reasons", ("id", "label", "category")):
        if r["category"] not in category_ids:
            raise PlanningConfigError(f"planning.yaml: delay reason '{r['id']}' has category '{r['category']}' which is "
                                      f"not defined in delay_categories ({', '.join(sorted(category_ids))}).")
        counts = r.get("counts_as_production_delay", True)
        if not isinstance(counts, bool):
            raise PlanningConfigError(f"planning.yaml: delay reason '{r['id']}': counts_as_production_delay must be true or false.")
        reasons.append(Reason(r["id"], str(r["label"]), r["category"], counts))
    by_id = {r.id: r for r in reasons}
    for must in ("customer-clearance", "insufficient-customer-data"):
        if must in by_id and by_id[must].counts:
            raise PlanningConfigError(f"planning.yaml: delay reason '{must}' must have counts_as_production_delay: false "
                                      "(it is not a production delay, see the spreadsheet).")

    grace = doc.get("delay_grace_weeks", 1.0)
    if isinstance(grace, bool) or not isinstance(grace, (int, float)) or grace < 0:
        raise PlanningConfigError("planning.yaml: delay_grace_weeks must be a number of weeks, 0 or more.")
    emails = doc.get("notify_emails") or []
    if not isinstance(emails, list) or any(not isinstance(e, str) or not _EMAIL.match(e) for e in emails):
        bad = [e for e in emails if not isinstance(e, str) or not _EMAIL.match(e)] if isinstance(emails, list) else emails
        raise PlanningConfigError(f"planning.yaml: notify_emails must be a list of email addresses (bad: {bad}).")
    dept_rules = _department_map(doc, division_ids)
    release_map = doc.get("sap_release_status_map") or {}
    if not isinstance(release_map, dict):
        raise PlanningConfigError("planning.yaml: sap_release_status_map must map a SAP code to a status id.")
    for code, sid in release_map.items():
        if sid not in status_ids or sid == SYSTEM_STATUS:
            raise PlanningConfigError(f"planning.yaml: sap_release_status_map '{code}' names unknown status '{sid}'.")
    basis = doc.get("sales_value_basis", "total_basic")
    if basis not in SALES_BASES:
        raise PlanningConfigError(f"planning.yaml: sales_value_basis must be one of {', '.join(SALES_BASES)}, got '{basis}'.")
    on_track = doc.get("achievement_on_track_percent", 95)
    if isinstance(on_track, bool) or not isinstance(on_track, (int, float)) or not 0 <= on_track <= 100:
        raise PlanningConfigError("planning.yaml: achievement_on_track_percent must be a number from 0 to 100.")
    stock_raw = doc.get("stock_customers") or []
    if not isinstance(stock_raw, list) or not all(isinstance(c, str) and c.strip() for c in stock_raw):
        raise PlanningConfigError("planning.yaml: stock_customers must be a list of customer id strings.")
    stock = tuple(c.strip() for c in stock_raw)
    remark_raw = doc.get("remark_options") or []
    if (not isinstance(remark_raw, list) or not all(isinstance(r, str) and r.strip() for r in remark_raw)
            or len({r.strip().lower() for r in remark_raw}) != len(remark_raw)):
        raise PlanningConfigError("planning.yaml: remark_options must be a list of unique, non-empty texts.")
    remark_options = tuple(r.strip() for r in remark_raw)
    mat_raw = doc.get("material_controller_map") or {}
    if not isinstance(mat_raw, dict) or not all(isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
                                                for k, v in mat_raw.items()):
        raise PlanningConfigError("planning.yaml: material_controller_map must map a material code to an MRP controller code.")
    mat_map = {k.strip(): v.strip() for k, v in mat_raw.items()}
    excl_raw = doc.get("excluded_billing_types") or []
    if not isinstance(excl_raw, list) or not all(isinstance(t, str) and t.strip() for t in excl_raw):
        raise PlanningConfigError("planning.yaml: excluded_billing_types must be a list of billing type codes.")
    excluded_types = tuple(t.strip() for t in excl_raw)
    tag = str(doc.get("dispatch_tag_label") or "SL10")
    return PlanningConfig(divisions, {str(k): v for k, v in division_map.items()}, tuple(statuses), dict(sap_map),
                          categories, tuple(reasons), float(grace), tag, tuple(emails), dept_rules,
                          {str(k): v for k, v in release_map.items()}, basis, float(on_track), stock, remark_options,
                          mat_map, excluded_types)


def load_file(path: Path = CONFIG_FILE) -> PlanningConfig:
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PlanningConfigError(f"Planning configuration not found: {path}") from None
    except yaml.YAMLError as exc:
        raise PlanningConfigError(f"planning.yaml is not valid YAML: {exc}") from None
    return parse(doc)


@lru_cache(maxsize=1)
def get() -> PlanningConfig:
    """The planning configuration, loaded once. Raises PlanningConfigError (the server refuses to start)."""
    return load_file()


def reload() -> PlanningConfig:
    get.cache_clear()
    return get()
