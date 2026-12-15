"""Top-bar search (management shell): customers and order lines in the caller's scope. Read-only, plain substring
matching (no patterns, no SQL), at most 8 of each."""

from __future__ import annotations

from .lines import Loaded
from .services import Scope, error, scoped

MIN_LEN, MAX_LEN, LIMIT = 2, 50, 8


def search(loaded: Loaded, scope: Scope, q: str | None) -> dict:
    text = (q or "").strip()
    if not MIN_LEN <= len(text) <= MAX_LEN:
        raise error(422, f"q must be {MIN_LEN} to {MAX_LEN} characters")
    needle = text.lower()
    cfg = loaded.cfg
    from .pages import customer_options
    visible = scoped(loaded.lines, scope)
    customers = customer_options([l for l in visible if needle in l.customer_name.lower() or needle in l.customer_id.lower()],
                                 cfg.division_label)
    lines = []
    for l in visible:
        if len(lines) < LIMIT and (needle in l.src.sales_order.lower() or needle in l.src.material.lower()
                                   or needle in l.src.product.lower()):
            lines.append({"lineId": l.line_id, "soLine": f"{l.src.sales_order}/{l.src.item}", "customer": l.customer_name,
                          "material": l.src.material, "description": l.src.product, "division": l.division})
    ranked = sorted(customers.values(), key=lambda c: (not c["name"].lower().startswith(needle), c["name"].lower()))
    return {"q": text, "customers": ranked[:LIMIT], "lines": lines}
