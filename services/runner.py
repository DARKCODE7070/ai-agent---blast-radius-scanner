"""Runs the team's existing CLI (workflow.py) as a child process.

The web app never re-implements discovery or submission: it calls
`workflow.py discover servers.json` and `workflow.py submit form.json` exactly as
a person would in a terminal. Output is not logged, and only a short, redacted
error line is returned to the browser.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from services.files import redact_text


@dataclass
class CommandResult:
    ok: bool
    returncode: int
    error: str | None = None   # one redacted line, safe to show in the UI
    seconds: float = 0.0


def _last_error_line(stderr: str, stdout: str) -> str:
    for stream in (stderr, stdout):
        lines = [line.strip() for line in stream.splitlines() if line.strip()]
        # A Python traceback ends with "ExceptionType: message"; prefer that line.
        for line in reversed(lines):
            if line.startswith(("Traceback", "File ", "^", "~")):
                continue
            return redact_text(line)[:500]
    return "The command failed without an error message."


def _run_blocking(args: list[str], cwd: Path, timeout: int) -> CommandResult:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    loop_time = __import__("time").perf_counter
    start = loop_time()
    try:
        proc = subprocess.run(
            [sys.executable, *args],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,    # never wait for terminal input
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(False, -1, f"Timed out after {timeout} seconds.", loop_time() - start)
    seconds = loop_time() - start
    if proc.returncode == 0:
        return CommandResult(True, 0, None, seconds)
    return CommandResult(False, proc.returncode, _last_error_line(proc.stderr, proc.stdout), seconds)


async def run_workflow(args: list[str], cwd: Path, timeout: int) -> CommandResult:
    """Default runner: `python workflow.py <args>` in a worker thread."""
    return await asyncio.to_thread(_run_blocking, ["workflow.py", *args], cwd, timeout)


# Swappable for tests (see tests/test_webapp.py).
runner = run_workflow
