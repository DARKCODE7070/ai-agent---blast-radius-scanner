"""Shared-file safety: atomic writes, one lock for every workflow that writes, redaction."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent.parent


@dataclass
class ProjectPaths:
    """Where the shared JSON files live. Tests point this at a temporary folder."""

    root: Path = PROJECT_DIR
    code_dir: Path = PROJECT_DIR  # where workflow.py lives
    servers: Path = field(init=False)
    catalog: Path = field(init=False)
    form: Path = field(init=False)
    output: Path = field(init=False)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.servers = self.root / "servers.json"
        self.catalog = self.root / "tool_catalog.json"
        self.form = self.root / "form.json"
        self.output = self.root / "output_from_llm.json"


paths = ProjectPaths()

# One process-wide lock. Saving servers.json, discovery and submission all write
# shared files, so they run one at a time; later requests wait their turn.
workflow_lock = asyncio.Lock()


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_write_json(path: Path, payload: Any) -> None:
    """Write to a temp file in the same folder, fsync, then os.replace (atomic)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- redaction

SECRET_KEY = re.compile(r"(secret|token|password|passwd|api[_-]?key|credential|authorization|bearer)", re.I)
REDACTED = "__redacted__"

_SECRET_TEXT = [
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [redacted]"),
    (re.compile(r"(?i)((?:client_secret|access_token|refresh_token|api[_-]?key|token|password|code)\s*[=:]\s*)[^\s&,'\"]+"), r"\1[redacted]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "[redacted]"),          # Google API keys
    (re.compile(r"\b(sk|ghp|gho|github_pat)_[0-9A-Za-z_]{12,}"), "[redacted]"),
    (re.compile(r"(https?://[^\s?#]+)\?[^\s]*"), r"\1?[query hidden]"),  # OAuth callback queries
]


def redact_value(value: Any, key: str = "") -> Any:
    """Recursively mask anything stored under a secret-looking key."""
    if isinstance(value, dict):
        return {k: redact_value(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(v, key) for v in value]
    if key and SECRET_KEY.search(key) and value not in (None, ""):
        return REDACTED
    return value


def restore_redacted(incoming: Any, existing: Any) -> Any:
    """Put stored secrets back where the browser sent the redaction placeholder."""
    if isinstance(incoming, dict):
        prev = existing if isinstance(existing, dict) else {}
        return {k: restore_redacted(v, prev.get(k)) for k, v in incoming.items()}
    if isinstance(incoming, list):
        prev = existing if isinstance(existing, list) else []
        return [restore_redacted(v, prev[i] if i < len(prev) else None) for i, v in enumerate(incoming)]
    if incoming == REDACTED:
        return existing
    return incoming


def redact_text(text: str) -> str:
    for pattern, repl in _SECRET_TEXT:
        text = pattern.sub(repl, text)
    return text
