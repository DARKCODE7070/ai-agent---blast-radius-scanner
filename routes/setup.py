"""Setup flow: MCP servers -> discovery -> scenario form -> submission."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import ValidationError

from services import files, mcp_service, workflow_service

router = APIRouter(prefix="/api")


@router.get("/mcp/config")
def get_config() -> dict[str, Any]:
    return {**mcp_service.current_config(), "discovery": mcp_service.last_discovery}


@router.post("/mcp/validate")
def validate_config(payload: Any = Body(...)) -> dict[str, Any]:
    try:
        payload = files.restore_redacted(payload, mcp_service._raw_config() or {})
        config = mcp_service.validate(payload)
    except ValidationError as error:
        return {"ok": False, "errors": mcp_service.pydantic_errors(error)}
    except ValueError as error:
        return {"ok": False, "errors": [{"field": "config", "message": str(error)}]}
    return {"ok": True, "errors": [], "servers": sorted(config.mcp_servers)}


@router.post("/mcp/config")
async def save_config(payload: Any = Body(...)) -> dict[str, Any]:
    async with files.workflow_lock:
        try:
            saved = mcp_service.save(payload)
        except ValidationError as error:
            raise HTTPException(422, {"errors": mcp_service.pydantic_errors(error)})
        except ValueError as error:
            raise HTTPException(422, {"errors": [{"field": "config", "message": str(error)}]})
    return {"ok": True, **saved}


@router.post("/mcp/discover")
async def discover() -> dict[str, Any]:
    async with files.workflow_lock:
        try:
            result = await mcp_service.discover()
        except FileNotFoundError as error:
            raise HTTPException(409, {"error": str(error)})
    if not result["ok"]:
        raise HTTPException(502, result)
    return result


@router.get("/catalog")
def get_catalog() -> dict[str, Any]:
    try:
        return mcp_service.catalog()
    except ValidationError:
        raise HTTPException(500, {"error": "tool_catalog.json does not match the ToolCatalog schema."})


@router.get("/form")
def get_form() -> dict[str, Any]:
    return workflow_service.current_form()


@router.post("/form/check")
def check_form(payload: Any = Body(...)) -> dict[str, Any]:
    return workflow_service.check(payload)


@router.post("/form/submit")
async def submit_form(payload: Any = Body(...)) -> dict[str, Any]:
    async with files.workflow_lock:
        result = await workflow_service.submit(payload)
    if not result["ok"]:
        raise HTTPException(422 if result["stage"] == "validation" else 502, result)
    return result
