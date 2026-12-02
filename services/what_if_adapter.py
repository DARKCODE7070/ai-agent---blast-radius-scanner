"""What-if adapter: maps UI actions onto attack_path.attack_path_modifier.

The modifier works on its own copy of the graph; we also pass it a deep copy, so
the original graph (and the file it came from) can never change.
"""

from __future__ import annotations

import copy
from typing import Any

import networkx as nx

from attack_path import attack_path_modifier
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


def to_modifications(actions: list[dict[str, Any]]) -> list[tuple]:
    mods = []
    for action in actions:
        kind = action.get("type")
        if kind == "approve_edge":
            mods.append(("modify approval", _edge(action.get("edge")), True))
        elif kind == "remove_edge":
            mods.append(("remove edge", _edge(action.get("edge"))))
        elif kind == "verify_resource":
            resource = action.get("resource")
            if not isinstance(resource, str):
                raise WhatIfError("verify_resource needs a resource id.")
            mods.append(("modify verification", resource, "verified"))
        else:
            raise WhatIfError(f"Unknown action '{kind}'.")
    return mods


def apply(graph: nx.MultiDiGraph, actions: list[dict[str, Any]]) -> nx.MultiDiGraph:
    if not actions:
        return copy.deepcopy(graph)
    result = attack_path_modifier(copy.deepcopy(graph), to_modifications(actions))
    if result == -1 or not isinstance(result, nx.MultiDiGraph):
        raise WhatIfError("The modifier rejected one of the changes (unknown edge or resource?).")
    return result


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
