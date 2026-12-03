"""What-if adapter: maps UI actions onto attack_path.apply_changes.

The engine applies changes to a copy, so the original graph and source file stay unchanged.
"""

from __future__ import annotations

from typing import Any

import networkx as nx

from attack_path import apply_changes
from services import attack_path_adapter, graph_adapter

ACTIONS = {
    "approve_edge": "Require human approval",
    "remove_edge": "Remove tool permission",
    "verify_resource": "Mark resource as verified",
}


class WhatIfError(ValueError):
    pass


def _edge(value: Any) -> tuple[str, str, str]:
    if isinstance(value, str):
        value = value.split("|", 2)
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(isinstance(x, str) for x in value):
        raise WhatIfError("An edge must be [source, target, tool].")
    return tuple(value)  # type: ignore[return-value]


def to_modifications(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mods = []
    for action in actions:
        kind = action.get("type")
        if kind == "approve_edge":
            mods.append({
                "kind": "modify approval",
                "edge": _edge(action.get("edge")),
                "value": True,
            })
        elif kind == "remove_edge":
            mods.append({
                "kind": "delete edge",
                "edge": _edge(action.get("edge")),
            })
        elif kind == "verify_resource":
            resource = action.get("resource")
            if not isinstance(resource, str):
                raise WhatIfError("verify_resource needs a resource id.")
            mods.append({
                "kind": "modify verification",
                "res_id": resource,
                "value": "verified",
            })
        else:
            raise WhatIfError(f"Unknown action '{kind}'.")
    return mods


def apply(graph: nx.MultiDiGraph, actions: list[dict[str, Any]]) -> nx.MultiDiGraph:
    for action in actions:
        if action.get("type") != "remove_edge":
            continue
        edge = _edge(action.get("edge"))
        if graph.has_edge(*edge) and graph.edges[edge].get("protected"):
            raise WhatIfError("Protected Edge cannot be removed")
    modifications = to_modifications(actions)
    try:
        return apply_changes(graph, modifications)
    except (TypeError, ValueError) as error:
        raise WhatIfError(str(error)) from error


def analyse(graph: nx.MultiDiGraph, data: dict[str, Any]) -> dict[str, Any]:
    return {"graph": graph_adapter.serialize(graph, data), **attack_path_adapter.ranked_paths(graph)}


def compare(data: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
    original = graph_adapter.build(data)
    before = analyse(original, data)
    modified = apply(original, actions)
    after = analyse(modified, data)

    before_ids = {_signature(p) for p in before["paths"]}
    after_ids = {_signature(p) for p in after["paths"]}
    b, a = before["overview"].get("worst"), after["overview"].get("worst")
    return {
        "actions": actions,
        "before": before,
        "after": after,
        "delta": {
            "worst_before": b,
            "worst_after": a,
            "change_pct": (round((a or 0) / b * 100 - 100, 1) if b else None),
            "paths_before": len(before["paths"]),
            "paths_after": len(after["paths"]),
            "paths_eliminated": len(before_ids - after_ids),
        },
    }


def _signature(path: dict[str, Any]) -> str:
    return ">".join(path["edges"])
