# MCP Tool Blast-Radius Analyzer

The backend workflow has two stages. Use the web app below, or JSON files and the
CLI described after it.

## Web app

A local web interface for the whole workflow: register MCP servers, describe the
scenario, run the analyzer, then explore the security graph, attack paths,
what-if changes and the auto-fixer.

### Run it

```powershell
pip install -r requirements-web.txt
python main.py
```

Or with `uv`:

```powershell
uv run --with fastapi --with uvicorn --with networkx main.py
```

The app opens at <http://127.0.0.1:8000> (set `NO_BROWSER=1` to skip opening a
browser tab, `PORT=` to change the port). It only listens on your own machine.
Running an analysis needs `GOOGLE_API_KEY` or `GEMINI_API_KEY` in the environment
or `.env`, exactly as `agent.py` does. The key is never sent to the browser.

### Pages

| Page | What it does | Backend it uses |
|---|---|---|
| 1 · MCP servers | Form or JSON editor with live validation. **Save** writes `servers.json` atomically, and only if it passes `MCPServersConfig`. **Run discovery** runs `workflow.py discover servers.json`. **Continue** is blocked if discovery fails. | `schemas.MCPServersConfig`, `workflow.py discover` |
| 2 · Scenario & agents | Scenario details, resources, and agent cards. **Add tool** opens a searchable picker grouped by `server_id` from `tool_catalog.json`, which fills in the description, `inputSchema` and type hints. You add `reaches`, scopes and approval. Custom tools are supported too. The draft is kept in the browser. | `tool_catalog.json` |
| 3 · Review & run | A pre-flight check with the backend's own hydration step, then **Run analysis**: saves `form.json` and runs `workflow.py submit form.json`, which runs `agent.py` and writes `output_from_llm.json`. | `workflow.build_intermediate`, `workflow.py submit` |
| Security graph | The `MultiDiGraph` from `graph_builder.build_agent_graph`. Parallel edges fan out with one curve per tool. Zoom, pan, drag, and click any node or edge to inspect it. | `graph_builder.py` |
| Attack paths | Risk overview, a ranked list from `attack_path_finder` + `attack_path_scorer`, and an expandable step timeline. The selected path is highlighted on the graph and everything else is dimmed. | `attack_path.py` |
| What-if | Require approval on an edge, remove an edge, or mark a resource verified. Before and after are compared side by side. Runs `attack_path_modifier` on a copy. | `attack_path.py` |
| Auto-fixer | Budget, backend-defined costs (approval on a write 1, approval on a read 2, verify 3, remove 5), fix sequence, alternatives grouped by category, and before/after graphs. | `auto_fixer.py` (see below) |

Each analysis page can show the **latest analysis** (`output_from_llm.json`) or the
attack-path team's **sample system** (`sample.json`).

### How it is built

```
main.py                     FastAPI app (python main.py)
routes/setup.py             /api/mcp/*, /api/catalog, /api/form/*
routes/analysis.py          /api/sources, /api/analysis, /api/whatif, /api/autofix
services/files.py           atomic writes, the shared workflow lock, secret redaction
services/runner.py          runs `python workflow.py ...` as a child process
services/mcp_service.py     validate + save servers.json, discovery, catalog
services/workflow_service.py   form pre-check, save form.json, submit
services/graph_adapter.py   output JSON -> build_agent_graph -> nodes/edges JSON
services/attack_path_adapter.py   attack_path_finder + attack_path_scorer -> ranked JSON
services/what_if_adapter.py       UI actions -> attack_path_modifier (on a copy)
services/auto_fixer_adapter.py    auto-fixer contract, real/demo provider switch
templates/index.html, static/     plain HTML, CSS and JavaScript (no framework, no CDN)
demo_data/auto_fixer_demo.json    clearly labelled demo plans for the auto-fixer screen
tests/test_webapp.py              web-layer tests
```

The adapters only call the team's code. Discovery, graph building, path finding,
scoring and the what-if modifier are not re-implemented anywhere in the web layer.
Graph layout (where nodes are drawn) is done in the browser and is presentation
only: every node and every parallel edge from the backend graph is drawn.

**Safety rules the app follows**

* An invalid configuration never overwrites `servers.json`. Validation happens first, then a temp-file write and `os.replace`.
* `form.json` is written only after the backend's own hydration check passes.
* Saving the configuration, discovery and submission share one lock, so two requests can never write the shared JSON files at the same time.
* `output_from_llm.json` keeps its name and schema and is only ever written by `agent.py`.
* Secrets in `servers.json` (`client_secret`, tokens, keys) are masked as `__redacted__` in the browser and restored on save. Error messages are redacted before display, and the server keeps no access log.

### Auto-fixer contract

The auto-fixer algorithm is not in the repository yet. When `auto_fixer.py` is added
to the project root with

```python
def auto_fix(graph: nx.MultiDiGraph, budget: int, costs: dict[str, int]) -> dict:
    return {
        "steps": [{"type": "approve_edge" | "remove_edge" | "verify_resource",
                   "edge": [source, target, tool] or None, "resource": id or None,
                   "category": "approve_write" | "approve_read" | "verify_resource" | "remove_edge",
                   "cost": 1, "worst_after": 12.3, "reason": "..."}],
        "alternatives": [...same shape...],
        "total_cost": 4, "worst_before": 47.4, "worst_after": 9.1,
    }
```

the page uses it automatically and shows its output unchanged. Until then, the page
says the algorithm is missing. A **Demo data** switch can preview the screen with
hand-written plans from `demo_data/auto_fixer_demo.json`, marked **DEMO DATA**
everywhere they appear. Before/after scores are always recomputed with the real
modifier and scorer.

### Tests

```powershell
python -m unittest discover -s tests -v
```

`tests/test_webapp.py` redirects every shared file to a temporary folder and fakes
the workflow subprocess. It covers:

* invalid config never overwrites `servers.json`
* a valid config is saved
* discovery failure blocks progress
* submission writes the expected files
* the `output_from_llm.json` contract is unchanged
* parallel edges survive
* scores and order match the scorer exactly
* what-if never mutates the original
* auto-fixer output is passed through unchanged
* the demo and real auto-fixer are swappable
* secrets are masked
* workflows are serialized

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
