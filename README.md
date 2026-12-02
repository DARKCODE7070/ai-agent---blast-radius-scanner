# MCP Tool Blast-Radius Analyzer

This project has two steps: fetch tools from a remote MCP server, then analyze a
scenario describing how agents use those tools. The analysis estimates risk and
prints a validated JSON report.

## 1. Set up

Install [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer. From the
project directory, install the dependencies:

```powershell
uv sync
```

Add a Google Gemini API key to the project’s `.env` file or your environment as
`GOOGLE_API_KEY` (or `GEMINI_API_KEY`). Optionally set `GOOGLE_MODEL` to choose
the Gemini model.

## 2. Fetch remote server tools (optional)

Edit `servers.json` to list remote MCP servers, each with a `transport` and
`url`. Then run:

```powershell
uv run remote_client_simple.py servers.json
```

For each server, the script discovers tools and resources and writes them to
`<server-name>_tools.json` (for example, `calendly_tools.json`). If a server
requires OAuth, it may open a browser for sign-in. This step only fetches the
server catalog; it does not create the analyzer’s scenario input.

## 3. Prepare the analysis input

Create a JSON file such as `selected_tools.json`. It must be one JSON object
with a `scenario` containing:

- `id`, and optionally `title` and `description`
- `resources`: each has an `id` and `name`
- `agents`: each has a `name`, `description`, and `tools`
- Each tool has a `name`, `description`, and `reaches` resource ID. Include
  `inputSchema` when available; `scopes`, server `type_hints`, and
  `requires_human_approval` are also useful.

Use the fetched catalog to copy tool names, descriptions, schemas, and hints.
Describe your agents, resources, permissions, and which resource each tool
reaches. Every `reaches` value should match a resource `id`.

## 4. Run the analysis and save the report

```powershell
uv run analyze_selected_tools.py selected_tools.json > assessment.json
```

The script sends the scenario to Gemini and validates the response. The
resulting `assessment.json` contains the scenario risk tier, resource
sensitivity and trust labels, and each tool’s access, approval requirement,
and irreversibility rating. If parsing, validation, or the API call fails,
check the error in the terminal; no valid report is produced.