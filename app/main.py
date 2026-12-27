# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""FastAPI application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from . import api, archive_view, backfill, contents, guides, logos, scanner, search, tools
from .aria2 import Aria2Client
from .config import Settings, ensure_dirs, get_settings
from .db import init_db, session_scope, utc_iso
from .entries import (
    EntryNotFound,
    EntryValidationError,
    load_entry,
    merge_target_device_spellings,
    set_entry_usb,
    update_entry,
)
from .inbound import InboundConflict, InboundError, categorize_item, human_age, list_inbound
from .inbox import InboxRequest
from .jobqueue import JobNotFound, JobNotRetryable, JobQueue
from .models import ENTRY_KINDS, PACKAGING_VALUES, TAXONOMY_GROUPS

log = logging.getLogger("retro-archive")
STATIC_DIR = Path(__file__).parent / "static"
TEMPLATES_DIR = Path(__file__).parent / "templates"


def _format_build_time(value: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _template_globals(request: Request) -> dict[str, str]:
    cfg = getattr(request.app.state, "settings", None)
    commit = (cfg.app_commit if cfg is not None else "dev").strip() or "dev"
    build_time = (cfg.app_build_time if cfg is not None else "").strip()
    short = commit[:7] if commit != "dev" else "dev"
    return {
        "app_commit": commit,
        "app_commit_short": short,
        "app_build_time": build_time,
        "app_build_time_display": _format_build_time(build_time),
        "app_asset_version": short,
    }


templates = Jinja2Templates(
    directory=TEMPLATES_DIR, context_processors=[_template_globals]
)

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
_RETURN_PATHS = ("/search", "/archive")
_KIND_LABELS = {
    "collection": "Collection",
    "game": "Game",
    "roms": "ROMs",
    "device_image": "Device image",
    "device_installation": "Device installation",
    "emulator": "Emulator",
    "magazine": "Magazine",
    "metadata": "Metadata",
    "book": "Book",
    "documentation": "Documentation",
    "tool": "Tool",
    "music": "Music",
    "video": "Video",
    "photos": "Photos",
    "savegame": "Savegame",
    "other": "Other",
}
_KIND_OPTIONS = [
    {"value": value, "label": _KIND_LABELS.get(value, value.replace("_", " ").capitalize())}
    for value in ENTRY_KINDS
]
_PACKAGING_OPTIONS = [
    {"value": value, "label": value.capitalize()} for value in PACKAGING_VALUES
]


def _clean_return_to(value: str) -> str:
    candidate = value.strip() if isinstance(value, str) else ""
    if not candidate or len(candidate) > 2000:
        return ""
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return ""
    if any(ord(char) < 32 or ord(char) == 127 for char in candidate):
        return ""
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return ""
    if parsed.scheme or parsed.netloc or parsed.path not in _RETURN_PATHS:
        return ""
    return candidate


def _usb_filter(value: object) -> str:
    """Normalize the USB filter to all (empty), on or off."""
    text = value.strip().lower() if isinstance(value, str) else ""
    if text in ("on", "1", "true", "yes"):
        return "on"
    if text in ("off", "0", "false", "no"):
        return "off"
    return ""


def _usb_filter_bool(value: str) -> bool | None:
    if value == "on":
        return True
    if value == "off":
        return False
    return None


def _query_offset(params: dict[str, str]) -> int:
    try:
        return max(int(params.get("offset", "0")), 0)
    except (TypeError, ValueError):
        return 0


def _parse_local_context_url(value: str) -> tuple[str, dict[str, str]]:
    clean = _clean_return_to(value)
    if not clean:
        return "", {}
    parsed = urlsplit(clean)
    params: dict[str, str] = {}
    for key, values in parse_qs(parsed.query, keep_blank_values=True).items():
        if values:
            params[key] = values[-1]
    return parsed.path, params


def _run_rescan(app_state: Any) -> None:
    """Rebuild the archive index in a worker thread and record the result."""
    rescan = app_state.rescan
    issues: list[dict[str, str]] = []
    try:
        count = scanner.rebuild_index(app_state.settings.archive_root, issues)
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
            rescan["issues"] = issues
            rescan["message"] = f"Rescan finished: {count} entries indexed."
    finally:
        rescan["finished_at"] = utc_iso()
        rescan["running"] = False


def _archive_context(
    request: Request,
    offset: int,
    updated: str = "",
    group: str = "",
    platform: str | None = None,
    usb: str = "",
) -> dict[str, object]:
    offset = max(offset, 0)
    group = group.strip() if isinstance(group, str) else ""
    platform_highlight = platform.strip() if isinstance(platform, str) else None
    if not group:
        platform_highlight = None
    usb_filter = _usb_filter(usb)
    result = search.archive_entries(
        limit=ARCHIVE_LIMIT,
        offset=offset,
        group=group,
        usb=_usb_filter_bool(usb_filter),
    )
    groups = search.archive_groups()
    return_params: list[tuple[str, str]] = []
    if group:
        return_params.append(("group", group))
    if platform_highlight is not None:
        return_params.append(("platform", platform_highlight))
    if usb_filter:
        return_params.append(("usb", usb_filter))
    if offset > 0:
        return_params.append(("offset", str(offset)))
    anchor = "#archive-entries"
    if platform_highlight is not None and any(
        item["group"] == group and item["platform"] == platform_highlight
        for item in groups
    ):
        anchor = f"#{archive_view.platform_anchor(group, platform_highlight)}"
    query = f"?{urlencode(return_params)}" if return_params else ""
    return_to = f"/archive{query}{anchor}"
    return {
        "title": "Retro Archive",
        "groups": groups,
        "group_families": archive_view.build_group_overview(groups),
        "archive_total_bytes": sum(int(item.get("total_bytes") or 0) for item in groups),
        "entry_families": archive_view.build_entry_families(result["sections"]),
        "result": result,
        "group": group,
        "platform": platform_highlight,
        "usb": usb_filter,
        "offset": offset,
        "limit": ARCHIVE_LIMIT,
        "return_to": return_to,
        "updated": updated,
        "logo_catalog": _logo_catalog(request.app.state.settings),
    }


def _database_ready() -> bool:
    try:
        with session_scope() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001
        log.warning("status check: index database unavailable: %s", exc)
        return False
    return True


def _system_checks(cfg: Settings) -> dict[str, object]:
    problems: list[str] = []
    database_ready = _database_ready()
    if not database_ready:
        problems.append("index database unavailable")
    archive_exists = cfg.archive_root.is_dir()
    archive_writable = False
    if not archive_exists:
        problems.append("archive folder missing")
    else:
        archive_writable = cfg.archive_writable()
        if not archive_writable:
            problems.append("archive folder not writable")
    status = {
        "state": "degraded" if problems else "ok",
        "reason": "; ".join(problems),
    }
    return {
        "status": status,
        "archive_exists": archive_exists,
        "archive_writable": archive_writable,
        "database_ready": database_ready,
    }


async def _aria2_status(client: Aria2Client) -> dict[str, object]:
    try:
        active = await client.active_gids(timeout=2.0)
        waiting = await client.waiting_gids(timeout=2.0)
    except Exception as exc:  # noqa: BLE001
        log.warning("aria2 status check failed: %s", exc)
        return {"reachable": False, "active": 0, "waiting": 0}
    return {"reachable": True, "active": len(active), "waiting": len(waiting)}


async def _admin_context(
    request: Request,
    device_backfill: dict[str, Any] | None = None,
    device_merge: dict[str, Any] | None = None,
) -> dict[str, object]:
    cfg = request.app.state.settings
    checks = _system_checks(cfg)
    indexed_devices = search.list_device_counts()
    device_variants = search.list_device_variants()
    system = {
        "status": checks["status"],
        "archive_root": str(cfg.archive_root),
        "archive_exists": checks["archive_exists"],
        "archive_writable": checks["archive_writable"],
        "config_dir": str(cfg.config_dir),
        "db_path": str(cfg.db_path),
        "database_ready": checks["database_ready"],
        "index_count": search.count_entries(),
    }
    return {
        "title": "Admin",
        "device_backfill": device_backfill,
        "device_merge": device_merge,
        "device_variants": device_variants,
        "devices": search.list_devices(),
        "indexed_devices": indexed_devices,
        "system": system,
        "aria2_status": await _aria2_status(request.app.state.aria2),
        "rescan": request.app.state.rescan,
    }


def _edit_form_values(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": entry["path"],
        "title": entry["title"],
        "kind": entry["kind"],
        "platform": entry["platform"],
        "packaging": entry["packaging"],
        "target_device": entry["target_device"],
        "tags": entry["tags_text"],
        "notes": entry["notes"],
        "duplicate_of": entry["duplicate_of"],
        "usb": entry["usb"],
        "needs_extract": entry["needs_extract"],
    }


def _edit_context(
    entry: dict[str, Any] | None,
    form: dict[str, Any] | None,
    error: str | None = None,
    device_options: list[str] | None = None,
    return_to: str = "",
    path: str = "",
) -> dict[str, object]:
    clean_return = _clean_return_to(return_to)
    target_path = entry["path"] if entry else (form or {}).get("path", "") or path
    cancel_params: dict[str, str] = {}
    if target_path:
        cancel_params["path"] = target_path
    if target_path and clean_return:
        cancel_params["return_to"] = clean_return
    cancel_url = f"/archive/entry?{urlencode(cancel_params)}" if cancel_params else "/archive"
    return {
        "title": "Edit metadata",
        "entry": entry,
        "form": form,
        "error": error,
        "kinds": ENTRY_KINDS,
        "kind_options": _KIND_OPTIONS,
        "platforms": search.list_platforms(),
        "devices": device_options or [],
        "packaging_values": PACKAGING_VALUES,
        "packaging_options": _PACKAGING_OPTIONS,
        "target_device_required": target_path.startswith("12_Device_Installations/"),
        "return_to": clean_return,
        "cancel_url": cancel_url,
    }


async def _entry_detail_context(
    cfg: Settings,
    path: str,
    *,
    cache: contents.FolderContentsCache,
    preview: dict[str, str] | None = None,
    guide_error: str | None = None,
    fetch_url: str = "",
    saved: bool = False,
    updated: bool = False,
    usb_saved: bool = False,
    error: str | None = None,
    subdir: str = "",
    contents_offset: int = 0,
    contents_q: str = "",
    contents_sort: str = "name",
    file: str = "",
    return_to: str = "",
) -> tuple[dict[str, object], int]:
    clean_return = _clean_return_to(return_to)
    clean_contents_q = contents.normalize_query(contents_q)
    clean_contents_sort = contents.normalize_sort(contents_sort)
    entry: dict[str, Any] | None = None
    guide: dict[str, Any] | None = None
    error_message = error
    status = 200
    try:
        entry = load_entry(cfg.archive_root, path)
        guide = guides.load_guide(cfg.archive_root, path)
    except EntryNotFound as exc:
        error_message = str(exc)
        status = 404
    except (EntryValidationError, guides.GuideError) as exc:
        error_message = str(exc)
        status = 400
    contents_data: dict[str, Any] | None = None
    contents_error: str | None = None
    contents_pending = False
    media_preview: dict[str, str] | None = None
    if entry is not None:
        try:
            contents_data = await cache.list_folder(
                cfg.archive_root,
                path,
                subdir=subdir,
                offset=contents_offset,
                q=clean_contents_q,
                sort=clean_contents_sort,
            )
        except contents.ContentsPending as exc:
            contents_error = str(exc)
            contents_pending = True
        except contents.ContentsError as exc:
            contents_error = str(exc)
        if file:
            try:
                target, mime, kind, relative = contents.resolve_media_file(
                    cfg.archive_root, path, file
                )
            except contents.ContentsError as exc:
                contents_error = contents_error or str(exc)
            else:
                media_preview = {
                    "name": target.name,
                    "relative_path": relative,
                    "media_type": mime,
                    "media_kind": kind,
                }
    default_url = guide["url"] if guide and guide.get("url") else ""
    context: dict[str, object] = {
        "title": entry["title"] if entry else "Entry",
        "entry": entry,
        "contents": contents_data,
        "contents_error": contents_error,
        "contents_pending": contents_pending,
        "contents_offset": (
            contents_data["offset"] if contents_data is not None else max(contents_offset, 0)
        ),
        "contents_q": clean_contents_q,
        "contents_sort": clean_contents_sort,
        "media_preview": media_preview,
        "guide": guide,
        "guide_preview": preview,
        "guide_error": guide_error,
        "fetch_url": fetch_url or default_url,
        "saved": saved,
        "updated": updated,
        "usb_saved": usb_saved,
        "error": error_message,
        "return_to": clean_return,
        "back_url": clean_return or "/archive",
        "back_label": "Back to results" if clean_return else "Back to archive",
        "logo_catalog": _logo_catalog(cfg),
    }
    return context, status


def _entry_contents_url(
    *,
    path: str,
    subdir: str = "",
    contents_q: str = "",
    contents_sort: str = "name",
    contents_offset: int = 0,
    return_to: str = "",
) -> str:
    params: list[tuple[str, str]] = [("path", path)]
    if subdir:
        params.append(("subdir", subdir))
    clean_q = contents.normalize_query(contents_q)
    if clean_q:
        params.append(("contents_q", clean_q))
    clean_sort = contents.normalize_sort(contents_sort)
    if clean_sort != "name":
        params.append(("contents_sort", clean_sort))
    if contents_offset > 0:
        params.append(("contents_offset", str(contents_offset)))
    clean_return = _clean_return_to(return_to)
    if clean_return:
        params.append(("return_to", clean_return))
    return "/archive/entry?" + urlencode(params) + "#contents"


def _form_bool(value: str) -> bool:
    return (value or "").strip().lower() in ("1", "true", "on", "yes")


def _download_form() -> dict[str, object]:
    return {
        "url": "",
        "guide_url": "",
        "title": "",
        "note": "",
        "force": False,
        "platform": "",
        "kind": "",
        "group": "",
        "target_device": "",
    }


def _validation_message(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "invalid request"
    first = errors[0]
    message = str(first.get("msg") or "invalid request")
    if message.startswith("Value error, "):
        message = message[len("Value error, ") :]
    location = ".".join(str(part) for part in first.get("loc", ()) if part != "__root__")
    return f"{location}: {message}" if location else message


def _index_context(
    request: Request,
    *,
    form: dict[str, object] | None = None,
    message: str | None = None,
    error: str | None = None,
    queued: int = 0,
    show_hidden: bool = False,
) -> dict[str, object]:
    cfg = request.app.state.settings
    jobs = request.app.state.queue.list_jobs(include_hidden=show_hidden)
    if queued > 0:
        queued_job = next((job for job in jobs if job["id"] == queued), None)
        if queued_job is not None and queued_job["category_status"] == "pending":
            message = (
                f"Download job #{queued} queued; it will be categorized after the download."
            )
        else:
            message = f"Download job #{queued} queued."
    return {
        "title": "Retro Archive",
        "status": _landing_status(cfg),
        "jobs": jobs,
        "show_hidden": show_hidden,
        "platforms": search.list_platforms(),
        "kinds": ENTRY_KINDS,
        "kind_options": _KIND_OPTIONS,
        "groups": TAXONOMY_GROUPS,
        "group_families": archive_view.build_group_choices(list(TAXONOMY_GROUPS)),
        "devices": search.list_devices(),
        "form": form or _download_form(),
        "message": message,
        "error": error,
    }


def _jobs_context(queue: JobQueue, show_hidden: bool) -> dict[str, object]:
    return {
        "title": "Retro Archive",
        "jobs": queue.list_jobs(include_hidden=show_hidden),
        "show_hidden": show_hidden,
    }


def _jobs_redirect(show_hidden: bool) -> str:
    return "/?show_hidden=1#downloads" if show_hidden else "/#downloads"


def _inbound_context(
    items: list[object],
    message: str | None = None,
    error: str | None = None,
    device_options: list[str] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, object]:
    return {
        "title": "Retro Archive",
        "items": items,
        "kinds": ENTRY_KINDS,
        "kind_options": _KIND_OPTIONS,
        "groups": TAXONOMY_GROUPS,
        "group_families": archive_view.build_group_choices(list(TAXONOMY_GROUPS)),
        "platforms": search.list_platforms(),
        "devices": device_options if device_options is not None else search.list_devices(),
        "form": form or {},
        "message": message,
        "error": error,
    }


def _logo_catalog(cfg: Settings) -> logos.LogoCatalog:
    """Load platform and device logos without letting filesystem errors escape."""
    try:
        return logos.load_logos(cfg.archive_root)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not load logos: %s", exc)
        return logos.LogoCatalog()


def _search_context(
    cfg: Settings,
    q: str,
    platform: str,
    kind: str,
    device: str,
    usb: str,
    offset: int,
) -> dict[str, object]:
    offset = max(offset, 0)
    usb_filter = _usb_filter(usb)
    result = search.search_entries(
        q,
        platform,
        kind,
        device,
        usb=_usb_filter_bool(usb_filter),
        limit=SEARCH_LIMIT,
        offset=offset,
    )
    return_params: list[tuple[str, str]] = []
    for key, value in (
        ("q", q),
        ("platform", platform),
        ("kind", kind),
        ("device", device),
        ("usb", usb_filter),
    ):
        if value:
            return_params.append((key, value))
    if offset > 0:
        return_params.append(("offset", str(offset)))
    return_to = "/search" + (f"?{urlencode(return_params)}" if return_params else "")
    return {
        "title": "Retro Archive",
        "q": q,
        "platform": platform,
        "kind": kind,
        "device": device,
        "usb": usb_filter,
        "result": result,
        "platforms": search.list_platforms(),
        "kinds": search.list_kinds(),
        "devices": search.list_devices(),
        "offset": offset,
        "limit": SEARCH_LIMIT,
        "return_to": return_to,
        "logo_catalog": _logo_catalog(cfg),
    }


def _landing_status(cfg: Settings) -> dict[str, str]:
    """Compute the landing page status without letting errors escape."""
    status = _system_checks(cfg)["status"]
    return status if isinstance(status, dict) else {"state": "degraded", "reason": ""}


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
        try:
            tools.sync_tools(cfg.archive_root)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not synchronize archive tools: %s", exc)
        init_db(cfg.db_path)
        rescan_state: dict[str, Any] = {
            "running": False,
            "message": "",
            "error": False,
            "issues": [],
            "finished_at": "",
        }
        scan_issues: list[dict[str, str]] = []
        try:
            count = scanner.rebuild_index(cfg.archive_root, scan_issues)
        except Exception:  # noqa: BLE001
            log.exception("archive index rebuild failed")
        else:
            if count is not None:
                rescan_state["issues"] = scan_issues
            rescan_state["finished_at"] = utc_iso()
        if not cfg.archive_writable():
            log.error("ARCHIVE_ROOT %s is not writable, downloads and moves will fail", cfg.archive_root)
        client = aria2 or Aria2Client(cfg.aria2_rpc_url, cfg.aria2_secret)
        queue = JobQueue(cfg, client)
        app.state.settings = cfg
        app.state.aria2 = client
        app.state.queue = queue
        app.state.contents_cache = contents.FolderContentsCache()
        app.state.rescan = rescan_state
        if start_background:
            await queue.start()
        log.info("started (archive=%s, config=%s)", cfg.archive_root, cfg.config_dir)
        try:
            yield
        finally:
            await app.state.contents_cache.aclose()
            if start_background:
                await queue.stop()
            await client.aclose()

    app = FastAPI(title="retro-archive", lifespan=lifespan)
    app.include_router(api.router)

    @app.middleware("http")
    async def html_cache_control(request: Request, call_next):
        response = await call_next(request)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request, queued: int = 0, show_hidden: int = 0) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "index.html",
            _index_context(request, queued=queued, show_hidden=bool(show_hidden)),
        )

    @app.post("/downloads", response_class=HTMLResponse)
    async def start_download(
        request: Request,
        url: str = Form(""),
        guide_url: str = Form(""),
        title: str = Form(""),
        note: str = Form(""),
        force: bool = Form(False),
        platform: str = Form(""),
        kind: str = Form(""),
        group: str = Form(""),
        target_device: str = Form(""),
    ):
        form = {
            "url": url,
            "guide_url": guide_url,
            "title": title,
            "note": note,
            "force": force,
            "platform": platform,
            "kind": kind,
            "group": group,
            "target_device": target_device,
        }
        try:
            payload = InboxRequest(
                url=url,
                guide_url=guide_url,
                title=title,
                note=note,
                force=force,
                platform=platform,
                kind=kind,
                group=group,
                target_device=target_device,
            )
        except ValidationError as exc:
            return templates.TemplateResponse(
                request,
                "index.html",
                _index_context(request, form=form, error=_validation_message(exc)),
                status_code=400,
            )
        queue = request.app.state.queue
        try:
            job, created = queue.enqueue(
                payload.url,
                payload.title,
                payload.note,
                force=payload.force,
                platform=payload.platform,
                kind=payload.kind,
                group=payload.group,
                guide_url=payload.guide_url,
                target_device=payload.target_device,
                urls=payload.urls,
            )
        except InboundConflict as exc:
            return templates.TemplateResponse(
                request,
                "index.html",
                _index_context(request, form=form, error=str(exc)),
                status_code=409,
            )
        except InboundError as exc:
            return templates.TemplateResponse(
                request,
                "index.html",
                _index_context(request, form=form, error=str(exc)),
                status_code=400,
            )
        if not created:
            return templates.TemplateResponse(
                request,
                "index.html",
                _index_context(
                    request,
                    form=form,
                    error=f"URL is already queued or finished as job #{job['id']}.",
                ),
                status_code=409,
            )
        location = f"/?{urlencode({'queued': job['id']})}#downloads"
        return RedirectResponse(location, status_code=303)

    @app.get("/partials/jobs", response_class=HTMLResponse)
    async def jobs_partial(request: Request, show_hidden: int = 0) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/jobs.html",
            _jobs_context(request.app.state.queue, bool(show_hidden)),
        )

    @app.post("/jobs/{job_id}/cancel")
    async def cancel_job(
        request: Request, job_id: int, show_hidden: str = Form("")
    ):
        queue = request.app.state.queue
        outcome = await queue.cancel(job_id)
        if outcome == "not_found":
            raise HTTPException(status_code=404, detail="Job not found.")
        if outcome == "conflict":
            raise HTTPException(
                status_code=409,
                detail="Only queued or running jobs can be cancelled.",
            )
        if outcome == "aria2_error":
            raise HTTPException(
                status_code=502,
                detail="Could not stop aria2 download; job is still running.",
            )
        hidden = _form_bool(show_hidden)
        if request.headers.get("HX-Request") == "true":
            return templates.TemplateResponse(
                request, "partials/jobs.html", _jobs_context(queue, hidden)
            )
        return RedirectResponse(_jobs_redirect(hidden), status_code=303)

    @app.post("/jobs/{job_id}/retry")
    async def retry_job(
        request: Request, job_id: int, show_hidden: str = Form("")
    ):
        queue = request.app.state.queue
        try:
            queue.retry(job_id)
        except JobNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except JobNotRetryable as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except InboundConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except InboundError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.exception("job retry failed: %s", exc)
            raise HTTPException(status_code=500, detail="Job retry failed.") from exc
        hidden = _form_bool(show_hidden)
        if request.headers.get("HX-Request") == "true":
            return templates.TemplateResponse(
                request, "partials/jobs.html", _jobs_context(queue, hidden)
            )
        return RedirectResponse(_jobs_redirect(hidden), status_code=303)

    @app.post("/jobs/{job_id}/dismiss")
    async def dismiss_job(
        request: Request, job_id: int, show_hidden: str = Form("")
    ):
        queue = request.app.state.queue
        if not queue.dismiss(job_id):
            raise HTTPException(
                status_code=409,
                detail="Only failed or cancelled jobs can be dismissed.",
            )
        hidden = _form_bool(show_hidden)
        if request.headers.get("HX-Request") == "true":
            return templates.TemplateResponse(
                request, "partials/jobs.html", _jobs_context(queue, hidden)
            )
        return RedirectResponse(_jobs_redirect(hidden), status_code=303)

    @app.post("/jobs/{job_id}/hide")
    async def hide_job(
        request: Request, job_id: int, show_hidden: str = Form("")
    ):
        queue = request.app.state.queue
        if not queue.hide(job_id):
            raise HTTPException(
                status_code=409,
                detail="Only visible finished jobs can be hidden.",
            )
        hidden = _form_bool(show_hidden)
        if request.headers.get("HX-Request") == "true":
            return templates.TemplateResponse(
                request, "partials/jobs.html", _jobs_context(queue, hidden)
            )
        return RedirectResponse(_jobs_redirect(hidden), status_code=303)

    @app.post("/jobs/{job_id}/unhide")
    async def unhide_job(
        request: Request, job_id: int, show_hidden: str = Form("")
    ):
        queue = request.app.state.queue
        if not queue.unhide(job_id):
            raise HTTPException(
                status_code=409,
                detail="Only hidden finished jobs can be restored.",
            )
        hidden = _form_bool(show_hidden)
        if request.headers.get("HX-Request") == "true":
            return templates.TemplateResponse(
                request, "partials/jobs.html", _jobs_context(queue, hidden)
            )
        return RedirectResponse(_jobs_redirect(hidden), status_code=303)

    @app.post("/jobs/hide-finished")
    async def hide_finished_jobs(
        request: Request, show_hidden: str = Form("")
    ):
        queue = request.app.state.queue
        queue.hide_finished()
        hidden = _form_bool(show_hidden)
        if request.headers.get("HX-Request") == "true":
            return templates.TemplateResponse(
                request, "partials/jobs.html", _jobs_context(queue, hidden)
            )
        return RedirectResponse(_jobs_redirect(hidden), status_code=303)

    @app.get("/inbound", response_class=HTMLResponse)
    async def inbound_page(request: Request) -> HTMLResponse:
        st = request.app.state
        items = await list_inbound(st.settings, st.aria2)
        return templates.TemplateResponse(
            request,
            "inbound.html",
            _inbound_context(
                items, device_options=search.list_devices()
            ),
        )

    @app.get("/partials/inbound", response_class=HTMLResponse)
    async def inbound_partial(request: Request) -> HTMLResponse:
        st = request.app.state
        items = await list_inbound(st.settings, st.aria2)
        return templates.TemplateResponse(
            request,
            "partials/inbound.html",
            _inbound_context(
                items, device_options=search.list_devices()
            ),
        )

    @app.post("/inbound/categorize", response_class=HTMLResponse)
    async def categorize_inbound(
        request: Request,
        background_tasks: BackgroundTasks,
        item: str = Form(...),
        platform: str = Form(""),
        kind: str = Form(""),
        group: str = Form(""),
        target_device: str = Form(""),
    ) -> HTMLResponse:
        st = request.app.state
        message: str | None = None
        error: str | None = None
        form = {
            "item": item,
            "platform": platform,
            "kind": kind,
            "group": group,
            "target_device": target_device,
        }
        try:
            result = await categorize_item(
                st.settings, st.aria2, item, platform, kind, group, target_device
            )
        except InboundError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("categorize failed: %s", exc)
            error = "Categorization failed; nothing was moved."
        else:
            message = f"Categorized {result['entry_name']} into {result['path']}."
            if result.get("guide_url"):
                background_tasks.add_task(
                    guides.fetch_and_store_quiet,
                    st.settings.archive_root,
                    result["path"],
                    result["guide_url"],
                )
        items = await list_inbound(st.settings, st.aria2)
        return templates.TemplateResponse(
            request,
            "partials/inbound.html",
            _inbound_context(
                items,
                message,
                error,
                device_options=search.list_devices(),
                form=form if error else None,
            ),
        )

    @app.get("/search", response_class=HTMLResponse)
    async def search_page(
        request: Request,
        q: str = "",
        platform: str = "",
        kind: str = "",
        device: str = "",
        usb: str = "",
        offset: int = 0,
    ) -> HTMLResponse:
        template = (
            "partials/search.html"
            if request.headers.get("HX-Request") == "true"
            else "search.html"
        )
        return templates.TemplateResponse(
            request,
            template,
            _search_context(
                request.app.state.settings, q, platform, kind, device, usb, offset
            ),
        )

    @app.get("/partials/search", response_class=HTMLResponse)
    async def search_partial(
        request: Request,
        q: str = "",
        platform: str = "",
        kind: str = "",
        device: str = "",
        usb: str = "",
        offset: int = 0,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/search.html",
            _search_context(
                request.app.state.settings, q, platform, kind, device, usb, offset
            ),
        )

    @app.get("/archive", response_class=HTMLResponse)
    async def archive_page(
        request: Request,
        offset: int = 0,
        updated: str = "",
        group: str = "",
        platform: str | None = None,
        usb: str = "",
    ) -> HTMLResponse:
        template = (
            "partials/archive.html"
            if request.headers.get("HX-Request") == "true"
            else "archive.html"
        )
        return templates.TemplateResponse(
            request,
            template,
            _archive_context(
                request, offset, updated, group=group, platform=platform, usb=usb
            ),
        )

    @app.get("/admin", response_class=HTMLResponse)
    async def admin_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "admin.html", await _admin_context(request)
        )

    @app.get("/partials/admin", response_class=HTMLResponse)
    async def admin_partial(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request, "partials/admin.html", await _admin_context(request)
        )

    @app.get("/archive/entry", response_class=HTMLResponse)
    async def archive_entry_page(
        request: Request,
        path: str = "",
        saved: int = 0,
        updated: int = 0,
        usb_saved: int = 0,
        subdir: str = "",
        file: str = "",
        contents_offset: int = 0,
        contents_q: str = "",
        contents_sort: str = "name",
        return_to: str = "",
    ) -> HTMLResponse:
        cfg = request.app.state.settings
        context, status = await _entry_detail_context(
            cfg,
            path,
            cache=request.app.state.contents_cache,
            saved=bool(saved),
            updated=bool(updated),
            usb_saved=bool(usb_saved),
            subdir=subdir,
            contents_offset=contents_offset,
            contents_q=contents_q,
            contents_sort=contents_sort,
            file=file,
            return_to=return_to,
        )
        return templates.TemplateResponse(
            request, "archive_entry.html", context, status_code=status
        )

    @app.get("/partials/archive/contents", response_class=HTMLResponse)
    async def archive_contents_partial(
        request: Request,
        path: str = "",
        subdir: str = "",
        contents_offset: int = 0,
        contents_q: str = "",
        contents_sort: str = "name",
        return_to: str = "",
        history: str = "",
    ) -> HTMLResponse:
        cfg = request.app.state.settings
        context, status = await _entry_detail_context(
            cfg,
            path,
            cache=request.app.state.contents_cache,
            subdir=subdir,
            contents_offset=contents_offset,
            contents_q=contents_q,
            contents_sort=contents_sort,
            return_to=return_to,
        )
        canonical = _entry_contents_url(
            path=path,
            subdir=subdir,
            contents_q=str(context["contents_q"]),
            contents_sort=str(context["contents_sort"]),
            contents_offset=int(context["contents_offset"]),
            return_to=return_to,
        )
        header = "HX-Push-Url" if history == "push" else "HX-Replace-Url"
        return templates.TemplateResponse(
            request,
            "partials/entry_contents.html",
            context,
            status_code=status,
            headers={header: canonical},
        )

    @app.post("/archive/usb")
    async def archive_usb_toggle(
        request: Request,
        path: str = Form(""),
        usb: str = Form(""),
        origin: str = Form("entry"),
        return_to: str = Form(""),
    ) -> Response:
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            updated = set_entry_usb(cfg.archive_root, path, _form_bool(usb))
        except EntryNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except EntryValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.exception("could not update USB flag for %s: %s", path, exc)
            raise HTTPException(status_code=500, detail="entry update failed") from exc
        if (
            request.headers.get("HX-Request") == "true"
            and origin in ("archive", "search")
        ):
            context_path, params = _parse_local_context_url(clean_return)
            if origin == "archive" and context_path == "/archive":
                platform = params["platform"] if "platform" in params else None
                return templates.TemplateResponse(
                    request,
                    "partials/archive.html",
                    _archive_context(
                        request,
                        _query_offset(params),
                        group=params.get("group", ""),
                        platform=platform,
                        usb=params.get("usb", ""),
                    ),
                )
            if origin == "search" and context_path == "/search":
                return templates.TemplateResponse(
                    request,
                    "partials/search.html",
                    _search_context(
                        cfg,
                        params.get("q", ""),
                        params.get("platform", ""),
                        params.get("kind", ""),
                        params.get("device", ""),
                        params.get("usb", ""),
                        _query_offset(params),
                    ),
                )
        if origin in ("archive", "search") and clean_return:
            return RedirectResponse(clean_return, status_code=303)
        redirect_params: list[tuple[str, str]] = [
            ("path", str(updated["path"])),
            ("usb_saved", "1"),
        ]
        if clean_return:
            redirect_params.append(("return_to", clean_return))
        location = f"/archive/entry?{urlencode(redirect_params)}"
        return RedirectResponse(location, status_code=303)

    @app.api_route("/archive/file", methods=["GET", "HEAD"])
    async def archive_media_file(
        request: Request, path: str = "", file: str = ""
    ) -> FileResponse:
        cfg = request.app.state.settings
        try:
            target, mime, _kind, _relative = contents.resolve_media_file(
                cfg.archive_root, path, file
            )
        except contents.ContentsNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except contents.ContentsUnsupported as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc
        except contents.ContentsValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except contents.ContentsError as exc:
            log.warning("could not resolve media file %s: %s", file, exc)
            raise HTTPException(status_code=500, detail="media file unavailable") from exc
        return FileResponse(
            target,
            media_type=mime,
            filename=target.name,
            content_disposition_type="inline",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=3600",
            },
        )

    @app.api_route("/archive/download", methods=["GET", "HEAD"])
    async def archive_download_file(
        request: Request, path: str = "", file: str = ""
    ) -> FileResponse:
        cfg = request.app.state.settings
        try:
            target, _mime, _kind, _relative = contents.resolve_file(
                cfg.archive_root, path, file
            )
        except contents.ContentsNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except contents.ContentsValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except contents.ContentsError as exc:
            log.warning("could not resolve download file %s: %s", file, exc)
            raise HTTPException(status_code=500, detail="file unavailable") from exc
        return FileResponse(
            target,
            media_type="application/octet-stream",
            filename=target.name,
            content_disposition_type="attachment",
            headers={
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, max-age=3600",
            },
        )

    @app.post("/archive/guide/fetch", response_class=HTMLResponse)
    async def archive_guide_fetch(
        request: Request,
        path: str = Form(""),
        url: str = Form(""),
        return_to: str = Form(""),
    ) -> HTMLResponse:
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            clean_url = guides.normalize_guide_url(url)
            text = await guides.fetch_guide_text(clean_url)
        except guides.GuideValidationError as exc:
            context, status = await _entry_detail_context(
                cfg,
                path,
                cache=request.app.state.contents_cache,
                guide_error=str(exc),
                fetch_url=url,
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request,
                "archive_entry.html",
                context,
                status_code=status if status != 200 else 400,
            )
        except guides.GuideFetchError as exc:
            context, status = await _entry_detail_context(
                cfg,
                path,
                cache=request.app.state.contents_cache,
                guide_error=str(exc),
                fetch_url=url,
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request,
                "archive_entry.html",
                context,
                status_code=status if status != 200 else 502,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("guide fetch failed: %s", exc)
            context, status = await _entry_detail_context(
                cfg,
                path,
                cache=request.app.state.contents_cache,
                guide_error="Could not fetch guide page; see logs.",
                fetch_url=url,
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request,
                "archive_entry.html",
                context,
                status_code=status if status != 200 else 502,
            )
        context, status = await _entry_detail_context(
            cfg,
            path,
            cache=request.app.state.contents_cache,
            preview={"url": clean_url, "text": text},
            fetch_url=clean_url,
            return_to=clean_return,
        )
        return templates.TemplateResponse(
            request, "archive_entry.html", context, status_code=status
        )

    @app.post("/archive/guide", response_class=HTMLResponse)
    async def archive_guide_save(
        request: Request,
        path: str = Form(""),
        url: str = Form(""),
        text: str = Form(""),
        return_to: str = Form(""),
    ):
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            guides.save_guide(cfg.archive_root, path, url, text)
        except guides.GuideNotFound as exc:
            context, _status = await _entry_detail_context(
                cfg,
                path,
                cache=request.app.state.contents_cache,
                preview={"url": url, "text": text},
                error=str(exc),
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request, "archive_entry.html", context, status_code=404
            )
        except guides.GuideError as exc:
            context, status = await _entry_detail_context(
                cfg,
                path,
                cache=request.app.state.contents_cache,
                preview={"url": url, "text": text},
                error=str(exc),
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request,
                "archive_entry.html",
                context,
                status_code=status if status != 200 else 400,
            )
        redirect_params = {"path": path, "saved": "1"}
        if clean_return:
            redirect_params["return_to"] = clean_return
        location = f"/archive/entry?{urlencode(redirect_params)}#guide"
        return RedirectResponse(location, status_code=303)

    @app.get("/archive/edit", response_class=HTMLResponse)
    async def archive_edit_page(
        request: Request, path: str = "", return_to: str = ""
    ) -> HTMLResponse:
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            entry = load_entry(cfg.archive_root, path)
        except EntryNotFound as exc:
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    None,
                    None,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    path=path,
                ),
                status_code=404,
            )
        except EntryValidationError as exc:
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    None,
                    None,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    path=path,
                ),
                status_code=400,
            )
        return templates.TemplateResponse(
            request,
            "archive_edit.html",
            _edit_context(
                entry,
                _edit_form_values(entry),
                device_options=search.list_devices(),
                return_to=clean_return,
            ),
        )

    @app.post("/archive/edit")
    async def archive_edit_save(
        request: Request,
        path: str = Form(""),
        title: str = Form(""),
        kind: str = Form(""),
        platform: str = Form(""),
        packaging: str = Form(""),
        target_device: str = Form(""),
        tags: str = Form(""),
        notes: str = Form(""),
        duplicate_of: str = Form(""),
        usb: str = Form(""),
        needs_extract: str = Form(""),
        return_to: str = Form(""),
    ):
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        form = {
            "path": path,
            "title": title,
            "kind": kind,
            "platform": platform,
            "packaging": packaging,
            "target_device": target_device,
            "tags": tags,
            "notes": notes,
            "duplicate_of": duplicate_of,
            "usb": _form_bool(usb),
            "needs_extract": _form_bool(needs_extract),
        }
        try:
            updated = update_entry(
                cfg.archive_root,
                path,
                title=title,
                kind=kind,
                platform=platform,
                packaging=packaging,
                tags_text=tags,
                notes=notes,
                target_device=target_device,
                duplicate_of=duplicate_of,
                usb=form["usb"],
                needs_extract=form["needs_extract"],
            )
        except EntryNotFound as exc:
            entry = None
            try:
                entry = load_entry(cfg.archive_root, path)
            except (EntryNotFound, EntryValidationError):
                entry = None
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    entry,
                    form,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                ),
                status_code=404,
            )
        except EntryValidationError as exc:
            entry = None
            try:
                entry = load_entry(cfg.archive_root, path)
            except (EntryNotFound, EntryValidationError):
                entry = None
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    entry,
                    form,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                ),
                status_code=400,
            )
        redirect_params = {"path": updated["path"], "updated": "1"}
        if clean_return:
            redirect_params["return_to"] = clean_return
        location = f"/archive/entry?{urlencode(redirect_params)}"
        return RedirectResponse(location, status_code=303)

    @app.get("/partials/archive", response_class=HTMLResponse)
    async def archive_partial(
        request: Request,
        offset: int = 0,
        group: str = "",
        platform: str | None = None,
        usb: str = "",
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/archive.html",
            _archive_context(
                request, offset, group=group, platform=platform, usb=usb
            ),
        )

    @app.post("/admin/rescan", response_class=HTMLResponse)
    async def admin_rescan(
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
            request,
            "partials/admin.html",
            await _admin_context(request),
        )

    @app.post("/admin/backfill-devices/preview", response_class=HTMLResponse)
    async def admin_device_backfill_preview(request: Request) -> HTMLResponse:
        cfg = request.app.state.settings
        result: dict[str, Any]
        try:
            preview = backfill.preview_device_backfill(cfg)
        except Exception as exc:  # noqa: BLE001
            log.exception("device backfill preview failed: %s", exc)
            result = {
                "mode": "preview",
                "error": "Device backfill preview failed; see logs.",
            }
        else:
            result = {"mode": "preview", **preview}
        return templates.TemplateResponse(
            request,
            "partials/admin.html",
            await _admin_context(request, result),
        )

    @app.post("/admin/backfill-devices/apply", response_class=HTMLResponse)
    async def admin_device_backfill_apply(request: Request) -> HTMLResponse:
        cfg = request.app.state.settings
        form = await request.form()
        path_values = [str(value) for value in form.getlist("path")]
        device_values = [str(value) for value in form.getlist("device")]
        result: dict[str, Any]
        if len(path_values) != len(device_values):
            result = {
                "mode": "apply",
                "error": "Invalid assignment form.",
            }
        else:
            assignments = [
                {"path": path, "device": device}
                for path, device in zip(path_values, device_values)
            ]
            try:
                applied = backfill.apply_device_backfill(cfg, assignments)
            except Exception as exc:  # noqa: BLE001
                log.exception("device backfill apply failed: %s", exc)
                result = {
                    "mode": "apply",
                    "error": "Device backfill apply failed; see logs.",
                }
            else:
                result = {"mode": "apply", **applied}
                try:
                    result["remaining"] = backfill.preview_device_backfill(cfg)
                except Exception as exc:  # noqa: BLE001
                    log.exception("device backfill re-scan failed: %s", exc)
                    result["remaining"] = {
                        "available": False,
                        "items": [],
                        "errors": [],
                    }
        return templates.TemplateResponse(
            request,
            "partials/admin.html",
            await _admin_context(request, result),
        )

    @app.post("/admin/devices/merge", response_class=HTMLResponse)
    async def admin_devices_merge(
        request: Request, target_device: str = Form("")
    ) -> HTMLResponse:
        cfg = request.app.state.settings
        target = target_device.strip()
        variants = search.list_device_variants()
        selected = next(
            (
                variant
                for variant in variants
                if any(item["device"] == target for item in variant["devices"])
            ),
            None,
        )
        if selected is None:
            result: dict[str, Any] = {
                "target": target,
                "applied": [],
                "failed": [],
                "error": "Choose an existing device spelling variant.",
            }
        else:
            try:
                result = merge_target_device_spellings(cfg.archive_root, target)
            except Exception as exc:  # noqa: BLE001
                log.exception("device spelling merge failed: %s", exc)
                result = {
                    "target": target,
                    "applied": [],
                    "failed": [],
                    "error": "Device spelling merge failed; see logs.",
                }
        return templates.TemplateResponse(
            request,
            "partials/admin.html",
            await _admin_context(request, device_merge=result),
        )

    @app.get("/logos/{kind}/{name}")
    async def logo_file(request: Request, kind: str, name: str) -> Response:
        if kind not in ("platform", "device"):
            raise HTTPException(status_code=404)
        catalog = _logo_catalog(request.app.state.settings)
        logo = catalog.lookup(kind, name)
        if logo is None:
            raise HTTPException(status_code=404)
        try:
            data = logo.path.read_bytes()
        except OSError as exc:
            log.warning("cannot read logo %s: %s", logo.path, exc)
            raise HTTPException(status_code=404) from exc
        return Response(
            content=data,
            media_type=logo.media_type,
            headers=logos.LOGO_RESPONSE_HEADERS,
        )

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
