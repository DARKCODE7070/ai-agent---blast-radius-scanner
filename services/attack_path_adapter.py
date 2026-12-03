"""Attack-path adapter: calls attack_path.attack_path_finder and attack_path_scorer.

Scores and order come straight from the team's scorer. The only thing done here
is sorting by that score (highest first) and turning edge tuples into JSON.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import networkx as nx

from attack_path import attack_path_finder, attack_path_scorer


def ranked_paths(graph: nx.MultiDiGraph) -> dict[str, Any]:
    groups = attack_path_finder(graph)
    found = []
    errors = 0
    order = 0
    for group_key, group in groups.items():
        for path in group["paths"]:
            try:
                score = attack_path_scorer(graph, path)
            except Exception:          # e.g. a resource without sensitivity
                score = None
                errors += 1
            found.append((score, order, group_key, path))
            order += 1

    # Highest score first; ties keep the finder's own order. Unscorable paths last.
    found.sort(key=lambda t: (t[0] is None, -(t[0] or 0), t[1]))

    paths = []
    for rank, (score, _order, group_key, path) in enumerate(found, start=1):
        steps = []
        for u, v, key in path:
            attrs = graph.edges[u, v, key]
            steps.append({
                "source": u,
                "target": v,
                "key": key,
                "edge": f"{u}|{v}|{key}",
                "tool": attrs.get("tool_name"),
                "access": attrs.get("access"),
                "requires_human_approval": bool(attrs.get("requires_human_approval")),
                "irreversibility": attrs.get("irreversibility"),
            })
        nodes = [path[0][0]] + [v for _u, v, _k in path]
        paths.append({
            "id": f"p{rank}",
            "rank": rank,
            "score": score,
            "group": group_key,
            "entry": path[0][0],
            "target": path[-1][1],
            "nodes": nodes,
            "agents": [n for n in nodes if graph.nodes[n].get("type") == "agent"],
            "steps": steps,
            "edges": [s["edge"] for s in steps],
            "entry_trust": graph.nodes[path[0][0]].get("data_trust"),
            "target_sensitivity": graph.nodes[path[-1][1]].get("sensitivity"),
            "approvals": sum(1 for s in steps if s["requires_human_approval"]),
        })
    return {"paths": paths, "overview": overview(paths), "unscorable": errors}


def overview(paths: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [p for p in paths if p["score"] is not None]
    if not scored:
        return {"count": len(paths), "worst": None, "entries": 0, "targets": 0,
                "top_targets": [], "untrusted_entries": 0}
    targets = Counter(p["target"] for p in scored)
    edge_use = Counter(e for p in scored for e in p["edges"])
    return {
        "count": len(paths),
        "worst": scored[0]["score"],
        "median": sorted(p["score"] for p in scored)[len(scored) // 2],
        "entries": len({p["entry"] for p in scored}),
        "untrusted_entries": len({p["entry"] for p in scored if p["entry_trust"] == "untrusted"}),
        "targets": len(targets),
        "top_targets": [{"id": t, "paths": n} for t, n in targets.most_common(3)],
        "busiest_edges": [{"edge": e, "paths": n} for e, n in edge_use.most_common(3)],
    }
