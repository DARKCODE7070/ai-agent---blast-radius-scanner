# Blast-Radius Scanner

A local web app for discovering MCP tools, analyzing agent scenarios, and exploring
their attack paths and possible fixes.

## Setup

Use Python 3.12 or newer. From PowerShell, create an environment and install the
web-app dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-web.txt
```

Set `GOOGLE_API_KEY` or `GEMINI_API_KEY` in the environment or in a project `.env`
file. The key is used by `agent.py` when a scenario is submitted for analysis.

## Run

```powershell
.\.venv\Scripts\python.exe main.py
```

The app runs locally at <http://127.0.0.1:8000> and opens a browser by default.
Set `NO_BROWSER=1` to prevent it from opening one automatically.

## Workflow

1. Register MCP server URLs and discover their tools. OAuth login may open a
   browser when a server requires it.
2. Build and submit a scenario using the discovered tools.
3. Review its graph and ranked attack paths. Use What-if to compare changes, or
   Auto-fixer to get a budget-limited plan from the engine in `attack_path.py`.

The web app is local-only by default. MCP discovery and scenario analysis require
network access; scenario analysis also requires a Google/Gemini API key.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
