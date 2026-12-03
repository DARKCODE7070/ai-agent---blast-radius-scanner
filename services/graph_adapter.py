"""Graph adapter: output_from_llm.json -> graph_builder.build_agent_graph -> JSON for the UI.

The graph is built only by the team's `build_agent_graph` (a networkx MultiDiGraph).
This module just reads it out: nodes and every parallel edge (keyed by tool name).
Node placement is presentation only and happens in the browser (static/js/graph.js).
"""

from __future__ import annotations

from typing import Any

import networkx as nx

from attack_path import PROTECTED_EDGES
from graph_builder import build_agent_graph
from schemas import Output
from services import files

SOURCES = {
    "latest": {"file": "output_from_llm.json", "label": "Latest analysis",
               "hint": "output_from_llm.json, written by workflow.py submit", "strict": True},
    "sample": {"file": "sample.json", "label": "Sample system",
               "hint": "sample.json, the attack-path team's test system", "strict": False},
}


class SourceError(ValueError):
    pass


def list_sources() -> list[dict[str, Any]]:
    out = []
    for key, meta in SOURCES.items():
        path = files.paths.root / meta["file"]
        entry = {"id": key, **meta, "available": path.exists()}
        if path.exists():
            try:
                raw = files.read_json(path)
                entry["title"] = raw.get("scenario", {}).get("title")
                entry["updated"] = path.stat().st_mtime
                entry["schema_ok"] = _schema_ok(raw)
                if meta["strict"] and not entry["schema_ok"]:
                    entry["available"] = False
                    entry["problem"] = "does not match the Output schema"
            except Exception:
                entry["available"] = False
                entry["problem"] = "could not be read"
        out.append(entry)
    return out


def load_source(source: str) -> dict[str, Any]:
    """Read and validate an Output-shaped file. The file itself is never modified."""
    meta = SOURCES.get(source)
    if meta is None:
        raise SourceError(f"Unknown source '{source}'.")
    path = files.paths.root / meta["file"]
    if not path.exists():
        raise SourceError(f"{meta['file']} does not exist yet. Run an analysis first.")
    raw = files.read_json(path)
    if meta["strict"]:
        Output.model_validate(raw)   # contract check; we keep the raw dict for the builder
    return raw


def _schema_ok(raw: Any) -> bool:
    try:
        Output.model_validate(raw)
        return True
    except Exception:
        return False


def build(data: dict[str, Any]) -> nx.MultiDiGraph:
    graph = build_agent_graph(data)
    for edge in graph.edges(keys=True):
        if edge in PROTECTED_EDGES:
            graph.edges[edge]["protected"] = True
    return graph


def serialize(graph: nx.MultiDiGraph, data: dict[str, Any] | None = None) -> dict[str, Any]:
    agents_meta = {a["name"]: a for a in (data or {}).get("agents", [])}
    nodes = []
    for node, attrs in graph.nodes(data=True):
        item = {
            "id": node,
            "type": attrs.get("type", "resource"),
            "name": attrs.get("name"),
            "in": graph.in_degree(node),
            "out": graph.out_degree(node),
        }
        if item["type"] == "resource":
            item["sensitivity"] = attrs.get("sensitivity")
            item["data_trust"] = attrs.get("data_trust")
        else:
            meta = agents_meta.get(node, {})
            item["description"] = meta.get("description")
            item["tool_count"] = len(meta.get("tools", []))
        nodes.append(item)

    edges = []
    for u, v in sorted({(u, v) for u, v, _ in graph.edges(keys=True)}):
        keys = list(graph[u][v].keys())
        for index, key in enumerate(keys):
            attrs = graph[u][v][key]
            edges.append({
                "id": f"{u}|{v}|{key}",
                "source": u,
                "target": v,
                "key": key,
                "tool": attrs.get("tool_name"),
                "access": attrs.get("access"),
                "irreversibility": attrs.get("irreversibility"),
                "requires_human_approval": bool(attrs.get("requires_human_approval")),
                "protected": bool(attrs.get("protected")),
                "parallel_index": index,
                "parallel_count": len(keys),
            })

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "agents": sum(1 for n in nodes if n["type"] == "agent"),
            "resources": sum(1 for n in nodes if n["type"] != "agent"),
            "edges": len(edges),
            "parallel_groups": sum(1 for u, v in {(e["source"], e["target"]) for e in edges}
                                   if len(graph[u][v]) > 1),
        },
    }
