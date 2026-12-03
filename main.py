"""Blast-Radius Scanner web app.

Run:   python main.py          (then open http://127.0.0.1:8000)
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from routes import analysis, setup
from services import auto_fixer_adapter, files, mcp_service

HERE = Path(__file__).resolve().parent

app = FastAPI(title="Blast-Radius Scanner", docs_url="/api/docs", redoc_url=None)
app.include_router(setup.router)
app.include_router(analysis.router)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def no_stale_assets(request, call_next):
    """Always revalidate the UI files, so an edit is never hidden by the browser cache."""
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/status")
def status() -> dict:
    """What exists on disk, for the sidebar's progress dots. No secrets, only booleans."""
    p = files.paths

    def stamp(path: Path):
        return path.stat().st_mtime if path.exists() else None

    try:
        from dotenv import dotenv_values
        env_file = dotenv_values(p.code_dir / ".env") if (p.code_dir / ".env").exists() else {}
    except Exception:
        env_file = {}
    has_key = any(os.getenv(k) or env_file.get(k) for k in ("GOOGLE_API_KEY", "GEMINI_API_KEY"))
    return {
        "servers": stamp(p.servers),
        "catalog": stamp(p.catalog),
        "form": stamp(p.form),
        "output": stamp(p.output),
        "discovery": mcp_service.last_discovery,
        "busy": files.workflow_lock.locked(),
        "analyzer_key_configured": bool(has_key),
        "auto_fixer_available": auto_fixer_adapter.real_provider() is not None,
        "now": time.time(),
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(HERE / "templates" / "index.html", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import threading
    import webbrowser

    import uvicorn

    host = os.getenv("HOST", "127.0.0.1")       # local only by default
    port = int(os.getenv("PORT", "8000"))
    url = f"http://{host}:{port}"
    print(f"Blast-Radius Scanner running at {url}  (Ctrl+C to stop)")
    if os.getenv("NO_BROWSER") is None:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    # Access log off: request URLs never end up in a terminal log.
    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)
