"""The seed file (config/department_members.yaml) and the idempotent push plan."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import yaml

from .models import MemberRow, problem

SEED_FILE = Path(__file__).resolve().parent.parent.parent / "config" / "department_members.yaml"
SEED_TAG = "seed-file"
_ALLOWED = {"email", "name", "department", "role", "active"}


class SeedError(ValueError):
    pass


def load_seed(path: Path | str = SEED_FILE) -> list[MemberRow]:
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SeedError(f"Seed file not found: {path}") from None
    except yaml.YAMLError as exc:
        raise SeedError(f"Seed file is not valid YAML: {exc}") from None
    items = doc.get("members") if isinstance(doc, dict) else None
    if not isinstance(items, list) or not items:
        raise SeedError(f"{path} must contain a non-empty 'members:' list.")
    rows = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise SeedError(f"members[{i}] must be an object.")
        extra = sorted(set(item) - _ALLOWED)
        if extra:
            raise SeedError(f"members[{i}]: unknown field {', '.join(extra)}. Allowed: {', '.join(sorted(_ALLOWED))}.")
        rows.append(MemberRow(str(item.get("email", "")), str(item.get("name", "")), str(item.get("department", "")),
                              str(item.get("role", "planner")), bool(item.get("active", True))).normalised())
    return rows


@dataclass
class PushPlan:
    inserts: list[MemberRow] = field(default_factory=list)
    updates: list[MemberRow] = field(default_factory=list)
    deactivations: list[MemberRow] = field(default_factory=list)
    unchanged: int = 0
    invalid: list[tuple[MemberRow, str]] = field(default_factory=list)

    @property
    def writes(self) -> list[MemberRow]:
        return self.inserts + self.updates + self.deactivations

    @property
    def changed(self) -> bool:
        return bool(self.writes)


def plan_push(existing: list[MemberRow], seed: list[MemberRow], valid_departments, now: datetime,
              deactivate_missing: bool = False) -> PushPlan:
    """Compare the seed file with the table on (email, department). Rows only in the table are left alone unless
    `deactivate_missing`, which sets them inactive (never deletes). Unchanged rows are not rewritten."""
    plan = PushPlan()
    have = {r.normalised().key(): r.normalised() for r in existing}
    seen = set()
    for raw in seed:
        row = raw.normalised()
        why = problem(row, valid_departments)
        if why:
            plan.invalid.append((row, why))
            continue
        seen.add(row.key())
        stamped = replace(row, updated_at=now, updated_by=SEED_TAG)
        current = have.get(row.key())
        if current is None:
            plan.inserts.append(stamped)
        elif current.same_content(row):
            plan.unchanged += 1
        else:
            plan.updates.append(stamped)
    if deactivate_missing:
        for key, current in have.items():
            if key not in seen and current.active:
                plan.deactivations.append(replace(current, active=False, updated_at=now, updated_by=SEED_TAG))
    return plan
