"""MCP server configuration: validate with schemas.MCPServersConfig, save atomically,
then run the existing `workflow.py discover` and read the catalog it produced."""

from __future__ import annotations

import time
from typing import Any

from pydantic import ValidationError

from schemas import MCPServersConfig, ToolCatalog
from services import files, runner

DISCOVER_TIMEOUT = 330   # remote_client_simple allows 300 s for an OAuth login

# Result of the most recent discovery in this server process.
last_discovery: dict[str, Any] = {"ok": None, "at": None, "error": None}


def pydantic_errors(error: ValidationError) -> list[dict[str, str]]:
    """Field location + message only. Input values are never echoed back."""
    out = []
    for item in error.errors(include_input=False, include_url=False):
        loc = ".".join(str(p) for p in item.get("loc", ()) if p != "__root__")
        out.append({"field": loc or "config", "message": item.get("msg", "invalid")})
    return out


def _raw_config() -> dict[str, Any] | None:
    if not files.paths.servers.exists():
        return None
    try:
        data = files.read_json(files.paths.servers)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def current_config() -> dict[str, Any]:
    raw = _raw_config()
    return {
        "exists": raw is not None,
        "config": files.redact_value(raw) if raw else {"mcpServers": {}},
    }


def validate(payload: Any) -> MCPServersConfig:
    if not isinstance(payload, dict):
        raise ValueError("The configuration must be one JSON object.")
    return MCPServersConfig.model_validate(payload)


def save(payload: Any) -> dict[str, Any]:
    """Validate first; only a valid config ever replaces servers.json."""
    if isinstance(payload, dict):
        payload = files.restore_redacted(payload, _raw_config() or {})
    config = validate(payload)                      # raises -> file untouched
    data = config.model_dump(mode="json", by_alias=True, exclude_none=True)
    files.atomic_write_json(files.paths.servers, data)
    last_discovery.update(ok=None, at=None, error=None)   # catalog is now stale
    return {"servers": sorted(config.mcp_servers)}


async def discover() -> dict[str, Any]:
    """Run `workflow.py discover servers.json` on the config that was just saved."""
    if _raw_config() is None:
        raise FileNotFoundError("Save a server configuration first.")
    result = await runner.runner(["discover", files.paths.servers.name], files.paths.code_dir, DISCOVER_TIMEOUT)
    last_discovery.update(ok=result.ok, at=time.time(), error=result.error)
    if not result.ok:
        return {"ok": False, "error": result.error, "seconds": round(result.seconds, 1)}
    cat = catalog()
    return {"ok": True, "seconds": round(result.seconds, 1), "servers": cat["servers"]}


def catalog() -> dict[str, Any]:
    """tool_catalog.json grouped by server_id, ready for the tool picker."""
    if not files.paths.catalog.exists():
        return {"exists": False, "servers": []}
    parsed = ToolCatalog.model_validate(files.read_json(files.paths.catalog))
    servers = []
    for server_id, server in parsed.mcp_servers.items():
        tools = []
        for tool in server.tools:
            title = (tool.annotations or {}).get("title") if tool.annotations else None
            tools.append({
                "name": tool.name,
                "title": title,
                "description": tool.description,
                "inputSchema": tool.inputSchema,
                "type_hints": tool.type_hints.model_dump(exclude_none=True) if tool.type_hints else {},
            })
        servers.append({"server_id": server_id, "tools": tools, "resources": len(server.resources)})
    return {
        "exists": True,
        "updated": files.paths.catalog.stat().st_mtime,
        "servers": servers,
    }
