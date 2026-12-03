"""Adapts the engine's fix plan to the shape expected by the UI.

The engine in ``attack_path.py`` owns candidate selection, scoring, and graph
changes. This module converts its result to UI fields. A provider registered
with ``set_provider`` or exposed by an optional ``auto_fixer.py`` takes
precedence over the built-in engine planner.

External providers return:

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

Before/after graphs shown in the UI are rebuilt with the engine's change and
scoring functions.
"""

from __future__ import annotations

import copy
import importlib
from pathlib import Path
from typing import Any, Callable

import networkx as nx

from attack_path import plan as engine_plan
from services import files, graph_adapter, what_if_adapter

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


def _engine_change_to_ui(item: dict[str, Any], graph: nx.MultiDiGraph) -> dict[str, Any]:
    change = item["change"]
    kind = change["kind"]

    if kind == "modify approval":
        edge = change["edge"]
        category = "approve_read" if graph.edges[edge].get("access") == "read" else "approve_write"
        action = {"type": "approve_edge", "edge": list(edge), "resource": None}
    elif kind == "delete edge":
        action = {"type": "remove_edge", "edge": list(change["edge"]), "resource": None}
        category = "remove_edge"
    elif kind == "modify verification":
        action = {"type": "verify_resource", "edge": None, "resource": change["res_id"]}
        category = "verify_resource"
    else:
        raise ValueError(f"Unsupported engine change kind: {kind!r}.")

    action.update({
        "category": category,
        "cost": item["cost"],
        "reason": item["label"],
    })
    if "worst_score_after" in item:
        action["worst_after"] = item["worst_score_after"]
    return action


def _engine_provider(
    graph: nx.MultiDiGraph,
    budget: int,
    costs: dict[str, int],
) -> dict[str, Any]:
    engine_costs = {
        "approval_read": costs["approve_read"],
        "approval_write": costs["approve_write"],
        "verification": costs["verify_resource"],
        "edge_removal": costs["remove_edge"],
    }
    plan_result = engine_plan(graph, budget=budget, costs=engine_costs)
    return {
        "steps": [
            _engine_change_to_ui(item, graph)
            for item in plan_result["completed_changes"]
        ],
        "alternatives": [
            _engine_change_to_ui(item, graph)
            for item in plan_result["alternatives"]
        ],
        "total_cost": plan_result["total_cost"],
        "worst_before": plan_result["initial_analysis"]["worst_score"],
        "worst_after": plan_result["final_analysis"]["worst_score"],
    }


def real_provider() -> Provider | None:
    if _provider is not None:
        return _provider
    try:
        module = importlib.import_module("auto_fixer")
    except ModuleNotFoundError:
        return _engine_provider
    fn = getattr(module, "auto_fix", None)
    return fn if callable(fn) else _engine_provider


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
    original = graph_adapter.build(data)
    provider = real_provider()

    if provider is not None:
        result = provider(copy.deepcopy(original), budget, dict(COSTS))
        source = "engine" if provider is _engine_provider else "teammate"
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
