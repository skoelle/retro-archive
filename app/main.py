# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
"""FastAPI application factory."""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from pydantic import ValidationError

from . import api, archive_view, backfill, backup, contents, guides, logos, scanner, search, tools
from .aria2 import Aria2Client
from .config import Settings, ensure_dirs, get_settings, root_writable
from .db import init_db, session_scope, utc_iso
from .entries import (
    EntryNotFound,
    EntryValidationError,
    load_entry,
    merge_target_device_spellings,
    move_entry,
    set_entry_no_usb,
    update_entry,
)
from .inbound import InboundConflict, InboundError, categorize_item, human_age, list_inbound
from .inbox import InboxRequest
from .jobqueue import JobNotFound, JobNotRetryable, JobQueue
from .locations import (
    LOCAL,
    LocationError,
    configured_locations,
    label_for,
    require_location,
    root_for,
)
from .models import ENTRY_KINDS, PACKAGING_VALUES, TAXONOMY_GROUPS

log = logging.getLogger("retro-archive")
STATIC_DIR = Path(__file__).parent / "static"
TEMPLATES_DIR = Path(__file__).parent / "templates"


def _format_build_time(value: str, tz: tzinfo = timezone.utc) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")


def _template_globals(request: Request) -> dict[str, str]:
    cfg = getattr(request.app.state, "settings", None)
    commit = (cfg.app_commit if cfg is not None else "dev").strip() or "dev"
    build_time = (cfg.app_build_time if cfg is not None else "").strip()
    short = commit[:7] if commit != "dev" else "dev"
    tz = cfg.tzinfo if cfg is not None else timezone.utc
    return {
        "app_commit": commit,
        "app_commit_short": short,
        "app_build_time": build_time,
        "app_build_time_display": _format_build_time(build_time, tz),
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


def _format_date_display(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return ""
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return _format_build_time(text) or text
    return day.strftime("%d %b %Y")


def human_eta(value: object) -> str:
    """Format a second count as a compact ETA string."""
    try:
        seconds = max(int(value), 0)
    except (TypeError, ValueError):
        return ""
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


_HIGHLIGHT_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_QUICK_FILTERS = (
    ("no_guide", "No guide"),
    ("conflict", "Conflict"),
    ("needs_extract", "Needs extraction"),
    ("missing_device", "No target device"),
    ("over_15gb", "Over 15 GB"),
)


def _quick_flags(
    no_guide: bool,
    conflict: bool,
    needs_extract: bool,
    missing_device: bool,
    over_15gb: bool,
) -> dict[str, bool]:
    return {
        "no_guide": no_guide,
        "conflict": conflict,
        "needs_extract": needs_extract,
        "missing_device": missing_device,
        "over_15gb": over_15gb,
    }


def _filter_url(base_url: str, params: list[tuple[str, str]]) -> str:
    query = f"?{urlencode(params)}" if params else ""
    return f"{base_url}{query}"


def _base_filter_params(
    values: list[tuple[str, str | None]],
    quick: dict[str, bool],
    keep_empty: frozenset[str] = frozenset(),
) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = []
    for key, value in values:
        if value:
            params.append((key, value))
        elif value is not None and key in keep_empty:
            # Keep empty values only for explicitly allowed keys.
            params.append((key, value))
    for key, _label in _QUICK_FILTERS:
        if quick[key]:
            params.append((key, "1"))
    return params


def _filter_view(
    base_url: str,
    base_params: list[tuple[str, str]],
    quick: dict[str, bool],
    active_entries: list[tuple[str, str, str]],
    remove_groups: dict[str, tuple[str, ...]] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, object]]]:
    groups = remove_groups or {}
    active_filters: list[dict[str, str]] = []
    for key, label, value in active_entries:
        excluded = groups.get(key, (key,))
        remaining = [pair for pair in base_params if pair[0] not in excluded]
        active_filters.append(
            {
                "key": key,
                "label": label,
                "value": value,
                "remove_url": _filter_url(base_url, remaining),
            }
        )
    quick_filters: list[dict[str, object]] = []
    for key, label in _QUICK_FILTERS:
        active = bool(quick[key])
        if active:
            remaining = [pair for pair in base_params if pair[0] != key]
        else:
            remaining = [*base_params, (key, "1")]
        quick_filters.append(
            {
                "key": key,
                "label": label,
                "active": active,
                "url": _filter_url(base_url, remaining),
            }
        )
    return active_filters, quick_filters


def highlight_terms(value: object, query: object) -> Markup:
    """Escape text and wrap query token matches in mark elements."""
    text = "" if value is None else str(value)
    tokens = _HIGHLIGHT_TOKEN_RE.findall("" if query is None else str(query))
    if not text or not tokens:
        return Markup(escape(text))
    pattern = "|".join(
        re.escape(token) for token in sorted(set(tokens), key=len, reverse=True)
    )
    matcher = re.compile(pattern, re.IGNORECASE)
    parts: list[str] = []
    position = 0
    for match in matcher.finditer(text):
        parts.append(str(escape(text[position:match.start()])))
        parts.append(f"<mark>{escape(match.group(0))}</mark>")
        position = match.end()
    parts.append(str(escape(text[position:])))
    return Markup("".join(parts))


