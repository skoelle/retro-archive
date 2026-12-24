# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""FastAPI application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import api, scanner
from .aria2 import Aria2Client
from .config import Settings, ensure_dirs, get_settings
from .db import init_db, session_scope
from .jobqueue import JobQueue

log = logging.getLogger("retro-archive")
STATIC_DIR = Path(__file__).parent / "static"
TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=TEMPLATES_DIR)

_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB")


def human_bytes(value: object) -> str:
    """Format a byte count as B, KB, MB, GB or TB."""
    try:
        size = max(int(value or 0), 0)
    except (TypeError, ValueError):
        size = 0
    if size < 1024:
        return f"{size} B"
    amount = float(size)
    for unit in _SIZE_UNITS[1:]:
        amount /= 1024
        if amount < 1024 or unit == _SIZE_UNITS[-1]:
            return f"{amount:.1f} {unit}"
    return f"{amount:.1f} TB"


templates.env.filters["human_bytes"] = human_bytes


def _landing_status(cfg: Settings) -> dict[str, str]:
    """Compute the landing page status without letting errors escape."""
    problems: list[str] = []
    try:
        with session_scope() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001
        log.warning("status check: index database unavailable: %s", exc)
        problems.append("index database unavailable")
    if not cfg.archive_root.is_dir():
        problems.append("archive folder missing")
    elif not cfg.archive_writable():
        problems.append("archive folder not writable")
    if problems:
        return {"state": "degraded", "reason": "; ".join(problems)}
    return {"state": "ok", "reason": ""}


def create_app(
    settings: Settings | None = None,
    start_background: bool = True,
    aria2: Aria2Client | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cfg = settings or get_settings()
        logging.basicConfig(
            level=cfg.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
        )
        ensure_dirs(cfg)
        init_db(cfg.db_path)
        try:
            scanner.rebuild_index(cfg.archive_root)
        except Exception:  # noqa: BLE001
            log.exception("archive index rebuild failed")
        if not cfg.archive_writable():
            log.error("ARCHIVE_ROOT %s is not writable, downloads and moves will fail", cfg.archive_root)
        client = aria2 or Aria2Client(cfg.aria2_rpc_url, cfg.aria2_secret)
        queue = JobQueue(cfg, client)
        app.state.settings = cfg
        app.state.aria2 = client
        app.state.queue = queue
        if start_background:
            await queue.start()
        log.info("started (archive=%s, config=%s)", cfg.archive_root, cfg.config_dir)
        try:
            yield
        finally:
            if start_background:
                await queue.stop()
            await client.aclose()

    app = FastAPI(title="retro-archive", lifespan=lifespan)
    app.include_router(api.router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        cfg = request.app.state.settings
        jobs = request.app.state.queue.list_jobs()
        return templates.TemplateResponse(
            request,
            "index.html",
            {"title": "Retro Archive", "status": _landing_status(cfg), "jobs": jobs},
        )

    @app.get("/partials/jobs", response_class=HTMLResponse)
    async def jobs_partial(request: Request) -> HTMLResponse:
        jobs = request.app.state.queue.list_jobs()
        return templates.TemplateResponse(
            request, "partials/jobs.html", {"title": "Retro Archive", "jobs": jobs}
        )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
