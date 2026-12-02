# MCP Tool Blast-Radius Analyzer

The backend workflow has two stages. There is no UI yet; until one is added, use
JSON files for the server configuration and form submission.

## Setup

Install Python 3.12+ and `uv`, then run:

```powershell
uv sync
```

Set `GOOGLE_API_KEY` or `GEMINI_API_KEY` in the environment or project `.env`.
Optionally set `GOOGLE_MODEL`.

## 1. Register servers and fetch tools

Create a server config JSON, for example:

```json
{
  "mcpServers": {
    "calendly": {
      "transport": "http",
      "url": "https://mcp.calendly.com"
    }
  }
}
```

Run:

```powershell
uv run workflow.py discover server-request.json
```

Pydantic validates the config before it is merged into `servers.json`. New server
names are added; an existing name is updated. The MCP client scans the saved
configuration and writes `<server-name>_tools.json` plus `tool_catalog.json`.
The combined catalog includes each tool's description, input schema, and type
hints for the future tool-picker UI. OAuth login may open a browser if required.

## 2. Submit the scenario form

Until the UI exists, create a JSON form with `scenario`, `resources`, and
`agents`. Each selected tool must include its `name`, `server_id`, and
`reaches`; add `scopes` and `requires_human_approval` as needed. `server_id`
identifies which catalog to use when servers have tools with the same name.
The backend fills the selected tool's description, `inputSchema`, and
`type_hints` from `tool_catalog.json`.

The form's `scenario` contains `id`, `resources` (`id` and `name`), and
`agents` (`name`, `description`, and `tools`). Tool selections use the tool's
catalog `name` and server key as `server_id`.

Submit the form:

```powershell
uv run workflow.py submit form.json
```

This saves the analyzer input to `intermediate.json`, runs `agent.py` with
`system_prompt.txt`, validates the result, and writes `output_from_llm.json`.
For an already prepared `intermediate.json`, run `uv run agent.py` directly.

To run discovery and analysis consecutively after preparing the form:

```powershell
uv run workflow.py run server-request.json form.json
```