def _flag(value: object) -> bool:
    text = value.strip().lower() if isinstance(value, str) else ""
    return text in ("1", "true", "yes", "on")


templates.env.filters["human_bytes"] = human_bytes
templates.env.filters["human_age"] = human_age
templates.env.filters["human_eta"] = human_eta
templates.env.filters["location_label"] = label_for
templates.env.filters["highlight"] = highlight_terms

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
    "model": "3D model",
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


def _usb_filter_no_usb(value: str) -> bool | None:
    if value == "on":
        return False
    if value == "off":
        return True
    return None


def _location_filter(cfg: Settings, value: object) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    if text in ("local", "cloud"):
        return text
    return ""


def _location_or_400(cfg: Settings, value: object) -> tuple[str, Path]:
    try:
        location = require_location(cfg, value if isinstance(value, str) else "")
    except LocationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return location, root_for(cfg, location)


def _entry_location_params(location: str) -> dict[str, str]:
    return {"location": location} if location and location != LOCAL else {}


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
        count = scanner.rebuild_index(app_state.settings, issues)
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
    location: str = "",
    no_guide: bool = False,
    conflict: bool = False,
    needs_extract: bool = False,
    missing_device: bool = False,
    over_15gb: bool = False,
    error: str = "",
) -> dict[str, object]:
    cfg = request.app.state.settings
    offset = max(offset, 0)
    group = group.strip() if isinstance(group, str) else ""
    platform_highlight = platform.strip() if isinstance(platform, str) else None
    if not group:
        platform_highlight = None
    usb_filter = _usb_filter(usb)
    location_filter = _location_filter(cfg, location)
    no_usb_filter = _usb_filter_no_usb(usb_filter)
    quick = _quick_flags(no_guide, conflict, needs_extract, missing_device, over_15gb)
    result = search.archive_entries(
        limit=ARCHIVE_LIMIT,
        offset=offset,
        group=group,
        no_usb=no_usb_filter,
        location=location_filter,
        **quick,
    )
    groups = search.archive_groups(
        location=location_filter,
        no_usb=no_usb_filter,
        **quick,
    )
    base_params = _base_filter_params(
        [
            ("group", group),
            ("platform", platform_highlight),
            ("usb", usb_filter),
            ("location", location_filter),
        ],
        quick,
        keep_empty=frozenset({"platform"}),
    )

    return_params = list(base_params)
    if offset > 0:
        return_params.append(("offset", str(offset)))
    anchor = "#archive-entries"
    if platform_highlight is not None and any(
        item["group"] == group and item["platform"] == platform_highlight
        for item in groups
    ):
        anchor = f"#{archive_view.platform_anchor(group, platform_highlight)}"
    return_to = f"{_filter_url('/archive', return_params)}{anchor}"

    active_entries: list[tuple[str, str, str]] = []
    if group:
        active_entries.append(("group", "Group", group))
    if platform_highlight is not None:
        active_entries.append(("platform", "Highlighted platform", platform_highlight or "Unassigned"))
    if usb_filter:
        active_entries.append(
            ("usb", "USB mirror", "Included" if usb_filter == "on" else "Excluded")
        )
    if location_filter:
        active_entries.append(("location", "Location", label_for(location_filter)))
    for key, label in _QUICK_FILTERS:
        if quick[key]:
            active_entries.append((key, label, ""))
    active_filters, quick_filters = _filter_view(
        "/archive",
        base_params,
        quick,
        active_entries,
        remove_groups={"group": ("group", "platform")},
    )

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
        "location": location_filter,
        "no_guide": no_guide,
        "conflict": conflict,
        "needs_extract": needs_extract,
        "missing_device": missing_device,
        "over_15gb": over_15gb,
        "quick_filters": quick_filters,
        "active_filters": active_filters,
        "locations": configured_locations(cfg),
        "offset": offset,
        "limit": ARCHIVE_LIMIT,
        "return_to": return_to,
        "updated": updated,
        "error": error,
        "logo_catalog": _logo_catalog(cfg),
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
    roots: list[dict[str, object]] = []
    for item in configured_locations(cfg):
        exists = item.root.is_dir()
        writable = False
        if not exists:
            problems.append(f"{item.label.lower()} archive folder missing")
        else:
            writable = (
                cfg.archive_writable()
                if item.id == LOCAL
                else root_writable(item.root, create=False)
            )
            if not writable:
                problems.append(f"{item.label.lower()} archive folder not writable")
        roots.append(
            {
                "id": item.id,
                "label": item.label,
                "root": str(item.root),
                "exists": exists,
                "writable": writable,
            }
        )
    local_root = roots[0]
    status = {
        "state": "degraded" if problems else "ok",
        "reason": "; ".join(problems),
    }
    return {
        "status": status,
        "roots": roots,
        "archive_root": local_root["root"],
        "archive_exists": local_root["exists"],
        "archive_writable": local_root["writable"],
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


def _format_local_datetime(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.strftime("%Y-%m-%d %H:%M:%S %Z")


def _backup_admin_view(request: Request) -> dict[str, object]:
    cfg = request.app.state.settings
    status = getattr(request.app.state, "backup_status", None)
    if status is None:
        status = backup.BackupStatus.from_directory(cfg)
    scheduler = getattr(request.app.state, "backup_scheduler", None)
    next_run = status.next_run if scheduler is not None and status.next_run is not None else None
    if next_run is None:
        next_run = backup.next_backup_at(cfg)
    last_path = status.last_success_path
    last_at = status.last_success_at
    return {
        "dir": str(cfg.backup_dir),
        "keep": cfg.backup_keep,
        "last_success_name": last_path.name if last_path is not None else "",
        "last_success_at": _format_local_datetime(last_at),
        "last_success_iso": last_at.isoformat() if last_at is not None else "",
        "last_error": status.last_error or "",
        "last_error_at": _format_local_datetime(status.last_error_at),
        "last_error_iso": (
            status.last_error_at.isoformat() if status.last_error_at is not None else ""
        ),
        "next_run": _format_local_datetime(next_run),
        "next_run_iso": next_run.isoformat(),
    }


async def _admin_context(
    request: Request,
    device_backfill: dict[str, Any] | None = None,
    device_merge: dict[str, Any] | None = None,
    backup_result: dict[str, Any] | None = None,
) -> dict[str, object]:
    cfg = request.app.state.settings
    checks = _system_checks(cfg)
    indexed_devices = search.list_device_counts()
    device_variants = search.list_device_variants()
    rescan_view = dict(request.app.state.rescan)
    rescan_view["finished_at_display"] = _format_build_time(
        str(rescan_view.get("finished_at") or ""), cfg.tzinfo
    )
    roots = []
    for item in checks["roots"]:
        entry_count = search.count_entries(str(item["id"]))
        roots.append({**item, "entry_count": entry_count})
    system = {
        "status": checks["status"],
        "roots": roots,
        "archive_root": checks["archive_root"],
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
        "conflicts": search.conflict_paths(),
        "aria2_status": await _aria2_status(request.app.state.aria2),
        "rescan": rescan_view,
        "backup": _backup_admin_view(request),
        "backup_result": backup_result,
    }


def _edit_form_values(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": entry["path"],
        "location": entry.get("location", LOCAL),
        "title": entry["title"],
        "kind": entry["kind"],
        "platform": entry["platform"],
        "packaging": entry["packaging"],
        "target_device": entry["target_device"],
        "tags": entry["tags_text"],
        "notes": entry["notes"],
        "duplicate_of": entry["duplicate_of"],
        "no_usb": entry["no_usb"],
        "needs_extract": entry["needs_extract"],
    }


def _edit_context(
    cfg: Settings,
    entry: dict[str, Any] | None,
    form: dict[str, Any] | None,
    error: str | None = None,
    device_options: list[str] | None = None,
    return_to: str = "",
    path: str = "",
    location: str = LOCAL,
) -> dict[str, object]:
    clean_return = _clean_return_to(return_to)
    clean_location = (form or {}).get("location") or (
        entry.get("location") if entry else None
    ) or location or LOCAL
    target_path = entry["path"] if entry else (form or {}).get("path", "") or path
    cancel_params: dict[str, str] = {}
    if target_path:
        cancel_params["path"] = target_path
    if clean_location != LOCAL:
        cancel_params["location"] = clean_location
    if target_path and clean_return:
        cancel_params["return_to"] = clean_return
    cancel_url = f"/archive/entry?{urlencode(cancel_params)}" if cancel_params else "/archive"
    return {
        "title": "Edit",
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
        "location": clean_location,
        "move_target": _move_target_for(cfg, clean_location),
    }


def _move_target_for(cfg: Settings, location: str) -> dict[str, str] | None:
    if cfg.cloud_root is None:
        return None
    target = "cloud" if location == LOCAL else LOCAL
    return {"id": target, "label": label_for(target)}


async def _entry_detail_context(
    cfg: Settings,
    path: str,
    *,
    location: str = LOCAL,
    cache: contents.FolderContentsCache,
    preview: dict[str, str] | None = None,
    guide_error: str | None = None,
    fetch_url: str = "",
    saved: bool = False,
    updated: bool = False,
    usb_saved: bool = False,
    moved: bool = False,
    moved_to: str = "",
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
        clean_location = require_location(cfg, location)
        root = root_for(cfg, clean_location)
    except LocationError as exc:
        error_message = error_message or str(exc)
        status = 400
        clean_location = LOCAL
        root = cfg.archive_root
    else:
        try:
            entry = load_entry(root, path, clean_location)
            guide = guides.load_guide(root, path)
        except EntryNotFound as exc:
            error_message = error_message or str(exc)
            status = 404
        except (EntryValidationError, guides.GuideError) as exc:
            error_message = error_message or str(exc)
            status = 400
    if entry is not None:
        entry["conflict"] = search.has_conflict(clean_location, path)
    contents_data: dict[str, Any] | None = None
    contents_error: str | None = None
    contents_pending = False
    media_preview: dict[str, str] | None = None
    if entry is not None:
        try:
            contents_data = await cache.list_folder(
                root,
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
                    root, path, file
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
    guide_added_display = (
        _format_build_time(guide["added"], cfg.tzinfo)
        if guide and guide.get("added")
        else ""
    )
    source_added_display = (
        _format_date_display(entry.get("source_added")) if entry else ""
    )
    neighbors = (
        search.entry_neighbors(clean_location, entry["path"])
        if entry is not None
        else {"previous": None, "next": None}
    )
    context: dict[str, object] = {
        "title": entry["title"] if entry else "Entry",
        "entry": entry,
        "location": clean_location,
        "move_target": _move_target_for(cfg, clean_location),
        "entry_neighbors": neighbors,
        "source_added_display": source_added_display,
        "guide_added_display": guide_added_display,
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
        "moved": moved,
        "moved_to": moved_to,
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
    location: str = LOCAL,
    subdir: str = "",
    contents_q: str = "",
    contents_sort: str = "name",
    contents_offset: int = 0,
    return_to: str = "",
) -> str:
    params: list[tuple[str, str]] = [("path", path)]
    if location and location != LOCAL:
        params.append(("location", location))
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
        "location": LOCAL,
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


def _jobs_with_progress(queue: JobQueue, show_hidden: bool) -> list[dict[str, Any]]:
    jobs = queue.list_jobs(only_hidden=show_hidden)
    positions = queue.queued_positions() if not show_hidden else {}
    for job in jobs:
        job["queue_position"] = (
            positions.get(job["id"]) if job["status"] == "queued" else None
        )
        speed = 0
        if job["status"] == "running":
            speed = sum(
                int(item.get("download_speed") or 0)
                for item in job.get("items") or []
                if item.get("status") == "running"
            )
        total = int(job.get("total_bytes") or 0)
        completed = int(job.get("completed_bytes") or 0)
        remaining = max(total - completed, 0)
        job["download_speed"] = speed
        job["eta_seconds"] = (
            int(remaining / speed)
            if job["status"] == "running" and speed > 0 and total > 0 and remaining > 0
            else None
        )
    return jobs


def _index_context(
    request: Request,
    *,
    form: dict[str, object] | None = None,
    message: str | None = None,
    error: str | None = None,
    queued: int = 0,
    show_hidden: bool = False,
    duplicate_force: bool = False,
) -> dict[str, object]:
    cfg = request.app.state.settings
    jobs = _jobs_with_progress(request.app.state.queue, show_hidden)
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
        "locations": configured_locations(cfg),
        "form": form or _download_form(),
        "message": message,
        "error": error,
        "duplicate_force": duplicate_force,
    }


def _jobs_context(queue: JobQueue, show_hidden: bool) -> dict[str, object]:
    return {
        "title": "Retro Archive",
        "jobs": _jobs_with_progress(queue, show_hidden),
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
    locations: list[Any] | None = None,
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
        "locations": locations or [],
        "form": form or {},
        "message": message,
        "error": error,
    }


def _logo_catalog(cfg: Settings) -> logos.LogoCatalog:
    """Load platform and device logos without letting filesystem errors escape."""
    try:
        return logos.load_logos(cfg.archive_root, cfg.cloud_root)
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
    location: str = "",
    no_guide: bool = False,
    conflict: bool = False,
    needs_extract: bool = False,
    missing_device: bool = False,
    over_15gb: bool = False,
    error: str = "",
) -> dict[str, object]:
    offset = max(offset, 0)
    usb_filter = _usb_filter(usb)
    location_filter = _location_filter(cfg, location)
    quick = _quick_flags(no_guide, conflict, needs_extract, missing_device, over_15gb)
    result = search.search_entries(
        q,
        platform,
        kind,
        device,
        no_usb=_usb_filter_no_usb(usb_filter),
        limit=SEARCH_LIMIT,
        offset=offset,
        location=location_filter,
        **quick,
    )
    base_params = _base_filter_params(
        [
            ("q", q),
            ("platform", platform),
            ("kind", kind),
            ("device", device),
            ("usb", usb_filter),
            ("location", location_filter),
        ],
        quick,
    )

    return_params = list(base_params)
    if offset > 0:
        return_params.append(("offset", str(offset)))
    return_to = _filter_url("/search", return_params)
    active_entries: list[tuple[str, str, str]] = []
    if q:
        active_entries.append(("q", "Search", q))
    if platform:
        active_entries.append(("platform", "Platform", platform))
    if kind:
        active_entries.append(("kind", "Kind", kind))
    if device:
        active_entries.append(("device", "Device", device))
    if usb_filter:
        active_entries.append(
            ("usb", "USB mirror", "Included" if usb_filter == "on" else "Excluded")
        )
    if location_filter:
        active_entries.append(("location", "Location", label_for(location_filter)))
    for key, label in _QUICK_FILTERS:
        if quick[key]:
            active_entries.append((key, label, ""))
    active_filters, quick_filters = _filter_view(
        "/search",
        base_params,
        quick,
        active_entries,
    )
    return {
        "title": "Retro Archive",
        "q": q,
        "platform": platform,
        "kind": kind,
        "device": device,
        "usb": usb_filter,
        "location": location_filter,
        "no_guide": no_guide,
        "conflict": conflict,
        "needs_extract": needs_extract,
        "missing_device": missing_device,
        "over_15gb": over_15gb,
        "quick_filters": quick_filters,
        "active_filters": active_filters,
        "locations": configured_locations(cfg),
        "result": result,
        "platforms": search.list_platforms(),
        "kinds": search.list_kinds(),
        "devices": search.list_devices(),
        "offset": offset,
        "limit": SEARCH_LIMIT,
        "return_to": return_to,
        "error": error,
        "logo_catalog": _logo_catalog(cfg),
    }


def _list_partial_response(
    request: Request,
    cfg: Settings,
    origin: str,
    clean_return: str,
    *,
    error: str = "",
) -> Response | None:
    """Re-render the archive or search list partial for HTMX card actions."""
    if request.headers.get("HX-Request") != "true" or origin not in ("archive", "search"):
        return None
    context_path, params = _parse_local_context_url(clean_return)
    if origin == "archive" and context_path == "/archive":
        platform = params["platform"] if "platform" in params else None
        return templates.TemplateResponse(
            request,
            "partials/archive.html",
            _archive_context(
                request,
                _query_offset(params),
                error=error,
                group=params.get("group", ""),
                platform=platform,
                usb=params.get("usb", ""),
                location=params.get("location", ""),
                no_guide=_flag(params.get("no_guide", "")),
                conflict=_flag(params.get("conflict", "")),
                needs_extract=_flag(params.get("needs_extract", "")),
                missing_device=_flag(params.get("missing_device", "")),
                over_15gb=_flag(params.get("over_15gb", "")),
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
                params.get("location", ""),
                no_guide=_flag(params.get("no_guide", "")),
                conflict=_flag(params.get("conflict", "")),
                needs_extract=_flag(params.get("needs_extract", "")),
                missing_device=_flag(params.get("missing_device", "")),
                over_15gb=_flag(params.get("over_15gb", "")),
                error=error,
            ),
        )
    return None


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
            extra_roots = [cfg.cloud_root] if cfg.cloud_root is not None else []
            tools.sync_tools(cfg.archive_root, extra_roots=extra_roots)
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
            count = scanner.rebuild_index(cfg, scan_issues)
        except Exception:  # noqa: BLE001
            log.exception("archive index rebuild failed")
        else:
            if count is not None:
                rescan_state["issues"] = scan_issues
            rescan_state["finished_at"] = utc_iso()
        if not cfg.archive_writable():
            log.error("ARCHIVE_ROOT %s is not writable, downloads and moves will fail", cfg.archive_root)
        if cfg.cloud_root is not None and not cfg.cloud_root.is_dir():
            log.warning("ARCHIVE_CLOUD_ROOT %s is not available", cfg.cloud_root)
        client = aria2 or Aria2Client(cfg.aria2_rpc_url, cfg.aria2_secret)
        queue = JobQueue(cfg, client)
        app.state.settings = cfg
        app.state.aria2 = client
        app.state.queue = queue
        app.state.contents_cache = contents.FolderContentsCache()
        app.state.rescan = rescan_state
        backup_status = backup.BackupStatus.from_directory(cfg)
        backup_status.next_run = backup.next_backup_at(cfg)
        backup_lock = asyncio.Lock()
        app.state.backup_status = backup_status
        app.state.backup_lock = backup_lock
        app.state.backup_scheduler = None
        backup_scheduler: backup.BackupScheduler | None = None
        if start_background:
            await queue.start()
            backup_scheduler = backup.BackupScheduler(
                cfg, status=backup_status, lock=backup_lock
            )
            app.state.backup_scheduler = backup_scheduler
            backup_scheduler.start()
        log.info("started (archive=%s, config=%s)", cfg.archive_root, cfg.config_dir)
        try:
            yield
        finally:
            await app.state.contents_cache.aclose()
            if start_background:
                if backup_scheduler is not None:
                    await backup_scheduler.stop()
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
        location: str = Form(LOCAL),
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
            "location": location,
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
                location=location,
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
                location=payload.location,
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
                    duplicate_force=job["status"] == "done",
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

    @app.get("/partials/jobs/list", response_class=HTMLResponse)
    async def jobs_list_partial(request: Request, show_hidden: int = 0) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/jobs_list.html",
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
                items,
                device_options=search.list_devices(),
                locations=configured_locations(st.settings),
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
                items,
                device_options=search.list_devices(),
                locations=configured_locations(st.settings),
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
        location: str = Form(LOCAL),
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
            "location": location,
        }
        try:
            result = await categorize_item(
                st.settings,
                st.aria2,
                item,
                platform,
                kind,
                group,
                target_device,
                location=location,
            )
        except InboundError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("categorize failed: %s", exc)
            error = "Categorization failed; nothing was moved."
        else:
            message = f"Categorized {result['entry_name']} into {result['path']}."
            if result.get("guide_url"):
                target_root = root_for(
                    st.settings, result.get("location") or LOCAL
                )
                background_tasks.add_task(
                    guides.fetch_and_store_quiet,
                    target_root,
                    result["path"],
                    result["guide_url"],
                    location=result.get("location") or LOCAL,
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
                locations=configured_locations(st.settings),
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
        location: str = "",
        no_guide: str = "",
        conflict: str = "",
        needs_extract: str = "",
        missing_device: str = "",
        over_15gb: str = "",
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
                request.app.state.settings,
                q,
                platform,
                kind,
                device,
                usb,
                offset,
                location,
                no_guide=_flag(no_guide),
                conflict=_flag(conflict),
                needs_extract=_flag(needs_extract),
                missing_device=_flag(missing_device),
                over_15gb=_flag(over_15gb),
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
        location: str = "",
        no_guide: str = "",
        conflict: str = "",
        needs_extract: str = "",
        missing_device: str = "",
        over_15gb: str = "",
        offset: int = 0,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/search.html",
            _search_context(
                request.app.state.settings,
                q,
                platform,
                kind,
                device,
                usb,
                offset,
                location,
                no_guide=_flag(no_guide),
                conflict=_flag(conflict),
                needs_extract=_flag(needs_extract),
                missing_device=_flag(missing_device),
                over_15gb=_flag(over_15gb),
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
        location: str = "",
        no_guide: str = "",
        conflict: str = "",
        needs_extract: str = "",
        missing_device: str = "",
        over_15gb: str = "",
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
                request,
                offset,
                updated,
                group=group,
                platform=platform,
                usb=usb,
                location=location,
                no_guide=_flag(no_guide),
                conflict=_flag(conflict),
                needs_extract=_flag(needs_extract),
                missing_device=_flag(missing_device),
                over_15gb=_flag(over_15gb),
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

    @app.post("/admin/backup", response_class=HTMLResponse)
    async def admin_backup_now(request: Request) -> HTMLResponse:
        cfg = request.app.state.settings
        status = request.app.state.backup_status
        lock = request.app.state.backup_lock
        try:
            path, started = await backup.run_backup_now(cfg, status, lock)
        except Exception as exc:  # noqa: BLE001
            log.exception("manual backup failed: %s", exc)
            result = {"ok": False, "message": "Backup failed; see logs."}
        else:
            if not started:
                result = {"ok": False, "message": "Backup is already running."}
            elif path is None:
                result = {
                    "ok": False,
                    "message": status.last_error or "Backup failed; see logs.",
                }
            else:
                result = {"ok": True, "message": f"Backup created: {path.name}."}
        return templates.TemplateResponse(
            request,
            "partials/admin.html",
            await _admin_context(request, backup_result=result),
        )

    @app.get("/archive/entry", response_class=HTMLResponse)
    async def archive_entry_page(
        request: Request,
        path: str = "",
        location: str = LOCAL,
        saved: int = 0,
        updated: int = 0,
        usb_saved: int = 0,
        moved: int = 0,
        moved_to: str = "",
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
            location=location,
            cache=request.app.state.contents_cache,
            saved=bool(saved),
            updated=bool(updated),
            usb_saved=bool(usb_saved),
            moved=bool(moved),
            moved_to=moved_to,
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
        location: str = LOCAL,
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
            location=location,
            cache=request.app.state.contents_cache,
            subdir=subdir,
            contents_offset=contents_offset,
            contents_q=contents_q,
            contents_sort=contents_sort,
            return_to=return_to,
        )
        canonical = _entry_contents_url(
            path=path,
            location=str(context["location"]),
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
        no_usb: str = Form(""),
        location: str = Form(LOCAL),
        origin: str = Form("entry"),
        return_to: str = Form(""),
    ) -> Response:
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            clean_location = require_location(cfg, location)
            root = root_for(cfg, clean_location)
        except LocationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            updated = set_entry_no_usb(root, path, _form_bool(no_usb), clean_location)
        except EntryNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except EntryValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            log.exception("could not update USB flag for %s: %s", path, exc)
            raise HTTPException(status_code=500, detail="entry update failed") from exc
        partial = _list_partial_response(request, cfg, origin, clean_return)
        if partial is not None:
            return partial
        if origin in ("archive", "search") and clean_return:
            return RedirectResponse(clean_return, status_code=303)
        redirect_params: list[tuple[str, str]] = [
            ("path", str(updated["path"])),
            ("usb_saved", "1"),
        ]
        if clean_location != LOCAL:
            redirect_params.append(("location", clean_location))
        if clean_return:
            redirect_params.append(("return_to", clean_return))
        redirect_url = f"/archive/entry?{urlencode(redirect_params)}"
        return RedirectResponse(redirect_url, status_code=303)

    @app.post("/archive/move")
    async def archive_move_entry(
        request: Request,
        path: str = Form(""),
        location: str = Form(LOCAL),
        target_location: str = Form(""),
        origin: str = Form("entry"),
        return_to: str = Form(""),
    ):
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        if origin == "edit":
            clean_origin = "edit"
        elif origin in ("archive", "search"):
            clean_origin = origin
        else:
            clean_origin = "entry"

        def edit_move_error(message: str, status: int, error_location: str):
            entry = None
            form = None
            try:
                error_root = root_for(cfg, error_location)
                entry = load_entry(error_root, path, error_location)
                form = _edit_form_values(entry)
            except (LocationError, EntryNotFound, EntryValidationError):
                entry = None
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    entry,
                    form,
                    message,
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    path=path,
                    location=error_location,
                ),
                status_code=status,
            )

        source_location = LOCAL
        try:
            source_location = require_location(cfg, location)
        except LocationError as exc:
            if clean_origin == "edit":
                return edit_move_error(str(exc), 400, LOCAL)
            partial = _list_partial_response(
                request, cfg, clean_origin, clean_return, error=str(exc)
            )
            if partial is not None:
                return partial
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            moved_entry = move_entry(cfg, source_location, path, target_location)
        except EntryNotFound as exc:
            if clean_origin == "edit":
                return edit_move_error(str(exc), 404, source_location)
            partial = _list_partial_response(
                request, cfg, clean_origin, clean_return, error=str(exc)
            )
            if partial is not None:
                return partial
            context, status = await _entry_detail_context(
                cfg,
                path,
                location=source_location,
                cache=request.app.state.contents_cache,
                error=str(exc),
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request, "archive_entry.html", context, status_code=status
            )
        except EntryValidationError as exc:
            if clean_origin == "edit":
                return edit_move_error(str(exc), 400, source_location)
            partial = _list_partial_response(
                request, cfg, clean_origin, clean_return, error=str(exc)
            )
            if partial is not None:
                return partial
            context, status = await _entry_detail_context(
                cfg,
                path,
                location=source_location,
                cache=request.app.state.contents_cache,
                error=str(exc),
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request,
                "archive_entry.html",
                context,
                status_code=status if status != 200 else 400,
            )
        if clean_origin == "edit":
            edit_params: list[tuple[str, str]] = [
                ("path", str(moved_entry["path"])),
            ]
            if str(moved_entry["location"]) != LOCAL:
                edit_params.append(("location", str(moved_entry["location"])))
            if clean_return:
                edit_params.append(("return_to", clean_return))
            return RedirectResponse(
                f"/archive/edit?{urlencode(edit_params)}", status_code=303
            )
        partial = _list_partial_response(request, cfg, clean_origin, clean_return)
        if partial is not None:
            return partial
        if clean_origin in ("archive", "search") and clean_return:
            return RedirectResponse(clean_return, status_code=303)
        redirect_params: list[tuple[str, str]] = [
            ("path", str(moved_entry["path"])),
            ("location", str(moved_entry["location"])),
            ("moved", "1"),
            ("moved_to", str(moved_entry["location"])),
        ]
        if clean_return:
            redirect_params.append(("return_to", clean_return))
        redirect_url = f"/archive/entry?{urlencode(redirect_params)}"
        return RedirectResponse(redirect_url, status_code=303)

    @app.api_route("/archive/file", methods=["GET", "HEAD"])
    async def archive_media_file(
        request: Request,
        path: str = "",
        file: str = "",
        location: str = LOCAL,
    ) -> FileResponse:
        cfg = request.app.state.settings
        _location, root = _location_or_400(cfg, location)
        try:
            target, mime, _kind, _relative = contents.resolve_media_file(
                root, path, file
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
        request: Request,
        path: str = "",
        file: str = "",
        location: str = LOCAL,
    ) -> FileResponse:
        cfg = request.app.state.settings
        _location, root = _location_or_400(cfg, location)
        try:
            target, _mime, _kind, _relative = contents.resolve_file(
                root, path, file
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
        location: str = Form(LOCAL),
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
                location=location,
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
                location=location,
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
                location=location,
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
            location=location,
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
        location: str = Form(LOCAL),
        url: str = Form(""),
        text: str = Form(""),
        return_to: str = Form(""),
    ):
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            clean_location = require_location(cfg, location)
            root = root_for(cfg, clean_location)
        except LocationError as exc:
            context, status = await _entry_detail_context(
                cfg,
                path,
                location=LOCAL,
                cache=request.app.state.contents_cache,
                preview={"url": url, "text": text},
                error=str(exc),
                return_to=clean_return,
            )
            return templates.TemplateResponse(
                request, "archive_entry.html", context, status_code=400
            )
        try:
            guides.save_guide(root, path, url, text, clean_location)
        except guides.GuideNotFound as exc:
            context, _status = await _entry_detail_context(
                cfg,
                path,
                location=clean_location,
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
                location=clean_location,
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
        if clean_location != LOCAL:
            redirect_params["location"] = clean_location
        if clean_return:
            redirect_params["return_to"] = clean_return
        redirect_url = f"/archive/entry?{urlencode(redirect_params)}#guide"
        return RedirectResponse(redirect_url, status_code=303)

    @app.get("/archive/edit", response_class=HTMLResponse)
    async def archive_edit_page(
        request: Request,
        path: str = "",
        location: str = LOCAL,
        return_to: str = "",
    ) -> HTMLResponse:
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        try:
            clean_location = require_location(cfg, location)
            root = root_for(cfg, clean_location)
        except LocationError as exc:
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    None,
                    None,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    path=path,
                    location=location,
                ),
                status_code=400,
            )
        try:
            entry = load_entry(root, path, clean_location)
        except EntryNotFound as exc:
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    None,
                    None,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    path=path,
                    location=clean_location,
                ),
                status_code=404,
            )
        except EntryValidationError as exc:
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    None,
                    None,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    path=path,
                    location=clean_location,
                ),
                status_code=400,
            )
        return templates.TemplateResponse(
            request,
            "archive_edit.html",
            _edit_context(
                cfg,
                entry,
                _edit_form_values(entry),
                device_options=search.list_devices(),
                return_to=clean_return,
                location=clean_location,
            ),
        )

    @app.post("/archive/edit")
    async def archive_edit_save(
        request: Request,
        path: str = Form(""),
        location: str = Form(LOCAL),
        title: str = Form(""),
        kind: str = Form(""),
        platform: str = Form(""),
        packaging: str = Form(""),
        target_device: str = Form(""),
        tags: str = Form(""),
        notes: str = Form(""),
        duplicate_of: str = Form(""),
        no_usb: str = Form(""),
        needs_extract: str = Form(""),
        return_to: str = Form(""),
    ):
        cfg = request.app.state.settings
        clean_return = _clean_return_to(return_to)
        form = {
            "path": path,
            "location": location,
            "title": title,
            "kind": kind,
            "platform": platform,
            "packaging": packaging,
            "target_device": target_device,
            "tags": tags,
            "notes": notes,
            "duplicate_of": duplicate_of,
            "no_usb": _form_bool(no_usb),
            "needs_extract": _form_bool(needs_extract),
        }
        try:
            clean_location = require_location(cfg, location)
            root = root_for(cfg, clean_location)
        except LocationError as exc:
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    None,
                    form,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    location=location,
                ),
                status_code=400,
            )
        try:
            updated = update_entry(
                root,
                path,
                title=title,
                kind=kind,
                platform=platform,
                packaging=packaging,
                tags_text=tags,
                notes=notes,
                target_device=target_device,
                duplicate_of=duplicate_of,
                no_usb=form["no_usb"],
                needs_extract=form["needs_extract"],
                location=clean_location,
            )
        except EntryNotFound as exc:
            entry = None
            try:
                entry = load_entry(root, path, clean_location)
            except (EntryNotFound, EntryValidationError):
                entry = None
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    entry,
                    form,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    location=clean_location,
                ),
                status_code=404,
            )
        except EntryValidationError as exc:
            entry = None
            try:
                entry = load_entry(root, path, clean_location)
            except (EntryNotFound, EntryValidationError):
                entry = None
            return templates.TemplateResponse(
                request,
                "archive_edit.html",
                _edit_context(
                    cfg,
                    entry,
                    form,
                    str(exc),
                    device_options=search.list_devices(),
                    return_to=clean_return,
                    location=clean_location,
                ),
                status_code=400,
            )
        redirect_params = {"path": updated["path"], "updated": "1"}
        if updated.get("location", LOCAL) != LOCAL:
            redirect_params["location"] = str(updated["location"])
        if clean_return:
            redirect_params["return_to"] = clean_return
        redirect_url = f"/archive/entry?{urlencode(redirect_params)}"
        return RedirectResponse(redirect_url, status_code=303)

    @app.get("/partials/archive", response_class=HTMLResponse)
    async def archive_partial(
        request: Request,
        offset: int = 0,
        group: str = "",
        platform: str | None = None,
        usb: str = "",
        location: str = "",
        no_guide: str = "",
        conflict: str = "",
        needs_extract: str = "",
        missing_device: str = "",
        over_15gb: str = "",
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "partials/archive.html",
            _archive_context(
                request,
                offset,
                group=group,
                platform=platform,
                usb=usb,
                location=location,
                no_guide=_flag(no_guide),
                conflict=_flag(conflict),
                needs_extract=_flag(needs_extract),
                missing_device=_flag(missing_device),
                over_15gb=_flag(over_15gb),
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
        location_values = [str(value) for value in form.getlist("location")]
        if not location_values:
            location_values = [LOCAL] * len(path_values)
        result: dict[str, Any]
        if not (len(path_values) == len(device_values) == len(location_values)):
            result = {
                "mode": "apply",
                "error": "Invalid assignment form.",
            }
        else:
            assignments = [
                {"path": path, "device": device, "location": location}
                for path, device, location in zip(
                    path_values, device_values, location_values
                )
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
                result = merge_target_device_spellings(cfg, target)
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
