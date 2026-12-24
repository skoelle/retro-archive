# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""FastAPI application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import api, scanner, search
from .aria2 import Aria2Client
from .config import Settings, ensure_dirs, get_settings
from .db import init_db, session_scope
from .inbound import InboundError, categorize_item, human_age, list_inbound
from .jobqueue import JobQueue
from .models import ENTRY_KINDS, TAXONOMY_GROUPS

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
templates.env.filters["human_age"] = human_age

SEARCH_LIMIT = 50
ARCHIVE_LIMIT = 50


def _run_rescan(app_state: Any) -> None:
    """Rebuild the archive index in a worker thread and record the result."""
    rescan = app_state.rescan
    try:
        count = scanner.rebuild_index(app_state.settings.archive_root)
    except Exception as exc:  # noqa: BLE001
        log.exception("archive rescan failed: %s", exc)
        rescan["error"] = True
        rescan["message"] = "Rescan failed; see logs."
    else:
        if count is None:
            rescan["error"] = True
            rescan["message"] = "Rescan failed: archive root not available, index kept."
        else:
            rescan["error"] = False
            rescan["message"] = f"Rescan finished: {count} entries indexed."
    finally:
        rescan["running"] = False


def _archive_context(request: Request, offset: int) -> dict[str, object]:
    offset = max(offset, 0)
    result = search.archive_entries(limit=ARCHIVE_LIMIT, offset=offset)
    return {
        "title": "Retro Archive",
        "groups": search.archive_groups(),
        "result": result,
        "offset": offset,
        "limit": ARCHIVE_LIMIT,
        "rescan": request.app.state.rescan,
    }


def _inbound_context(
    items: list[object], message: str | None = None, error: str | None = None
) -> dict[str, object]:
    return {
        "title": "Retro Archive",
        "items": items,
        "kinds": ENTRY_KINDS,
        "groups": TAXONOMY_GROUPS,
        "platforms": search.list_platforms(),
        "message": message,
        "error": error,
    }


def _search_context(
    q: str, platform: str, kind: str, offset: int
) -> dict[str, object]:
    offset = max(offset, 0)
    result = search.search_entries(q, platform, kind, limit=SEARCH_LIMIT, offset=offset)
    return {
        "title": "Retro Archive",
        "q": q,
        "platform": platform,
        "kind": kind,
        "result": result,
        "platforms": search.list_platforms(),
        "kinds": search.list_kinds(),
        "offset": offset,
        "limit": SEARCH_LIMIT,
    }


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
        app.state.rescan = {"running": False, "message": "", "error": False}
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

    @app.get("/inbound", response_class=HTMLResponse)
    async def inbound_page(request: Request) -> HTMLResponse:
        st = request.app.state
        items = await list_inbound(st.settings, st.aria2)
        return templates.TemplateResponse(
            request, "inbound.html", _inbound_context(items)
        )

    @app.get("/partials/inbound", response_class=HTMLResponse)
    async def inbound_partial(request: Request) -> HTMLResponse:
        st = request.app.state
        items = await list_inbound(st.settings, st.aria2)
        return templates.TemplateResponse(
            request, "partials/inbound.html", _inbound_context(items)
        )

    @app.post("/inbound/categorize", response_class=HTMLResponse)
    async def categorize_inbound(
        request: Request,
        item: str = Form(...),
        platform: str = Form(""),
        kind: str = Form(""),
        group: str = Form(""),
    ) -> HTMLResponse:
        st = request.app.state
        message: str | None = None
        error: str | None = None
        try:
            result = await categorize_item(
                st.settings, st.aria2, item, platform, kind, group
            )
        except InboundError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("categorize failed: %s", exc)
            error = "Categorization failed; nothing was moved."
        else:
            message = f"Categorized {result['entry_name']} into {result['path']}."
        items = await list_inbound(st.settings, st.aria2)
        return templates.TemplateResponse(
            request,
            "partials/inbound.html",
            _inbound_context(items, message, error),
        )

    @app.get("/search", response_class=HTMLResponse)
    async def search_page(
        request: Request,
        q: str = "",
        platform: str = "",
        kind: str = "",
        offset: int = 0,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "search.html", _search_context(q, platform, kind, offset)
        )

    @app.get("/partials/search", response_class=HTMLResponse)
    async def search_partial(
        request: Request,
        q: str = "",
        platform: str = "",
        kind: str = "",
        offset: int = 0,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "partials/search.html", _search_context(q, platform, kind, offset)
        )

    @app.get("/archive", response_class=HTMLResponse)
    async def archive_page(request: Request, offset: int = 0) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "archive.html", _archive_context(request, offset)
        )

    @app.get("/partials/archive", response_class=HTMLResponse)
    async def archive_partial(request: Request, offset: int = 0) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "partials/archive.html", _archive_context(request, offset)
        )

    @app.post("/archive/rescan", response_class=HTMLResponse)
    async def archive_rescan(
        request: Request, background_tasks: BackgroundTasks
    ) -> HTMLResponse:
        rescan = request.app.state.rescan
        if rescan["running"]:
            rescan["message"] = "Rescan is already running."
        else:
            rescan["running"] = True
            rescan["error"] = False
            rescan["message"] = "Rescan started."
            background_tasks.add_task(_run_rescan, request.app.state)
        return templates.TemplateResponse(
            request, "partials/archive.html", _archive_context(request, 0)
        )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
