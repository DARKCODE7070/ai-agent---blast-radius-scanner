"""Scenario form: pre-check with workflow.build_intermediate, save form.json atomically,
then run the existing `workflow.py submit form.json` (which runs agent.py)."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from schemas import Output, ToolCatalog
from services import files, runner
from services.mcp_service import pydantic_errors

SUBMIT_TIMEOUT = 600


def current_form() -> dict[str, Any]:
    if not files.paths.form.exists():
        return {"exists": False, "form": None}
    return {"exists": True, "form": files.read_json(files.paths.form)}


def _catalog() -> ToolCatalog | None:
    if not files.paths.catalog.exists():
        return None
    return ToolCatalog.model_validate(files.read_json(files.paths.catalog))


def check(payload: Any) -> dict[str, Any]:
    """Dry run of the backend's own hydration step. Writes nothing."""
    from workflow import build_intermediate   # the team's function, not a copy

    if not isinstance(payload, dict):
        return {"ok": False, "errors": [{"field": "form", "message": "Form must be a JSON object."}]}
    try:
        hydrated = build_intermediate(payload, _catalog())
    except ValidationError as error:
        return {"ok": False, "errors": pydantic_errors(error)}
    except ValueError as error:
        return {"ok": False, "errors": [{"field": "form", "message": files.redact_text(str(error))}]}
    scenario = hydrated["scenario"]
    return {
        "ok": True,
        "errors": [],
        "summary": {
            "resources": len(scenario["resources"]),
            "agents": len(scenario["agents"]),
            "tools": sum(len(a["tools"]) for a in scenario["agents"]),
        },
    }


async def submit(payload: Any) -> dict[str, Any]:
    pre = check(payload)
    if not pre["ok"]:
        return {"ok": False, "stage": "validation", "errors": pre["errors"]}
    files.atomic_write_json(files.paths.form, payload)
    result = await runner.runner(["submit", files.paths.form.name], files.paths.code_dir, SUBMIT_TIMEOUT)
    if not result.ok:
        return {"ok": False, "stage": "analysis", "error": result.error, "seconds": round(result.seconds, 1)}
    try:
        output = Output.model_validate(files.read_json(files.paths.output))
    except (ValidationError, FileNotFoundError, ValueError):
        return {"ok": False, "stage": "output", "error": "output_from_llm.json is missing or does not match the Output schema."}
    return {
        "ok": True,
        "seconds": round(result.seconds, 1),
        "scenario": output.scenario.model_dump(),
    }
