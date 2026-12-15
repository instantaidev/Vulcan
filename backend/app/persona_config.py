"""Persona configuration: parse, validate against the catalog, load from YAML. Fails closed with clear messages."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import personas_catalog as catalog

SEED_FILE = Path(__file__).resolve().parent.parent / "config" / "personas.yaml"  # the production role list
# FUN-002 (10 Dec 2026): the SAP-sandbox demo roles; seeded only into the in-memory store (tests, laptop demo)
SANDBOX_FILE = SEED_FILE.with_name("personas.sandbox.yaml")
DEV_SEED_FILES = (SANDBOX_FILE, SEED_FILE)  # this order keeps the roles in their original order
_ID = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
_ALLOWED = {"id", "role", "demo_name", "description", "audience", "views", "query_tool", "default_scope",
            "scope_label", "assistant_text", "capabilities", "requires_user_scope"}
_REQUIRED = ("id", "role", "description", "audience", "views", "query_tool", "assistant_text")


class PersonaConfigError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


@dataclass(frozen=True)
class PersonaConfig:
    id: str
    role: str
    description: str
    audience: str
    views: tuple[str, ...]
    query_tool: str
    assistant_text: str
    demo_name: str = ""
    default_scope: dict = field(default_factory=dict)
    scope_label: str = "All data"
    capabilities: tuple[str, ...] = ()
    requires_user_scope: bool = False  # fails closed: a user without their own scope sees no data

    def to_dict(self) -> dict:
        out = {"id": self.id, "role": self.role, "demo_name": self.demo_name, "description": self.description,
               "audience": self.audience, "views": list(self.views), "query_tool": self.query_tool,
               "default_scope": dict(self.default_scope), "scope_label": self.scope_label,
               "assistant_text": self.assistant_text, "capabilities": list(self.capabilities)}
        if self.requires_user_scope:
            out["requires_user_scope"] = True
        return out


def validate(data: dict) -> list[str]:
    """Return a list of human-readable problems; empty means valid."""
    if not isinstance(data, dict):
        return ["A persona must be an object."]
    errors: list[str] = []
    pid = data.get("id", "?")
    for key in sorted(set(data) - _ALLOWED):
        errors.append(f"{pid}: unknown field '{key}'. Allowed: {', '.join(sorted(_ALLOWED))}.")
    for key in _REQUIRED:
        if key not in data or data[key] in (None, "", []):
            errors.append(f"{pid}: '{key}' is required." if key != "views" else f"{pid}: a persona needs at least one view.")
    if errors and any("is required" in e or "at least one" in e for e in errors):
        return errors
    if not isinstance(data["id"], str) or not _ID.match(data["id"]):
        errors.append(f"{pid}: id must be lower-case letters, digits and dashes (2-41 characters).")
    for key in ("role", "description", "assistant_text", "demo_name", "scope_label"):
        if key in data and not isinstance(data[key], str):
            errors.append(f"{pid}: '{key}' must be text.")
    if data["audience"] not in catalog.AUDIENCES:
        errors.append(f"{pid}: audience '{data['audience']}' is not valid. Valid: {', '.join(catalog.AUDIENCES)}.")

    views = data["views"]
    if not isinstance(views, list) or not all(isinstance(v, str) for v in views):
        errors.append(f"{pid}: views must be a list of view ids.")
        views = []
    for v in views:
        if v not in catalog.VIEWS:
            errors.append(f"{pid}: unknown view '{v}'. Valid: {', '.join(catalog.VIEWS)}.")
    if len(set(views)) != len(views):
        errors.append(f"{pid}: a view is listed twice.")
    if views and views[0] in catalog.VIEWS and catalog.VIEWS[views[0]].status == "coming-soon":
        errors.append(f"{pid}: The first view cannot be a coming-soon view.")

    tool = data["query_tool"]
    if tool not in catalog.QUERY_TOOLS:
        errors.append(f"{pid}: unknown tool '{tool}'. Valid: {', '.join(catalog.QUERY_TOOLS)}.")
    else:
        wanted = catalog.QUERY_TOOLS[tool]
        for v in views:
            view = catalog.VIEWS.get(v)
            if view and view.entity is not None and view.entity != wanted:  # coming-soon views have no data
                errors.append(f"{pid}: view '{v}' uses the '{view.entity}' data but tool '{tool}' serves '{wanted}'.")

    caps = data.get("capabilities", [])
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        errors.append(f"{pid}: capabilities must be a list of names.")
    else:
        for c in caps:
            if c not in catalog.CAPABILITIES:
                errors.append(f"{pid}: unknown capability '{c}'. Valid: {', '.join(catalog.CAPABILITIES)}.")

    if "requires_user_scope" in data and not isinstance(data["requires_user_scope"], bool):
        errors.append(f"{pid}: requires_user_scope must be true or false.")
    scope = data.get("default_scope", {})
    if not isinstance(scope, dict):
        errors.append(f"{pid}: default_scope must be an object.")
    else:
        errors += [f"{pid}: {e}" for e in validate_scope(scope)]
    return errors


def validate_scope(scope) -> list[str]:
    """Problems with a scope object such as {"plants": ["1710"]} (used for persona defaults and per-user scope)."""
    if scope in (None, {}):
        return []
    if not isinstance(scope, dict):
        return ["scope must be an object."]
    errors = []
    for key, value in scope.items():
        if key not in catalog.SCOPE_KEYS:
            errors.append(f"unknown scope key '{key}'. Valid: {', '.join(catalog.SCOPE_KEYS)}.")
        elif not isinstance(value, list) or not value or not all(isinstance(x, str) and x for x in value):
            errors.append(f"scope '{key}' must be a non-empty list of text values.")
        elif key == "divisions":
            from .planning.config import get as planning_config
            valid = planning_config().division_ids()
            for div in value:
                if div not in valid:
                    errors.append(f"unknown division '{div}'. Valid divisions (planning.yaml): {', '.join(valid)}.")
    return errors


def parse(data: dict) -> PersonaConfig:
    errors = validate(data)
    if errors:
        raise PersonaConfigError(errors)
    return PersonaConfig(
        id=data["id"], role=data["role"], description=data["description"], audience=data["audience"],
        views=tuple(data["views"]), query_tool=data["query_tool"], assistant_text=data["assistant_text"],
        demo_name=data.get("demo_name", ""), default_scope=dict(data.get("default_scope") or {}),
        scope_label=data.get("scope_label") or "All data", capabilities=tuple(data.get("capabilities") or ()),
        requires_user_scope=bool(data.get("requires_user_scope", False)))


def load_yaml(path: Path = SEED_FILE) -> list[dict]:
    try:
        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PersonaConfigError([f"Persona file not found: {path}"]) from None
    except yaml.YAMLError as exc:
        raise PersonaConfigError([f"Persona file is not valid YAML: {exc}"]) from None
    items = doc.get("personas") if isinstance(doc, dict) else None
    if not isinstance(items, list) or not items:
        raise PersonaConfigError([f"{path} must contain a non-empty 'personas:' list."])
    return items


def load_seed(paths) -> list[dict]:
    """The personas of one seed file, or of several (a tuple of paths) in order."""
    if isinstance(paths, (str, Path)):
        return load_yaml(paths)
    return [item for p in paths for item in load_yaml(p)]


def dump_yaml(personas: list[dict]) -> str:
    return yaml.safe_dump({"personas": personas}, sort_keys=False, allow_unicode=True, width=100)
