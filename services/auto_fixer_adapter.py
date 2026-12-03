"""Auto-fixer adapter.

The fix-search algorithm belongs to the attack-path team and is not in the
repository yet. This adapter defines the contract the UI renders, and looks for
a real implementation in this order:

1. a provider registered with `set_provider(fn)` (used by tests and integrations)
2. a module `auto_fixer.py` in the project root exposing
   `auto_fix(graph, budget, costs) -> dict`
3. only if the caller explicitly asks for it: the clearly labelled demo plan in
   `demo_data/auto_fixer_demo.json`. Its *fix sequence* is hand-written sample data
   for UI development. It is never presented as an optimisation result.

Expected return value of `auto_fix` (all keys are passed to the UI unchanged):

    {
      "steps": [            # the chosen fixes, in the order they are applied
        {"type": "approve_edge" | "remove_edge" | "verify_resource",
         "edge": [source, target, tool] | None,
         "resource": "resource_id" | None,
         "category": "approve_write" | "approve_read" | "verify_resource" | "remove_edge",
         "cost": 1, "worst_after": 12.3, "reason": "..."}
      ],
      "alternatives": [ ...same shape, fixes that were considered but not chosen... ],
      "total_cost": 4,
      "worst_before": 47.4,
      "worst_after": 9.1
    }

Whatever the provider returns, the before/after graphs shown in the UI are
rebuilt here with the real `attack_path_modifier` and scorer.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any, Callable

import networkx as nx

from services import files, what_if_adapter

# Backend-defined costs, shown in the UI and passed to the algorithm.
COSTS: dict[str, int] = {
    "approve_write": 1,
    "approve_read": 2,
    "verify_resource": 3,
    "remove_edge": 5,
}
CATEGORY_LABELS = {
    "approve_write": "Approval on a write",
    "approve_read": "Approval on a read",
    "verify_resource": "Verify a resource",
    "remove_edge": "Remove a permission",
}

DEMO_FILE = Path(__file__).resolve().parent.parent / "demo_data" / "auto_fixer_demo.json"

Provider = Callable[[nx.MultiDiGraph, int, dict[str, int]], dict[str, Any]]
_provider: Provider | None = None


def set_provider(fn: Provider | None) -> None:
    global _provider
    _provider = fn


def real_provider() -> Provider | None:
    if _provider is not None:
        return _provider
    try:
        module = importlib.import_module("auto_fixer")
    except ModuleNotFoundError:
        return None
    fn = getattr(module, "auto_fix", None)
    return fn if callable(fn) else None


def status() -> dict[str, Any]:
    return {
        "available": real_provider() is not None,
        "costs": COSTS,
        "labels": CATEGORY_LABELS,
        "demo_available": DEMO_FILE.exists(),
    }


def _demo_plan(data: dict[str, Any], budget: int) -> dict[str, Any] | None:
    if not DEMO_FILE.exists():
        return None
    plans = files.read_json(DEMO_FILE).get("plans", {})
    plan = plans.get(data.get("scenario", {}).get("id"))
    if plan is None:
        return None
    steps, spent = [], 0
    for step in plan["steps"]:
        cost = COSTS[step["category"]]
        if spent + cost > budget:
            break
        steps.append({**step, "cost": cost})
        spent += cost
    alternatives = [{**alt, "cost": COSTS[alt["category"]]} for alt in plan.get("alternatives", [])]
    return {"steps": steps, "alternatives": alternatives, "total_cost": spent}


def run(data: dict[str, Any], budget: int, demo: bool = False) -> dict[str, Any]:
    original = what_if_adapter.graph_adapter.build(data)
    provider = real_provider()

    if provider is not None:
        result = provider(what_if_adapter.copy.deepcopy(original), budget, dict(COSTS))
        source = "teammate"
    elif demo:
        result = _demo_plan(data, budget)
        source = "demo"
        if result is None:
            return {"available": False, "provider": "demo", "demo": True,
                    "message": "There is no demo plan for this system."}
    else:
        return {"available": False, "provider": None, "demo": False, **status(),
                "message": "The auto-fixer algorithm has not been added to the project yet."}

    actions = [{k: s.get(k) for k in ("type", "edge", "resource")} for s in result.get("steps", [])]
    comparison = what_if_adapter.compare(data, actions)
    return {
        "available": True,
        "provider": source,
        "demo": source == "demo",
        "budget": budget,
        "costs": COSTS,
        "labels": CATEGORY_LABELS,
        "result": result,                 # passed through unchanged
        "comparison": comparison,         # rebuilt with the real modifier + scorer
    }
