"""Read-only analysis endpoints: graph, ranked attack paths, what-if, auto-fixer."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import ValidationError

from services import attack_path_adapter, auto_fixer_adapter, graph_adapter, what_if_adapter

router = APIRouter(prefix="/api")


def _load(source: str) -> dict[str, Any]:
    try:
        return graph_adapter.load_source(source)
    except graph_adapter.SourceError as error:
        raise HTTPException(404, {"error": str(error)})
    except ValidationError:
        raise HTTPException(422, {"error": "The file does not match the Output schema."})


@router.get("/sources")
def sources() -> dict[str, Any]:
    return {"sources": graph_adapter.list_sources()}


@router.get("/analysis/{source}")
def analysis(source: str) -> dict[str, Any]:
    data = _load(source)
    graph = graph_adapter.build(data)
    return {
        "source": source,
        "scenario": data.get("scenario", {}),
        "graph": graph_adapter.serialize(graph, data),
        **attack_path_adapter.ranked_paths(graph),
    }


@router.post("/whatif/{source}")
def what_if(source: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    data = _load(source)
    actions = body.get("actions") or []
    if not isinstance(actions, list):
        raise HTTPException(422, {"error": "actions must be a list."})
    try:
        return what_if_adapter.compare(data, actions)
    except what_if_adapter.WhatIfError as error:
        raise HTTPException(422, {"error": str(error)})


@router.get("/autofix")
def autofix_status() -> dict[str, Any]:
    return auto_fixer_adapter.status()


@router.post("/autofix/{source}")
def autofix(source: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    data = _load(source)
    budget = body.get("budget")
    if not isinstance(budget, int) or budget < 0 or budget > 1000:
        raise HTTPException(422, {"error": "budget must be a whole number between 0 and 1000."})
    try:
        return auto_fixer_adapter.run(data, budget, demo=bool(body.get("demo")))
    except what_if_adapter.WhatIfError as error:
        raise HTTPException(422, {"error": str(error)})
