from __future__ import annotations

from collections import Counter
from typing import Any

import networkx as nx

from attack_path import find_paths, score_path


def ranked_paths(graph: nx.MultiDiGraph) -> dict[str, Any]:
    found = []
    errors = 0
    for order, path in enumerate(find_paths(graph)):
        try:
            score = score_path(graph, path)
        except KeyError:
            score = None
            errors += 1
        group_key = f"{path.source}->{path.target}"
        found.append((score, order, group_key, path))

    # Highest score first; ties keep the finder's own order. Unscorable paths last.
    found.sort(key=lambda t: (t[0] is None, -(t[0] or 0), t[1]))

    paths = []
    for rank, (score, _order, group_key, path) in enumerate(found, start=1):
        steps = []
        for u, v, key in path.attack_path:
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
        nodes = [path.source] + [v for _u, v, _k in path.attack_path]
        paths.append({
            "id": f"p{rank}",
            "rank": rank,
            "score": score,
            "group": group_key,
            "entry": path.source,
            "target": path.target,
            "nodes": nodes,
            "agents": [n for n in nodes if graph.nodes[n].get("type") == "agent"],
            "steps": steps,
            "edges": [s["edge"] for s in steps],
            "entry_trust": graph.nodes[path.source].get("data_trust"),
            "target_sensitivity": graph.nodes[path.target].get("sensitivity"),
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
