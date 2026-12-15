"""Personas: what a signed-in person may see. Definitions are data (config/personas.yaml, then the database),
validated against the code-owned catalog (personas_catalog.py).

`Persona`, `View`, `UI_TOOLS`, `PERSONAS`, `current_persona()` keep their shapes so routers and the assistant
are unchanged. `current_persona()` resolves the identity through app/auth (session cookie), or the simulated
`X-Persona` header when AUTH_MODE=demo.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Callable

from fastapi import Header, Request

from . import persona_config
from .personas_catalog import COMMON_DATA_TOOLS, UI_TOOLS, VIEWS  # noqa: F401  (re-exported)

log = logging.getLogger("personas")


@dataclass(frozen=True)
class View:
    id: str
    label: str
    path: str
    entity: str  # source name: orders | billing | production-orders
    kind: str  # dashboard | table
    description: str  # used in the assistant's UI map
    group: str | None = None  # sidebar group
    icon: str = "dashboard"
    status: str = "active"  # active | coming-soon


@dataclass(frozen=True)
class Persona:
    id: str
    name: str
    role: str
    initials: str
    description: str
    views: tuple[View, ...]
    query_tool: str
    assistant_text: str
    scope: dict = field(default_factory=dict)  # {"plants": [...]} or {} for everything
    scope_label: str = "All data"
    audience: str = "management"
    assistant_template: str = ""  # assistant_text with {name} and {scope_phrase} placeholders, kept for effective_persona
    capabilities: tuple[str, ...] = ()  # plan-edit | delay-edit | email-reports
    requires_user_scope: bool = False  # fails closed: without the user's own departments, no data is shown

    @property
    def home(self) -> str:
        return self.views[0].path

    @property
    def active_views(self) -> tuple[View, ...]:
        """Views with a page behind them (coming-soon items only appear in the sidebar)."""
        return tuple(v for v in self.views if v.status != "coming-soon")

    @property
    def entities(self) -> list[str]:
        return list(dict.fromkeys(v.entity for v in self.active_views))

    @property
    def primary_entity(self) -> str:
        return self.views[0].entity

    @property
    def tools(self) -> list[str]:
        return UI_TOOLS + COMMON_DATA_TOOLS + [self.query_tool]

    def view(self, view_id: str) -> View | None:
        return next((v for v in self.views if v.id == view_id), None)

    def public(self) -> dict:
        """Safe to show on the login page: no scope details, no prompts."""
        return {"id": self.id, "name": self.name, "role": self.role, "initials": self.initials,
                "description": self.description, "home": self.home}

    def profile(self) -> dict:
        """Returned to the logged-in persona so the shell can build navigation."""
        return {**self.public(), "scopeLabel": self.scope_label, "entities": self.entities, "tools": self.tools,
                "capabilities": list(self.capabilities), "audience": self.audience,
                "views": [{"id": v.id, "label": v.label, "path": v.path, "entity": v.entity, "kind": v.kind,
                           "group": v.group, "icon": v.icon, "status": v.status} for v in self.views]}


# ---------------------------------------------------------------------------------- building personas
def initials_of(name: str) -> str:
    parts = [p for p in name.replace("-", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def scope_phrase(scope: dict) -> str:
    plants = scope.get("plants") if scope else None
    divisions = scope.get("divisions") if scope else None
    if plants:
        return f"plant {plants[0]}" if len(plants) == 1 else f"plants {', '.join(plants)}"
    if divisions:
        return f"division {divisions[0]}" if len(divisions) == 1 else f"divisions {', '.join(divisions)}"
    return "all data"


def scope_label_for(scope: dict, fallback: str = "All data") -> str:
    plants = scope.get("plants") if scope else None
    divisions = scope.get("divisions") if scope else None
    if plants:
        return f"Plant {plants[0]}" if len(plants) == 1 else f"Plants {', '.join(plants)}"
    if divisions:
        return " · ".join(divisions)
    return fallback


def _fill(text: str, name: str, scope: dict) -> str:
    return text.replace("{name}", name).replace("{scope_phrase}", scope_phrase(scope))


def persona_from_config(cfg: persona_config.PersonaConfig) -> Persona:
    """The persona as shown with no particular user (demo picker, and the base for real users)."""
    from .personas_catalog import VIEWS as catalog_views
    name = cfg.demo_name or cfg.role
    return Persona(
        id=cfg.id, name=name, role=cfg.role, initials=initials_of(name), description=cfg.description,
        views=tuple(View(v.id, v.label, v.path, v.entity, v.kind, v.description, v.group, v.icon, v.status)
                    for v in (catalog_views[i] for i in cfg.views)),
        query_tool=cfg.query_tool, assistant_text=_fill(cfg.assistant_text, name, cfg.default_scope),
        scope=dict(cfg.default_scope), scope_label=cfg.scope_label, audience=cfg.audience,
        assistant_template=cfg.assistant_text, capabilities=cfg.capabilities,
        requires_user_scope=cfg.requires_user_scope)


def effective_persona(base: Persona, display_name: str, user_scope: dict | None) -> Persona:
    """The persona a particular user sees: their name, their own scope if they have one (design D9)."""
    scope = dict(user_scope) if user_scope else dict(base.scope)
    label = scope_label_for(user_scope, base.scope_label) if user_scope else base.scope_label
    if base.requires_user_scope and not (user_scope or {}).get("divisions"):
        scope = {"divisions": []}  # fail closed: an empty department list means no data, never all data
        label = "No departments"
    return dataclasses.replace(base, name=display_name, initials=initials_of(display_name), scope=scope,
                               scope_label=label,
                               assistant_text=_fill(base.assistant_template or base.assistant_text, display_name, scope))


# ----------------------------------------------------------------------------------------- registry
class PersonaStartupError(RuntimeError):
    pass


class PersonaRegistry:
    """Personas loaded from a PersonaRepository, cached for `ttl` seconds, validated on every load."""

    def __init__(self, repo, seed_path=persona_config.DEV_SEED_FILES, ttl: float = 60.0,
                 monotonic: Callable[[], float] = time.monotonic, seed_on_empty: bool = True):
        """`seed_on_empty=False` (BigQuery mode): the YAML is only ever loaded by `import-personas`; an empty or unreadable
        table leaves the registry unavailable, and sign-in answers 503 instead of guessing roles."""
        self._repo, self._seed_path, self._ttl, self._monotonic = repo, seed_path, ttl, monotonic
        self._seed_on_empty = seed_on_empty
        self._last_good: dict[str, Persona] = {}
        self.unavailable_reason: str | None = None
        self._cache: dict[str, Persona] | None = None
        self._loaded_at = 0.0
        self.skipped: dict[str, list[str]] = {}

    def seed_if_empty(self) -> bool:
        if self._repo.count():
            self.add_missing()
            return False
        self.import_items(persona_config.load_seed(self._seed_path))
        return True

    def add_missing(self) -> list[str]:
        """SQLite mode: add seed personas the database does not have yet (for example `management`, added to the YAML
        after the database was first seeded). Existing personas are never changed. Returns the ids added."""
        have = {str(r.get("id")) for r in self._repo.list()}
        added = []
        try:
            seeds = persona_config.load_seed(self._seed_path)
        except persona_config.PersonaConfigError as exc:  # the database already has personas: never fail startup here
            log.warning("Seed personas not read, nothing added: %s", exc)
            return added
        for item in seeds:
            if str(item.get("id")) in have or persona_config.validate(item):
                continue
            self._repo.save(persona_config.parse(item).to_dict())
            added.append(str(item.get("id")))
        if added:
            log.info("Added personas missing from the database: %s", ", ".join(added))
            self.invalidate()
        return added

    def import_items(self, items: list[dict]) -> None:
        """Validate every item first; save only if all are valid."""
        errors = [e for item in items for e in persona_config.validate(item)]
        if errors:
            raise persona_config.PersonaConfigError(errors)
        for item in items:
            self._repo.save(persona_config.parse(item).to_dict())
        self.invalidate()

    def save(self, item: dict) -> persona_config.PersonaConfig:
        cfg = persona_config.parse(item)
        self._repo.save(cfg.to_dict())
        self.invalidate()
        return cfg

    def invalidate(self) -> None:
        self._cache = None

    def _load(self) -> dict[str, Persona]:
        out, skipped = {}, {}
        for raw in self._repo.list():
            errors = persona_config.validate(raw)
            pid = str(raw.get("id", "?"))
            if errors:
                skipped[pid] = errors
                if pid in self._last_good:  # an edit that does not validate never takes a role away: keep the last good one
                    out[pid] = self._last_good[pid]
                    log.warning("Persona %s is invalid (%s); keeping its last valid version.", pid, "; ".join(errors))
                else:
                    log.error("Persona skipped (invalid): %s", "; ".join(errors))
                continue
            out[pid] = persona_from_config(persona_config.parse(raw))
        self.skipped = skipped
        self._last_good = dict(out)
        return out

    @property
    def available(self) -> bool:
        """False when no valid persona can be read (BigQuery mode only): sign-in is then refused with 503."""
        try:
            return bool(self.all())
        except Exception:  # noqa: BLE001
            return False

    def all(self) -> dict[str, Persona]:
        now = self._monotonic()
        if self._cache is None or now - self._loaded_at >= self._ttl:
            self._cache, self._loaded_at = self._load(), now
        return self._cache

    def get(self, persona_id: str) -> Persona | None:
        return self.all().get(persona_id)

    def audience_of(self, persona_id: str) -> str | None:
        persona = self.get(persona_id)
        return persona.audience if persona else None

    def raw(self) -> list[dict]:
        return self._repo.list()

    def startup_check(self) -> None:
        """Seed if needed and refuse to start when no valid persona exists (fail closed). Without seeding (BigQuery mode) the
        server still starts, but stays unavailable for sign-in until valid personas are imported."""
        if not self._seed_on_empty:
            try:
                valid = self.all()
                self.unavailable_reason = None if valid else "No personas are stored. Run `python -m app.auth.cli import-personas config/personas.yaml`."
            except Exception as exc:  # noqa: BLE001
                self.unavailable_reason = f"Personas could not be read: {type(exc).__name__}"
            if self.unavailable_reason:
                log.error("Sign-in is unavailable: %s", self.unavailable_reason)
            return
        try:
            self.seed_if_empty()
        except persona_config.PersonaConfigError as exc:
            raise PersonaStartupError(f"Cannot load the seed personas: {exc}") from exc
        valid = self.all()
        if not valid:
            detail = "; ".join(f"{pid}: {', '.join(errs)}" for pid, errs in self.skipped.items()) or "none stored"
            raise PersonaStartupError(f"No valid personas. Fix them with the admin API or "
                                      f"`python -m app.auth.cli import-personas`. ({detail})")


def registry() -> PersonaRegistry:
    from .auth.container import current_container
    return current_container().personas


class _LazyPersonas(Mapping):
    """`PERSONAS[id]` and iteration keep working, backed by the registry."""

    def __getitem__(self, key: str) -> Persona:
        return registry().all()[key]

    def __iter__(self):
        return iter(registry().all())

    def __len__(self) -> int:
        return len(registry().all())


PERSONAS: Mapping[str, Persona] = _LazyPersonas()


def current_persona(request: Request, x_persona: str | None = Header(default=None)) -> Persona:
    """FastAPI dependency: the effective persona of whoever is making the request (see app/auth/deps.py)."""
    from .auth.deps import resolve_persona
    return resolve_persona(request, x_persona)
