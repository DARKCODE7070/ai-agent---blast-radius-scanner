"""Backend workflow for registering MCP servers and submitting an analysis form."""

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from agent import analyze
from remote_client_simple import PROJECT_DIR, scan_servers
from schemas import (
    CatalogTool,
    IntermediateInput,
    MCPServersConfig,
    Output,
    ToolCatalog,
    ToolSelection,
    ToolTypeHints,
)

SERVERS_FILE = PROJECT_DIR / "servers.json"
CATALOG_FILE = PROJECT_DIR / "tool_catalog.json"
INTERMEDIATE_FILE = PROJECT_DIR / "intermediate.json"
OUTPUT_FILE = PROJECT_DIR / "output_from_llm.json"


def read_json_object(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{source} must contain one JSON object.")
    return payload


def write_json(path: str | Path, payload: dict[str, Any]) -> None:
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(destination)


def register_servers(
    incoming_path: str | Path,
    servers_path: str | Path = SERVERS_FILE,
) -> MCPServersConfig:
    """Validate incoming server settings and merge them into servers.json."""
    return register_server_payload(read_json_object(incoming_path), servers_path)


def register_server_payload(
    payload: dict[str, Any],
    servers_path: str | Path = SERVERS_FILE,
) -> MCPServersConfig:
    """Validate a request-body object and merge it into servers.json."""
    incoming = MCPServersConfig.model_validate(payload)
    destination = Path(servers_path).expanduser()

    existing_servers = {}
    if destination.exists():
        existing = MCPServersConfig.model_validate(read_json_object(destination))
        existing_servers = existing.mcp_servers

    merged_servers = {**existing_servers, **incoming.mcp_servers}
    config = MCPServersConfig(mcp_servers=merged_servers)
    write_json(
        destination,
        config.model_dump(mode="json", by_alias=True, exclude_none=True),
    )
    return config


async def discover_tools(
    incoming_path: str | Path,
    servers_path: str | Path = SERVERS_FILE,
    output_dir: str | Path = PROJECT_DIR,
) -> dict[str, Any]:
    """Register a submitted config, then scan the saved servers.json."""
    register_servers(incoming_path, servers_path)
    return await scan_servers(servers_path, output_dir)


def _find_catalog_tool(
    selection: ToolSelection,
    catalog: ToolCatalog | None,
) -> CatalogTool | None:
    if catalog is None:
        if selection.server_id:
            raise ValueError(
                f"Cannot resolve {selection.server_id}/{selection.name}: "
                "tool_catalog.json has not been generated."
            )
        return None

    candidates = []
    for server_id, server in catalog.mcp_servers.items():
        if selection.server_id is not None and server_id != selection.server_id:
            continue
        candidates.extend(
            (server_id, tool) for tool in server.tools if tool.name == selection.name
        )

    if len(candidates) > 1:
        servers = ", ".join(server_id for server_id, _ in candidates)
        raise ValueError(
            f"Tool {selection.name!r} exists on multiple servers ({servers}); "
            "include server_id with the selection."
        )
    if selection.server_id is not None and not candidates:
        raise ValueError(
            f"Tool {selection.name!r} was not found on server {selection.server_id!r}."
        )
    return candidates[0][1] if candidates else None


def _tool_hints(
    selection: ToolSelection,
    catalog_tool: CatalogTool | None,
) -> ToolTypeHints | None:
    if catalog_tool is not None and catalog_tool.type_hints is not None:
        return catalog_tool.type_hints
    if selection.type_hints is not None:
        return selection.type_hints
    if catalog_tool is None or catalog_tool.annotations is None:
        return None

    hint_names = {
        "readOnlyHint",
        "destructiveHint",
        "idempotentHint",
        "openWorldHint",
    }
    hint_values = {
        key: value
        for key, value in catalog_tool.annotations.items()
        if key in hint_names
    }
    return ToolTypeHints.model_validate(hint_values) if hint_values else None


def build_intermediate(
    form_payload: dict[str, Any],
    catalog: ToolCatalog | None = None,
) -> dict[str, Any]:
    """Fill selected tool metadata and return the analyzer's intermediate shape."""
    form = IntermediateInput.model_validate(form_payload)
    scenario = form.scenario
    agents = []

    for agent in scenario.agents:
        tools = []
        for selection in agent.tools:
            catalog_tool = _find_catalog_tool(selection, catalog)
            description = (
                catalog_tool.description
                if catalog_tool is not None and catalog_tool.description is not None
                else selection.description
            )
            input_schema = (
                catalog_tool.inputSchema
                if catalog_tool is not None and catalog_tool.inputSchema is not None
                else selection.inputSchema
            )
            if description is None:
                raise ValueError(
                    f"{agent.name}/{selection.name} is missing a description "
                    "and was not found in the tool catalog."
                )
            if input_schema is None:
                input_schema = {"type": "object"}

            tool_data: dict[str, Any] = {
                "name": selection.name,
                "description": description,
                "inputSchema": input_schema,
                "reaches": selection.reaches,
                "requires_human_approval": selection.requires_human_approval,
                "protected": selection.protected,
            }
            if selection.scopes is not None:
                tool_data["scopes"] = selection.scopes

            hints = _tool_hints(selection, catalog_tool)
            if hints is not None:
                tool_data["type_hints"] = hints.model_dump(exclude_none=True)
            tools.append(tool_data)

        agents.append({
            "name": agent.name,
            "description": agent.description,
            "tools": tools,
        })

    scenario_data: dict[str, Any] = {
        "id": scenario.id,
        "resources": [
            {"id": resource.id, "name": resource.name}
            for resource in scenario.resources
        ],
        "agents": agents,
    }
    if scenario.title is not None:
        scenario_data["title"] = scenario.title
    if scenario.description is not None:
        scenario_data["description"] = scenario.description

    validated = IntermediateInput.model_validate({"scenario": scenario_data})
    for agent in validated.scenario.agents:
        for tool in agent.tools:
            if tool.description is None:
                raise ValueError(f"{agent.name}/{tool.name} is missing a description.")
    return validated.model_dump(mode="json", exclude_none=True)


def prepare_intermediate(
    form_path: str | Path,
    intermediate_path: str | Path = INTERMEDIATE_FILE,
    catalog_path: str | Path = CATALOG_FILE,
) -> dict[str, Any]:
    return prepare_intermediate_payload(
        read_json_object(form_path),
        intermediate_path,
        catalog_path,
    )


def prepare_intermediate_payload(
    payload: dict[str, Any],
    intermediate_path: str | Path = INTERMEDIATE_FILE,
    catalog_path: str | Path = CATALOG_FILE,
) -> dict[str, Any]:
    """Hydrate a request-body form object and persist intermediate.json."""
    catalog_file = Path(catalog_path).expanduser()
    catalog = (
        ToolCatalog.model_validate(read_json_object(catalog_file))
        if catalog_file.exists()
        else None
    )
    intermediate = build_intermediate(payload, catalog)
    write_json(intermediate_path, intermediate)
    return intermediate


async def submit_form(
    form_path: str | Path,
    intermediate_path: str | Path = INTERMEDIATE_FILE,
    catalog_path: str | Path = CATALOG_FILE,
    output_path: str | Path = OUTPUT_FILE,
) -> Output:
    """Hydrate a form submission, save intermediate.json, then run the analyzer."""
    prepare_intermediate(form_path, intermediate_path, catalog_path)
    return await analyze(intermediate_path, output_path)


async def submit_form_payload(
    payload: dict[str, Any],
    intermediate_path: str | Path = INTERMEDIATE_FILE,
    catalog_path: str | Path = CATALOG_FILE,
    output_path: str | Path = OUTPUT_FILE,
) -> Output:
    """Submit an in-memory form object, as a future web handler would."""
    prepare_intermediate_payload(payload, intermediate_path, catalog_path)
    return await analyze(intermediate_path, output_path)


async def run_workflow(
    server_config_path: str | Path,
    form_path: str | Path,
) -> Output:
    """Run discovery and analysis in sequence for non-interactive submissions."""
    await discover_tools(server_config_path)
    return await submit_form(form_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    discover = commands.add_parser(
        "discover",
        help="validate and save server settings, then fetch their tool catalogs",
    )
    discover.add_argument("server_config", type=Path)

    submit = commands.add_parser(
        "submit",
        help="hydrate a form JSON file, save intermediate.json, and analyze it",
    )
    submit.add_argument("form_json", type=Path, nargs="?", default=INTERMEDIATE_FILE)

    run = commands.add_parser(
        "run",
        help="register servers, discover tools, then hydrate and analyze a form",
    )
    run.add_argument("server_config", type=Path)
    run.add_argument("form_json", type=Path)

    args = parser.parse_args()
    if args.command == "discover":
        asyncio.run(discover_tools(args.server_config))
    elif args.command == "submit":
        asyncio.run(submit_form(args.form_json))
    else:
        asyncio.run(run_workflow(args.server_config, args.form_json))


if __name__ == "__main__":
    main()
